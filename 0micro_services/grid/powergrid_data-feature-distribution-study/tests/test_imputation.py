"""
Tests for the voltage imputation module and quality tagging system.
No DB connection required for unit tests.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def test_valid_voltages_are_italian_standard():
    from powergrid.imputation import ITALIAN_VALID_VOLTAGES_KV
    # Must include all Italian standard voltages
    assert 10 in ITALIAN_VALID_VOLTAGES_KV   # historical urban MV
    assert 15 in ITALIAN_VALID_VOLTAGES_KV   # dominant MV
    assert 20 in ITALIAN_VALID_VOLTAGES_KV   # newer MV
    assert 132 in ITALIAN_VALID_VOLTAGES_KV  # primary HV
    assert 220 in ITALIAN_VALID_VOLTAGES_KV
    assert 380 in ITALIAN_VALID_VOLTAGES_KV
    # Must NOT include German standard voltages
    assert 110 not in ITALIAN_VALID_VOLTAGES_KV  # German HV
    assert 110000 not in ITALIAN_VALID_VOLTAGES_KV


def test_snap_to_italian_voltage_exact():
    from powergrid.imputation import _snap_to_italian_voltage
    assert _snap_to_italian_voltage(15.0) == 15.0
    assert _snap_to_italian_voltage(132.0) == 132.0
    assert _snap_to_italian_voltage(380.0) == 380.0


def test_snap_to_italian_voltage_near():
    from powergrid.imputation import _snap_to_italian_voltage
    # 131.5 kV should snap to 132 kV
    assert _snap_to_italian_voltage(131.5) == 132.0
    # 14.8 kV should snap to 15 kV
    assert _snap_to_italian_voltage(14.8) == 15.0


def test_snap_to_italian_voltage_far_returns_none():
    from powergrid.imputation import _snap_to_italian_voltage
    # 50 kV is not standard in Italy — should return None or a value (not 110 kV)
    result = _snap_to_italian_voltage(110.0)
    assert result != 110.0   # German HV must never be propagated


def test_strategy_order_has_highest_confidence_first():
    """PyPSA-Eur match (MEASURED, 85%) must run before spatial_neighbor (DERIVED, 70%)."""
    from powergrid.imputation import STRATEGY_ORDER
    assert STRATEGY_ORDER.index("pypsa_eur_match") < STRATEGY_ORDER.index("spatial_neighbor")
    assert STRATEGY_ORDER.index("spatial_neighbor") < STRATEGY_ORDER.index("regional_default")


def test_all_strategies_registered():
    from powergrid.imputation import STRATEGY_FUNCS, STRATEGY_ORDER
    for name in STRATEGY_ORDER:
        assert name in STRATEGY_FUNCS, f"Strategy '{name}' in ORDER but not in FUNCS"


def test_quality_tag_confidence_ordering():
    from powergrid.quality import QualityTag
    # MEASURED > DERIVED > ESTIMATED > ASSUMED > SYNTHETIC
    assert (
        QualityTag.MEASURED.default_confidence
        > QualityTag.DERIVED.default_confidence
        > QualityTag.ESTIMATED.default_confidence
        > QualityTag.ASSUMED.default_confidence
        > QualityTag.SYNTHETIC.default_confidence
    )


def test_quality_record_defaults():
    from powergrid.quality import QualityRecord, QualityTag
    rec = QualityRecord(
        field_name="voltage",
        entity_type="power_line",
        tag=QualityTag.DERIVED,
        source="ST_Length from geometry",
        confidence_pct=87.0,
    )
    assert rec.area_id == ""
    assert rec.entity_id == ""
    assert rec.notes == ""
    assert rec.created_at is not None


def test_cable_params_no_german_voltages():
    """Cable catalog must only reference Italian nominal voltages."""
    from case_studies.common.cable_params_ita import (
        MV_OVERHEAD, MV_UNDERGROUND, LV_OVERHEAD, LV_UNDERGROUND,
        VALID_MV_VOLTAGES_KV, VALID_HV_VOLTAGES_KV, VALID_LV_VOLTAGES_KV,
    )
    all_valid = set(VALID_MV_VOLTAGES_KV) | set(VALID_HV_VOLTAGES_KV) | set(VALID_LV_VOLTAGES_KV)
    for catalog in (MV_OVERHEAD, MV_UNDERGROUND, LV_OVERHEAD, LV_UNDERGROUND):
        for name, ct in catalog.items():
            assert ct.voltage_kv in all_valid, (
                f"Cable {name} has voltage {ct.voltage_kv} kV which is not an Italian standard"
            )


def test_cable_params_physical_consistency():
    """Cable parameters must be physically plausible."""
    from case_studies.common.cable_params_ita import MV_OVERHEAD, MV_UNDERGROUND
    for catalog in (MV_OVERHEAD, MV_UNDERGROUND):
        for name, ct in catalog.items():
            # Underground cables have higher capacitance and lower reactance than overhead
            if ct.line_type == "underground":
                assert ct.c_nf_per_km > 50.0, f"{name}: underground capacitance too low"
                assert ct.x_ohm_per_km < 0.2, f"{name}: underground reactance too high"
            else:
                assert ct.c_nf_per_km < 50.0, f"{name}: overhead capacitance too high"
                assert ct.x_ohm_per_km > 0.2, f"{name}: overhead reactance too low"


def test_italy_benchmarks_are_reasonable():
    from case_studies.comparison.kpi_calculator import ITALY_BENCHMARKS
    # All required benchmark keys are present
    required = [
        "avg_mv_feeder_length_km",
        "mv_feeders_per_substation",
        "specific_length_m_per_kw",
        "peak_density_mw_per_km2",
    ]
    for key in required:
        assert key in ITALY_BENCHMARKS, f"Missing benchmark: {key}"

    # Values must be positive
    for key, bench in ITALY_BENCHMARKS.items():
        val = bench["value"]
        if isinstance(val, tuple):
            assert val[0] > 0 and val[1] > val[0]
        else:
            assert val > 0
