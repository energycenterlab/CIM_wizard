"""
Italian-specific configuration for PyLovo.

PyLovo generates LV (0.4 kV) networks from MV/LV substation locations and
load points (buildings). It works at the LV level only.

In the comparison study:
  - MV network → from Dingo
  - LV network → Dingo LV vs PyLovo LV (head-to-head)
"""
from __future__ import annotations
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from case_studies.common.cable_params_ita import (
    DEFAULT_LV_CABLE_URBAN,
    DEFAULT_LV_CABLE_RURAL,
    MV_LV_TRAFO_KVA_STANDARD,
    MV_LV_TRAFO_VECTOR_GROUP,
    MAX_LV_FEEDER_LENGTH_M,
    MAX_LV_VOLTAGE_DROP_PCT,
    DEFAULT_LV_KV,
    DEFAULT_MV_KV,
)

# ── LV standards — CEI EN 50160 — MEASURED, confidence 92% ───────────────────
LV_NOMINAL_V         = 400.0          # 3-phase 400 V / 1-phase 230 V
LV_NOMINAL_KV        = DEFAULT_LV_KV  # 0.4
MV_LV_TRAFO_KV       = DEFAULT_MV_KV  # 15.0 kV primary

# ── Design limits — CEI 0-21 + e-distribuzione — ESTIMATED, confidence 65% ───
LV_MAX_FEEDER_M      = MAX_LV_FEEDER_LENGTH_M   # 400 m
LV_MAX_VDROP_PCT     = MAX_LV_VOLTAGE_DROP_PCT  # 5 %

# ── Standard transformer sizes — CEI EN 60076 — MEASURED, confidence 95% ─────
TRAFO_KVA_STANDARD   = MV_LV_TRAFO_KVA_STANDARD  # (100, 160, 250, 400, 630)
TRAFO_VECTOR_GROUP   = MV_LV_TRAFO_VECTOR_GROUP    # 'Dyn11'

# ── Cables
LV_CABLE_URBAN  = DEFAULT_LV_CABLE_URBAN
LV_CABLE_RURAL  = DEFAULT_LV_CABLE_RURAL

# ── Building type mapping: OSM tag → PyLovo consumer category ────────────────
# Source: PyLovo documentation + CEI 0-21 consumer categories
# Tag: ASSUMED, confidence 55% (OSM building tags are inconsistent)
BUILDING_TYPE_MAP = {
    # Residential
    "house":        "SFH",    # Single-Family Home
    "detached":     "SFH",
    "semidetached": "SFH",
    "bungalow":     "SFH",
    "apartments":   "MFH",    # Multi-Family Home
    "residential":  "MFH",
    "dormitory":    "MFH",
    "terrace":      "MFH",
    "block":        "MFH",
    # Tertiary / commercial
    "commercial":   "TH",
    "retail":       "TH",
    "office":       "TH",
    "hotel":        "TH",
    "supermarket":  "TH",
    "shop":         "TH",
    "mall":         "TH",
    # Industrial
    "industrial":   "IND",
    "warehouse":    "IND",
    "factory":      "IND",
    "manufacture":  "IND",
    # Default
    "yes":          "MFH",   # unspecified → assume multi-family in Italy
}

# ── Annual consumption per building type — ARERA 2022 — MEASURED, conf 85% ───
CONSUMPTION_KWH_PER_YEAR = {
    "SFH":  2700.0,     # single-family dwelling
    "MFH":  2400.0,     # per apartment unit
    "TH":   8000.0,     # tertiary (small shop/office average)
    "IND":  50000.0,    # industrial unit (highly variable — ESTIMATED, conf 40%)
}


def map_building_type(osm_building_tag: str) -> str:
    """Map an OSM building tag to a PyLovo consumer category."""
    if not osm_building_tag:
        return "MFH"
    return BUILDING_TYPE_MAP.get(str(osm_building_tag).lower(), "MFH")


def get_annual_kwh(consumer_type: str, unit_count: int = 1) -> float:
    """Return annual consumption in kWh for a building with unit_count units."""
    return CONSUMPTION_KWH_PER_YEAR.get(consumer_type, 2400.0) * max(unit_count, 1)
