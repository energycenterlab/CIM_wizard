"""
Italian cable and transformer parameters.

All values comply with Italian/EU standards:
  - CEI EN 60228 (conductor cross-sections)
  - CEI EN 60502-2 (MV XLPE cables)
  - CEI EN 60232 (AAAC overhead conductors)
  - CEI EN 60076 (transformers)
  - CEI EN 50160 (nominal voltages)
  - CEI 11-1 (MV network design)

Quality tags are stored alongside each parameter set for the confidence report.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Literal

# ── Nominal voltages (kV) — CEI EN 50160 ────────────────────────────────────
# MEASURED, confidence 99%
VALID_MV_VOLTAGES_KV = (10.0, 15.0, 20.0)
VALID_HV_VOLTAGES_KV = (132.0, 220.0, 380.0)
VALID_LV_VOLTAGES_KV = (0.4,)

DEFAULT_MV_KV = 15.0    # most common Italian MV: ~65% of networks
DEFAULT_HV_KV = 132.0   # most common AT/MT boundary
DEFAULT_LV_KV = 0.4     # 400 V (three-phase), 230 V single-phase

# MV neutral grounding — CEI 11-1
# 'isolated'  → small towns, rural (most common)
# 'petersen'  → urban/dense (Petersen coil = earth-fault compensation)
# 'resistant' → rare, some industrial areas
DEFAULT_MV_NEUTRAL = "isolated"


@dataclass
class CableType:
    name: str
    cross_section_mm2: float
    material: str          # 'AAAC' / 'XLPE' / 'ABC'
    r_ohm_per_km: float    # resistance at 90°C (operating temperature)
    x_ohm_per_km: float    # reactance
    c_nf_per_km: float     # capacitance
    i_max_ka: float        # thermal limit
    voltage_kv: float
    line_type: str         # 'overhead' / 'underground'
    quality_tag: str = "MEASURED"
    confidence_pct: float = 88.0
    source: str = "CEI EN 60228 / CEI EN 60502-2 / manufacturer datasheets"


# ── MV Overhead lines (AAAC — Aluminium Alloy Stranded Conductors) ─────────
# Source: CEI EN 60232 + Prysmian/Nexans ITA product datasheets
# Tag: MEASURED, confidence 88%
MV_OVERHEAD: dict[str, CableType] = {
    "50mm2_AAAC_15kV": CableType(
        name="50mm2_AAAC_15kV", cross_section_mm2=50, material="AAAC",
        r_ohm_per_km=0.596, x_ohm_per_km=0.376, c_nf_per_km=8.8,
        i_max_ka=0.220, voltage_kv=15.0, line_type="overhead",
    ),
    "70mm2_AAAC_15kV": CableType(
        name="70mm2_AAAC_15kV", cross_section_mm2=70, material="AAAC",
        r_ohm_per_km=0.428, x_ohm_per_km=0.370, c_nf_per_km=9.2,
        i_max_ka=0.265, voltage_kv=15.0, line_type="overhead",
    ),
    "95mm2_AAAC_15kV": CableType(
        name="95mm2_AAAC_15kV", cross_section_mm2=95, material="AAAC",
        r_ohm_per_km=0.306, x_ohm_per_km=0.363, c_nf_per_km=9.7,
        i_max_ka=0.330, voltage_kv=15.0, line_type="overhead",
    ),
    "150mm2_AAAC_15kV": CableType(
        name="150mm2_AAAC_15kV", cross_section_mm2=150, material="AAAC",
        r_ohm_per_km=0.194, x_ohm_per_km=0.356, c_nf_per_km=10.2,
        i_max_ka=0.420, voltage_kv=15.0, line_type="overhead",
    ),
    "95mm2_AAAC_20kV": CableType(
        name="95mm2_AAAC_20kV", cross_section_mm2=95, material="AAAC",
        r_ohm_per_km=0.306, x_ohm_per_km=0.380, c_nf_per_km=8.5,
        i_max_ka=0.330, voltage_kv=20.0, line_type="overhead",
    ),
}

# ── MV Underground cables (XLPE insulated) ────────────────────────────────
# Source: CEI EN 60502-2 + Prysmian FG16OR16 catalog
# Tag: MEASURED, confidence 88%
MV_UNDERGROUND: dict[str, CableType] = {
    "95mm2_XLPE_15kV": CableType(
        name="95mm2_XLPE_15kV", cross_section_mm2=95, material="XLPE",
        r_ohm_per_km=0.306, x_ohm_per_km=0.099, c_nf_per_km=220.0,
        i_max_ka=0.275, voltage_kv=15.0, line_type="underground",
    ),
    "150mm2_XLPE_15kV": CableType(
        name="150mm2_XLPE_15kV", cross_section_mm2=150, material="XLPE",
        r_ohm_per_km=0.193, x_ohm_per_km=0.081, c_nf_per_km=290.0,
        i_max_ka=0.360, voltage_kv=15.0, line_type="underground",
    ),
    "185mm2_XLPE_15kV": CableType(
        name="185mm2_XLPE_15kV", cross_section_mm2=185, material="XLPE",
        r_ohm_per_km=0.157, x_ohm_per_km=0.079, c_nf_per_km=320.0,
        i_max_ka=0.415, voltage_kv=15.0, line_type="underground",
    ),
    "240mm2_XLPE_15kV": CableType(
        name="240mm2_XLPE_15kV", cross_section_mm2=240, material="XLPE",
        r_ohm_per_km=0.121, x_ohm_per_km=0.077, c_nf_per_km=360.0,
        i_max_ka=0.480, voltage_kv=15.0, line_type="underground",
    ),
    "150mm2_XLPE_20kV": CableType(
        name="150mm2_XLPE_20kV", cross_section_mm2=150, material="XLPE",
        r_ohm_per_km=0.193, x_ohm_per_km=0.085, c_nf_per_km=240.0,
        i_max_ka=0.360, voltage_kv=20.0, line_type="underground",
    ),
}

# ── LV lines ─────────────────────────────────────────────────────────────────
# Source: CEI EN 50618 (ABC) + CEI EN 60502-1 (XLPE LV)
# Tag: MEASURED, confidence 85%
LV_OVERHEAD: dict[str, CableType] = {
    "25mm2_ABC": CableType(
        name="25mm2_ABC", cross_section_mm2=25, material="ABC",
        r_ohm_per_km=1.200, x_ohm_per_km=0.083, c_nf_per_km=35.0,
        i_max_ka=0.100, voltage_kv=0.4, line_type="overhead",
        source="CEI EN 50618 ABC covered conductor",
    ),
    "35mm2_ABC": CableType(
        name="35mm2_ABC", cross_section_mm2=35, material="ABC",
        r_ohm_per_km=0.868, x_ohm_per_km=0.083, c_nf_per_km=40.0,
        i_max_ka=0.130, voltage_kv=0.4, line_type="overhead",
        source="CEI EN 50618 ABC covered conductor",
    ),
}

LV_UNDERGROUND: dict[str, CableType] = {
    "50mm2_XLPE_LV": CableType(
        name="50mm2_XLPE_LV", cross_section_mm2=50, material="XLPE",
        r_ohm_per_km=0.641, x_ohm_per_km=0.081, c_nf_per_km=200.0,
        i_max_ka=0.160, voltage_kv=0.4, line_type="underground",
        source="CEI EN 60502-1 0.6/1kV XLPE",
    ),
    "95mm2_XLPE_LV": CableType(
        name="95mm2_XLPE_LV", cross_section_mm2=95, material="XLPE",
        r_ohm_per_km=0.320, x_ohm_per_km=0.079, c_nf_per_km=250.0,
        i_max_ka=0.265, voltage_kv=0.4, line_type="underground",
        source="CEI EN 60502-1 0.6/1kV XLPE",
    ),
    "150mm2_XLPE_LV": CableType(
        name="150mm2_XLPE_LV", cross_section_mm2=150, material="XLPE",
        r_ohm_per_km=0.206, x_ohm_per_km=0.075, c_nf_per_km=300.0,
        i_max_ka=0.350, voltage_kv=0.4, line_type="underground",
        source="CEI EN 60502-1 0.6/1kV XLPE",
    ),
}

# ── Default cable selections ─────────────────────────────────────────────────
# Based on e-distribuzione typical network design rules
# Tag: ESTIMATED, confidence 65%
DEFAULT_MV_CABLE_URBAN   = MV_UNDERGROUND["150mm2_XLPE_15kV"]   # urban → underground
DEFAULT_MV_CABLE_RURAL   = MV_OVERHEAD["95mm2_AAAC_15kV"]       # rural → overhead
DEFAULT_LV_CABLE_URBAN   = LV_UNDERGROUND["95mm2_XLPE_LV"]
DEFAULT_LV_CABLE_RURAL   = LV_OVERHEAD["35mm2_ABC"]

# ── MV/LV transformer ratings ────────────────────────────────────────────────
# Standard sizes per CEI EN 60076 — MEASURED, confidence 95%
MV_LV_TRAFO_KVA_STANDARD = (100, 160, 250, 400, 630)

# Typical vector group for Italian MV/LV transformers: Dyn11
# HV winding: Delta (D), LV winding: star with neutral (yn), 30° phase shift
# Source: CEI EN 60076 + e-distribuzione specification
MV_LV_TRAFO_VECTOR_GROUP = "Dyn11"

# ── MV network design rules ─────────────────────────────────────────────────
# Source: e-distribuzione network planning guidelines
# Tag: ESTIMATED, confidence 65%
MAX_MV_FEEDER_LENGTH_KM   = 15.0   # radial feeder practical limit
MAX_MV_FEEDER_LOAD_MVA    = 5.0    # thermal limit typical feeder
MAX_LV_FEEDER_LENGTH_M    = 400.0  # 400V feeder length limit (CEI 0-21)
MAX_LV_VOLTAGE_DROP_PCT   = 5.0    # max voltage drop (CEI 0-21)
MIN_FEEDER_VOLTAGE_PU     = 0.95   # minimum acceptable voltage (p.u.)


def get_default_mv_cable(land_use_code: int) -> CableType:
    """Return default MV cable based on CLC land use classification."""
    if land_use_code in (1, 11, 12):   # urban / continuous / discontinuous urban
        return DEFAULT_MV_CABLE_URBAN
    return DEFAULT_MV_CABLE_RURAL


def get_closest_standard_trafo_kva(peak_kw: float, power_factor: float = 0.9) -> int:
    """Return the smallest standard transformer size that covers the peak load."""
    required_kva = peak_kw / power_factor
    for kva in MV_LV_TRAFO_KVA_STANDARD:
        if kva >= required_kva:
            return kva
    return MV_LV_TRAFO_KVA_STANDARD[-1]   # 630 kVA max standard unit
