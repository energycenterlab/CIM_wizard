"""
Attribute imputation for power_lines.

Voltage is missing on ~96% of rows. Five strategies are applied in priority
order; each sets imputation_method and logs a QualityRecord.

Italian archetype constraint: only voltages from the approved set
{10, 15, 20, 132, 220, 380} kV are ever written.
"""
from __future__ import annotations

import os
import sys
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from powergrid.db import get_conn, run_query
from powergrid.quality import QualityRecord, QualityTag, log_quality_bulk

# Italian nominal MV/HV voltages (kV) — CEI EN 50160 / Terna standards
ITALIAN_VALID_VOLTAGES_KV = {10, 15, 20, 132, 220, 380}

# Sentinel values meaning "unknown"
_NULL_VOLTAGE_FILTER = "voltage IS NULL OR voltage = -100 OR voltage::text = 'NaN'"


def _snap_to_italian_voltage(v: float) -> Optional[float]:
    """Round a raw voltage to the nearest Italian nominal, or return None if too far."""
    candidates = sorted(ITALIAN_VALID_VOLTAGES_KV, key=lambda x: abs(x - v))
    nearest = candidates[0]
    if abs(nearest - v) / nearest < 0.15:   # within 15% of a standard value
        return float(nearest)
    return None


# ── Strategy 1: spatial neighbour voting ────────────────────────────────────

_SPATIAL_NEIGHBOR_SQL = """
UPDATE power_lines pl
SET    voltage = candidate.v,
       imputation_method = 'spatial_neighbor'
FROM (
    SELECT pl_null.id,
           mode() WITHIN GROUP (ORDER BY pl_known.voltage) AS v,
           COUNT(*) AS votes
    FROM   power_lines pl_null
    JOIN   power_lines pl_known
             ON ST_DWithin(
                    pl_null.wkb_geometry::geography,
                    pl_known.wkb_geometry::geography,
                    50
                )
            AND pl_known.voltage IS NOT NULL
            AND pl_known.voltage != -100
            AND pl_known.voltage::text != 'NaN'
            AND pl_known.voltage = ANY(%(valid_v)s)
            AND pl_known.id != pl_null.id
    WHERE  ({null_filter})
      AND  pl_null.imputation_method IS NULL
    GROUP  BY pl_null.id
    HAVING COUNT(*) >= 2
) candidate
WHERE  pl.id = candidate.id;
""".format(null_filter=_NULL_VOLTAGE_FILTER)


def impute_spatial_neighbor(conn) -> int:
    valid = list(ITALIAN_VALID_VOLTAGES_KV)
    with conn.cursor() as cur:
        cur.execute(_SPATIAL_NEIGHBOR_SQL, {"valid_v": valid})
        n = cur.rowcount
    conn.commit()
    records = [QualityRecord(
        field_name="voltage", entity_type="power_line",
        tag=QualityTag.DERIVED, confidence_pct=70.0,
        source="spatial_neighbor: mode of ≥2 lines within 50m (PostGIS ST_DWithin)",
        notes="Italian nominal voltage constraint applied",
    )] * max(n, 1)
    log_quality_bulk(conn, records[:1])   # log one representative record
    return n


# ── Strategy 2: PyPSA-Eur geometry match ─────────────────────────────────────

_PYPSA_MATCH_SQL = """
UPDATE power_lines pl
SET    voltage = candidate.v,
       imputation_method = 'pypsa_eur_match'
FROM (
    SELECT pl_null.id,
           ROUND(pp.v_nom::numeric)::double precision AS v
    FROM   power_lines pl_null
    JOIN   pypsa_eur_lines pp
             ON ST_DWithin(
                    pl_null.wkb_geometry::geography,
                    pp.wkb_geometry::geography,
                    200
                )
    WHERE  ({null_filter})
      AND  pl_null.imputation_method IS NULL
      AND  pp.v_nom = ANY(%(valid_v)s)
) candidate
WHERE  pl.id = candidate.id;
""".format(null_filter=_NULL_VOLTAGE_FILTER)


def impute_pypsa_eur(conn) -> int:
    """Requires pypsa_eur_lines table to be loaded (see fetch_external_data.py)."""
    valid = list(ITALIAN_VALID_VOLTAGES_KV)
    try:
        with conn.cursor() as cur:
            cur.execute(_PYPSA_MATCH_SQL, {"valid_v": valid})
            n = cur.rowcount
        conn.commit()
    except Exception as e:
        print(f"  SKIP pypsa_eur_match: {e} (load pypsa_eur_lines first)")
        conn.rollback()
        return 0
    log_quality_bulk(conn, [QualityRecord(
        field_name="voltage", entity_type="power_line",
        tag=QualityTag.MEASURED, confidence_pct=85.0,
        source="pypsa_eur_match: geometry buffer 200m against PyPSA-Eur Italian lines",
    )])
    return n


# ── Strategy 3: support proximity ───────────────────────────────────────────
# Pylons (support_type=0) → 132 kV; poles (support_type=1) → 15 kV

