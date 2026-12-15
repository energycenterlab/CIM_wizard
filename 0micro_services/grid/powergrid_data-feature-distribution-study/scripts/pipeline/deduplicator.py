"""
Spatial deduplication: marks raw.* records that already exist in public.*.

Logic
-----
Point entities (substations, generation, supports, transformers):
  A raw record is a duplicate if any public record of the same type
  lies within 50 m. Confidence grades:  ≤10 m → 0.95 | ≤25 m → 0.80 | ≤50 m → 0.65

Lines:
  A raw line is a duplicate if the representative point (ST_PointOnSurface)
  of a public line lies within 50 m AND the voltages are compatible
  (both NULL, or within 15% of each other).  Confidence: 0.70.

Updates raw.* in place: is_duplicate=true, match_id, match_confidence.
Public tables are never touched.

Usage
-----
    from scripts.pipeline.deduplicator import run_deduplication
    run_deduplication(conn)                           # all raw data
    run_deduplication(conn, area_fetched="Piemonte, Italy")   # one region
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# ── SQL templates ──────────────────────────────────────────────────────────────

_POINT_DEDUP = """
UPDATE {raw_tbl} r
SET
    is_duplicate     = true,
    match_id         = m.pub_id,
    match_confidence = CASE
        WHEN ST_DWithin(r.wkb_geometry::geography, pub.wkb_geometry::geography, 10) THEN 0.95
        WHEN ST_DWithin(r.wkb_geometry::geography, pub.wkb_geometry::geography, 25) THEN 0.80
        ELSE 0.65
    END
FROM (
    SELECT DISTINCT ON (r2.id)
        r2.id   AS raw_id,
        p2.id   AS pub_id
    FROM {raw_tbl} r2
    JOIN {pub_tbl} p2
      ON ST_DWithin(r2.wkb_geometry::geography, p2.wkb_geometry::geography, 50)
    WHERE NOT r2.is_duplicate
      {area_filter}
    ORDER BY r2.id,
        ST_Distance(r2.wkb_geometry::geography, p2.wkb_geometry::geography)
) m
JOIN {pub_tbl} pub ON pub.id = m.pub_id
WHERE r.id = m.raw_id;
"""

_LINE_DEDUP = """
UPDATE raw.power_lines r
SET
    is_duplicate     = true,
    match_id         = m.pub_id,
    match_confidence = 0.70
FROM (
    SELECT DISTINCT ON (r2.id)
        r2.id AS raw_id,
        p2.id AS pub_id
    FROM raw.power_lines r2
    JOIN public.power_lines p2
      ON ST_DWithin(
            ST_PointOnSurface(r2.wkb_geometry)::geography,
            ST_PointOnSurface(p2.wkb_geometry)::geography,
            50
         )
     AND (
          r2.voltage IS NULL
          OR p2.voltage IS NULL
          OR ABS(r2.voltage - p2.voltage) / GREATEST(r2.voltage, p2.voltage) < 0.15
         )
    WHERE NOT r2.is_duplicate
      {area_filter}
    ORDER BY r2.id,
        ST_Distance(
            ST_PointOnSurface(r2.wkb_geometry)::geography,
            ST_PointOnSurface(p2.wkb_geometry)::geography
        )
) m
WHERE r.id = m.raw_id;
"""

_POINT_TABLES = [
    ("raw.power_substations",  "public.power_substations"),
    ("raw.power_generation",   "public.power_generation"),
    ("raw.power_supports",     "public.power_supports"),
    ("raw.power_transformers", "public.power_transformers"),
]


def run_deduplication(conn, area_fetched: str | None = None) -> dict[str, int]:
    """
    Deduplicate raw.* against public.*.

    Parameters
    ----------
    conn         : psycopg2 connection
    area_fetched : if given, only process rows with this area_fetched value
                   (speeds up incremental runs for a single region)

    Returns dict of {table: duplicate_count}.
    """
    area_filter = f"AND r2.area_fetched = '{area_fetched}'" if area_fetched else ""
    counts: dict[str, int] = {}

    with conn.cursor() as cur:
        for raw_tbl, pub_tbl in _POINT_TABLES:
            sql = _POINT_DEDUP.format(
                raw_tbl=raw_tbl, pub_tbl=pub_tbl, area_filter=area_filter
            )
            cur.execute(sql)
            n = cur.rowcount
            counts[raw_tbl] = n
            print(f"  {raw_tbl}: {n} duplicates flagged")

        sql = _LINE_DEDUP.format(area_filter=area_filter)
        cur.execute(sql)
        n = cur.rowcount
        counts["raw.power_lines"] = n
        print(f"  raw.power_lines: {n} duplicates flagged")

    conn.commit()
    return counts
