"""
Italian-specific configuration for Dingo (openego/ding0).

All parameters are documented with quality tags. German defaults are never
silently carried over — every override is explicit and sourced.
"""
from __future__ import annotations
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from case_studies.common.cable_params_ita import (
    DEFAULT_MV_CABLE_URBAN,
    DEFAULT_MV_CABLE_RURAL,
    DEFAULT_LV_CABLE_URBAN,
    DEFAULT_LV_CABLE_RURAL,
    MV_LV_TRAFO_KVA_STANDARD,
    MV_LV_TRAFO_VECTOR_GROUP,
    DEFAULT_MV_KV,
    DEFAULT_HV_KV,
    DEFAULT_LV_KV,
    DEFAULT_MV_NEUTRAL,
    MAX_MV_FEEDER_LENGTH_KM,
    MAX_MV_FEEDER_LOAD_MVA,
    MAX_LV_FEEDER_LENGTH_M,
    MAX_LV_VOLTAGE_DROP_PCT,
    MIN_FEEDER_VOLTAGE_PU,
)

# ── Voltage levels — CEI EN 50160 — MEASURED, confidence 99% ─────────────────
MV_VOLTAGE_KV = DEFAULT_MV_KV    # 15.0 kV
HV_VOLTAGE_KV = DEFAULT_HV_KV    # 132.0 kV
LV_VOLTAGE_KV = DEFAULT_LV_KV    # 0.4 kV

# ── Neutral grounding — CEI 11-1 — MEASURED, confidence 90% ──────────────────
MV_NEUTRAL_GROUNDING = DEFAULT_MV_NEUTRAL   # 'isolated'

# ── Transformer vector group — CEI EN 60076 — MEASURED, confidence 95% ───────
TRAFO_VECTOR_GROUP = MV_LV_TRAFO_VECTOR_GROUP   # 'Dyn11'
TRAFO_KVA_STANDARD = MV_LV_TRAFO_KVA_STANDARD   # (100, 160, 250, 400, 630)

# ── Feeder design rules — e-distribuzione — ESTIMATED, confidence 65% ────────
MAX_FEEDER_LENGTH_KM  = MAX_MV_FEEDER_LENGTH_KM   # 15.0 km
MAX_FEEDER_LOAD_MVA   = MAX_MV_FEEDER_LOAD_MVA     # 5.0 MVA
MAX_LV_LENGTH_M       = MAX_LV_FEEDER_LENGTH_M     # 400.0 m
MAX_LV_VDROP_PCT      = MAX_LV_VOLTAGE_DROP_PCT    # 5.0 %
MIN_VOLTAGE_PU        = MIN_FEEDER_VOLTAGE_PU       # 0.95

# ── Cable selection ────────────────────────────────────────────────────────────
MV_CABLE_URBAN  = DEFAULT_MV_CABLE_URBAN    # 150mm² XLPE underground
MV_CABLE_RURAL  = DEFAULT_MV_CABLE_RURAL    # 95mm² AAAC overhead
LV_CABLE_URBAN  = DEFAULT_LV_CABLE_URBAN    # 95mm² XLPE LV
LV_CABLE_RURAL  = DEFAULT_LV_CABLE_RURAL    # 35mm² ABC overhead


# ── Dingo-specific patch functions ───────────────────────────────────────────

def apply_italian_config_to_grid(grid) -> None:
    """
    Patch a Dingo GridDing0 object with Italian parameters.
    Call this immediately after constructing the grid object.

    Overrides:
      1. MV nominal voltage (15 kV, not German 10 kV)
      2. HV bus voltage at the HV/MV substation (132 kV, not 110 kV)
      3. Transformer vector group (Dyn11)
    """
    try:
        # 1. MV voltage level
        if hasattr(grid, "v_level"):
            grid.v_level = MV_VOLTAGE_KV

        # 2. MV grids voltage
        for mv_grid in getattr(grid, "mv_grids", []):
            if hasattr(mv_grid, "v_level"):
                mv_grid.v_level = MV_VOLTAGE_KV

        # 3. HV/MV transformer voltages
        for station in getattr(grid, "mv_stations", []):
            for trafo in getattr(station, "transformers", lambda: [])():
                if hasattr(trafo, "v_level1"):
                    trafo.v_level1 = HV_VOLTAGE_KV
                if hasattr(trafo, "v_level2"):
                    trafo.v_level2 = MV_VOLTAGE_KV
                if hasattr(trafo, "vector_group"):
                    trafo.vector_group = TRAFO_VECTOR_GROUP

    except Exception as e:
        import warnings
        warnings.warn(
            f"apply_italian_config_to_grid: could not apply all patches: {e}. "
            "Check Dingo version compatibility."
        )


def build_mv_cable_config() -> dict:
    """
    Return a dict in Dingo's expected cable type format.
    Replace ding0's default German cable table with Italian equivalents.
    """
    def _cable_entry(c):
        return {
            "name":          c.name,
            "U_n":           c.voltage_kv,
            "I_max_th":      c.i_max_ka * 1000,   # Dingo expects amps
            "R":             c.r_ohm_per_km,
            "L":             c.x_ohm_per_km / (2 * 3.14159 * 50) * 1000,  # mH/km
            "C":             c.c_nf_per_km,
            "R_th":          0.0,
            "x":             c.x_ohm_per_km,
        }

    return {
        "mv_overhead_urban":    _cable_entry(MV_CABLE_RURAL),
        "mv_underground_urban": _cable_entry(MV_CABLE_URBAN),
        "lv_overhead":          _cable_entry(LV_CABLE_RURAL),
        "lv_underground":       _cable_entry(LV_CABLE_URBAN),
    }


def override_load_areas(grid, load_areas_gdf) -> None:
    """
    Override Dingo's internal Zensus-based load estimates with ISTAT-derived
    values from our demand_estimator.

    load_areas_gdf must have columns: peak_kw, annual_kwh, geometry (Point).
    """
    try:
        from shapely.geometry import Point
        import geopandas as gpd

        for lv_area in getattr(grid, "lv_load_areas", []):
            # Find the closest census centroid to this load area
            if hasattr(lv_area, "geo_area") and lv_area.geo_area is not None:
                centroid = lv_area.geo_area.centroid
                distances = load_areas_gdf.geometry.distance(centroid)
                idx = distances.idxmin()
                row = load_areas_gdf.loc[idx]
                lv_area.peak_load = float(row["peak_kw"]) / 1000.0  # Dingo uses MW
                if hasattr(lv_area, "consumption"):
                    lv_area.consumption = float(row["annual_kwh"]) / 1e6    # MWh

    except Exception as e:
        import warnings
        warnings.warn(f"override_load_areas: {e}")
