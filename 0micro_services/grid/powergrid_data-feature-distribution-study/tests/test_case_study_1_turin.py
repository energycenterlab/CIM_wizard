"""
Tests for Case Study 1: Turin (Piemonte, region 1).

Turin has near-zero data in the DB (601 records, 0 substations) so these
tests verify the fallback logic and quality tagging, not data richness.

Smoke tests use no DB connection and tiny synthetic data to complete quickly.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# ── Unit tests (no DB required) ───────────────────────────────────────────────

def test_case_study_config_exists():
    from case_studies.common.area_selector import CASE_STUDIES
    assert "torino" in CASE_STUDIES
    cfg = CASE_STUDIES["torino"]
    assert cfg["area_id"] == "ITA_001_TORINO"
    assert len(cfg["bbox"]) == 4


def test_bbox_is_valid():
    from case_studies.common.area_selector import CASE_STUDIES
    bbox = CASE_STUDIES["torino"]["bbox"]
    min_lon, min_lat, max_lon, max_lat = bbox
    assert min_lon < max_lon
    assert min_lat < max_lat
    # Must be within Italy
    assert 6.0 < min_lon < 19.0
    assert 36.0 < min_lat < 48.0


def test_synthetic_substation_fallback():
    """When DB returns 0 substations, 2 synthetic nodes are created."""
    from case_studies.common.area_selector import _synthetic_substation_fallback, StudyArea
    area = StudyArea(
        comune_name="Torino", istat_code="001272",
        area_id="ITA_001_TORINO", bbox=(7.55, 44.96, 7.80, 45.15),
    )
    gdf, records = _synthetic_substation_fallback(area, [])
    assert len(gdf) == 2
    assert gdf.iloc[0]["voltage"] == 132.0
    assert records[0].tag.value == "SYNTHETIC"
    assert records[0].confidence_pct <= 15.0


def test_demand_estimator_residential():
    from case_studies.common.demand_estimator import estimate_section_demand
    result = estimate_section_demand(
        population=500, dwellings=200, area_ha=5.0, land_use_code=1
    )
    assert result["peak_kw"] > 0
    assert result["annual_kwh"] > 0
    assert result["load_type"] == "residential"
    assert result["quality_tag"] in ("ESTIMATED", "ASSUMED")
    # Sanity: 200 dwellings × 0.55 kW = 110 kW
    assert 50 < result["peak_kw"] < 500


def test_demand_estimator_zero_population():
    from case_studies.common.demand_estimator import estimate_section_demand
    result = estimate_section_demand(
        population=0, dwellings=0, area_ha=2.0, land_use_code=1
    )
    assert result["peak_kw"] == 0.0
    assert result["quality_tag"] == "SYNTHETIC"
    assert result["confidence_pct"] <= 10.0


def test_demand_estimator_industrial():
    from case_studies.common.demand_estimator import estimate_section_demand
    result = estimate_section_demand(
        population=0, dwellings=0, area_ha=10.0, land_use_code=13
    )
    assert result["load_type"] == "industrial"
    assert result["peak_kw"] > 0


def test_italian_voltage_constraint():
    """Imputation must never assign non-standard voltages."""
    from powergrid.imputation import ITALIAN_VALID_VOLTAGES_KV, _snap_to_italian_voltage
    assert 10 in ITALIAN_VALID_VOLTAGES_KV
    assert 15 in ITALIAN_VALID_VOLTAGES_KV
    assert 20 in ITALIAN_VALID_VOLTAGES_KV
    assert 132 in ITALIAN_VALID_VOLTAGES_KV
    # Non-standard values should snap or return None
    result = _snap_to_italian_voltage(110.0)  # German HV — not Italian
    assert result != 110.0
    result_italian = _snap_to_italian_voltage(131.5)
    assert result_italian == 132.0


def test_quality_tag_enum():
    from powergrid.quality import QualityTag
    tags = [t.value for t in QualityTag]
    assert "MEASURED" in tags
    assert "SYNTHETIC" in tags
    # SYNTHETIC should have the lowest default confidence
    assert QualityTag.SYNTHETIC.default_confidence < QualityTag.MEASURED.default_confidence


def test_quality_record_creation():
    from powergrid.quality import QualityRecord, QualityTag
    rec = QualityRecord(
        field_name="voltage",
        entity_type="power_line",
        tag=QualityTag.ASSUMED,
        source="test",
        confidence_pct=30.0,
        area_id="ITA_001_TORINO",
    )
    assert rec.confidence_pct == 30.0
    assert rec.tag == QualityTag.ASSUMED


# ── Smoke tests (may require conda env but no DB) ────────────────────────────

@pytest.mark.smoke
def test_dingo_import_or_hint():
    """Dingo should either import cleanly or give a clear install message."""
    try:
        from ding0.core import NetworkDing0
        assert NetworkDing0 is not None
    except ImportError as e:
        pytest.skip(f"ding0 not installed: {e}")


@pytest.mark.smoke
def test_pylovo_import_or_hint():
    """PyLovo should either import cleanly or the fallback MST is used."""
    try:
        import pylovo
    except (ImportError, ValueError):
        # MST fallback must be available (ValueError if pylovo installed but missing DB config)
        from case_studies.pylovo_wrapper.run_pylovo import _run_mst_fallback
        assert callable(_run_mst_fallback)


@pytest.mark.smoke
def test_cable_params_completeness():
    """All cable type dictionaries must be non-empty and have required fields."""
    from case_studies.common.cable_params_ita import (
        MV_OVERHEAD, MV_UNDERGROUND, LV_OVERHEAD, LV_UNDERGROUND
    )
    for catalog in (MV_OVERHEAD, MV_UNDERGROUND, LV_OVERHEAD, LV_UNDERGROUND):
        assert len(catalog) > 0
        for name, ct in catalog.items():
            assert ct.r_ohm_per_km > 0
            assert ct.x_ohm_per_km > 0
            assert ct.i_max_ka > 0
            assert ct.voltage_kv in (0.4, 10.0, 15.0, 20.0, 132.0)


@pytest.mark.smoke
def test_graph_metrics_on_empty():
    """graph_metrics must handle empty input without crashing."""
    from case_studies.comparison.graph_metrics import compute_graph_metrics
    result = compute_graph_metrics(None)
    assert isinstance(result, dict)


@pytest.mark.smoke
def test_pylovo_mst_fallback_small_area():
    """MST fallback runs on a tiny synthetic dataset."""
    import geopandas as gpd
    from shapely.geometry import Point
    from case_studies.pylovo_wrapper.run_pylovo import _run_mst_fallback

    station = Point(7.68, 45.07)
    consumers = gpd.GeoDataFrame(
        [{"consumer_type": "SFH", "annual_kwh": 2700, "geometry": Point(7.682 + i * 0.001, 45.07)}
         for i in range(5)],
        crs="EPSG:4326",
    )
    result = _run_mst_fallback("TEST_STA_001", "ITA_001_TORINO", station, consumers, conn=None)
    assert result.success or result.error is not None  # must not raise
    if result.success:
        assert result.lv_lines_gdf is not None