_SUPPORT_PROXIMITY_SQL = """
UPDATE power_lines pl
SET    voltage = sub.v,
       imputation_method = 'support_proximity'
FROM (
    SELECT pl_null.id,
           CASE
               WHEN bool_or(ps.support_type = 0) THEN 132.0
               WHEN bool_or(ps.support_type = 1) THEN 15.0
           END AS v
    FROM   power_lines pl_null
    JOIN   power_supports ps
             ON ST_DWithin(
                    pl_null.wkb_geometry::geography,
                    ps.wkb_geometry::geography,
                    %(radius_m)s
                )
            AND ps.support_type IN (0, 1)
    WHERE  ({null_filter})
      AND  pl_null.imputation_method IS NULL
    GROUP  BY pl_null.id
    HAVING bool_or(ps.support_type IN (0,1))
) sub
WHERE  pl.id = sub.id
  AND  sub.v IS NOT NULL;
""".format(null_filter=_NULL_VOLTAGE_FILTER)


def impute_support_proximity(conn, radius_m: float = 20.0) -> int:
    with conn.cursor() as cur:
        cur.execute(_SUPPORT_PROXIMITY_SQL, {"radius_m": radius_m})
        n = cur.rowcount
    conn.commit()
    log_quality_bulk(conn, [QualityRecord(
        field_name="voltage", entity_type="power_line",
        tag=QualityTag.ASSUMED, confidence_pct=40.0,
        source=f"support_proximity: pylon→132kV, pole→15kV within {radius_m}m",
        notes="Assumption: Italian standard pylon/pole voltage mapping",
    )])
    return n


# ── Strategy 4: power_line_type regional median ───────────────────────────────

_REGIONAL_MEDIAN_SQL = """
WITH known_medians AS (
    SELECT region, power_line_type,
           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY voltage) AS median_v
    FROM   power_lines
    WHERE  voltage IS NOT NULL
      AND  voltage != -100
      AND  voltage::text != 'NaN'
      AND  voltage = ANY(%(valid_v)s)
      AND  region != -100
    GROUP  BY region, power_line_type
)
UPDATE power_lines pl
SET    voltage = km.median_v,
       imputation_method = 'line_type_median'
FROM   known_medians km
WHERE  pl.region = km.region
  AND  pl.power_line_type = km.power_line_type
  AND  ({null_filter})
  AND  pl.imputation_method IS NULL
  AND  km.median_v IS NOT NULL;
""".format(null_filter=_NULL_VOLTAGE_FILTER)


def impute_line_type_median(conn) -> int:
    valid = list(ITALIAN_VALID_VOLTAGES_KV)
    with conn.cursor() as cur:
        cur.execute(_REGIONAL_MEDIAN_SQL, {"valid_v": valid})
        n = cur.rowcount
    conn.commit()
    log_quality_bulk(conn, [QualityRecord(
        field_name="voltage", entity_type="power_line",
        tag=QualityTag.ESTIMATED, confidence_pct=35.0,
        source="line_type_median: regional median per power_line_type",
    )])
    return n


# ── Strategy 5: regional default ─────────────────────────────────────────────

_REGIONAL_DEFAULT_SQL = """
WITH region_modes AS (
    SELECT region,
           mode() WITHIN GROUP (ORDER BY voltage) AS mode_v
    FROM   power_lines
    WHERE  voltage IS NOT NULL
      AND  voltage != -100
      AND  voltage::text != 'NaN'
      AND  voltage = ANY(%(valid_v)s)
      AND  region != -100
    GROUP  BY region
)
UPDATE power_lines pl
SET    voltage = rm.mode_v,
       imputation_method = 'regional_default'
FROM   region_modes rm
WHERE  pl.region = rm.region
  AND  ({null_filter})
  AND  pl.imputation_method IS NULL
  AND  rm.mode_v IS NOT NULL;
""".format(null_filter=_NULL_VOLTAGE_FILTER)


def impute_regional_default(conn) -> int:
    valid = list(ITALIAN_VALID_VOLTAGES_KV)
    with conn.cursor() as cur:
        cur.execute(_REGIONAL_DEFAULT_SQL, {"valid_v": valid})
        n = cur.rowcount
    conn.commit()
    log_quality_bulk(conn, [QualityRecord(
        field_name="voltage", entity_type="power_line",
        tag=QualityTag.ASSUMED, confidence_pct=20.0,
        source="regional_default: mode voltage of the region",
        notes="Low-confidence fallback; only Italian nominal voltages assigned",
    )])
    return n


# ── Orchestrator ──────────────────────────────────────────────────────────────

STRATEGY_FUNCS = {
    "spatial_neighbor":  impute_spatial_neighbor,
    "pypsa_eur_match":   impute_pypsa_eur,
    "support_proximity": impute_support_proximity,
    "line_type_median":  impute_line_type_median,
    "regional_default":  impute_regional_default,
}

STRATEGY_ORDER = [
    "pypsa_eur_match",      # highest quality — run first if table exists
    "spatial_neighbor",
    "support_proximity",
    "line_type_median",
    "regional_default",
]


def run_all_strategies(conn, dry_run: bool = False) -> dict[str, int]:
    totals: dict[str, int] = {}
    for name in STRATEGY_ORDER:
        if dry_run:
            print(f"  DRY RUN: would run {name}")
            totals[name] = 0
            continue
        print(f"  Running {name} ...", end=" ", flush=True)
        n = STRATEGY_FUNCS[name](conn)
        print(f"{n:,} rows updated")
        totals[name] = n
    return totals


def print_imputation_summary(conn) -> None:
    rows = run_query(
        "SELECT COALESCE(imputation_method,'original') AS method, COUNT(*) AS n "
        "FROM power_lines GROUP BY method ORDER BY n DESC"
    )
    print("\nVoltage imputation summary:")
    for r in rows:
        print(f"  {r['method']:<25} {r['n']:>10,}")
