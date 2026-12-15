"""
Tests for Case Study 2: Bergamo (Lombardia, region 3).

Bergamo is the "best-data" case: Lombardia has the highest HV voltage fill
rate (4,759 lines with voltage). Tests verify data retrieval, demand estimation,
and pipeline integrity with real DB data where available.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# ── Unit tests (no DB required) ──────────────────────────────────────────────

def test_case_study_config_exists():
    from case_studies.common.area_selector import CASE_STUDIES
    assert "bergamo" in CASE_STUDIES
    cfg = CASE_STUDIES["bergamo"]
    assert cfg["area_id"] == "ITA_003_BERGAMO"
    assert len(cfg["bbox"]) == 4


def test_bergamo_bbox_is_in_lombardia():
    from case_studies.common.area_selector import CASE_STUDIES
    bbox = CASE_STUDIES["bergamo"]["bbox"]
    min_lon, min_lat, max_lon, max_lat = bbox
    # Bergamo is in northern Italy (Lombardia)
    assert 9.0 < min_lon < 11.0
    assert 45.0 < min_lat < 46.5


def test_demand_estimator_with_dwellings():
    from case_studies.common.demand_estimator import estimate_section_demand
    # Bergamo city centre: ~2,000 dwellings per km²
    result = estimate_section_demand(
        population=4800, dwellings=2000, area_ha=100.0, land_use_code=1
    )
    assert result["load_type"] == "residential"
    # 2000 dwellings × 0.55 kW = 1100 kW
    assert abs(result["peak_kw"] - 1100.0) < 1.0
    assert result["quality_tag"] == "ESTIMATED"
    assert result["confidence_pct"] >= 65.0


def test_voronoi_assignment_multiple_stations():
    """Voronoi assigns all consumers to the nearest station."""
    import geopandas as gpd
    from shapely.geometry import Point
    import pandas as pd
    from case_studies.pylovo_wrapper.run_pylovo import _assign_consumers_to_stations

    stations = gpd.GeoDataFrame(
        {"geometry": [Point(9.67, 45.69), Point(9.70, 45.70)]},
        crs="EPSG:4326",
    )
    consumers = gpd.GeoDataFrame(
        {
            "consumer_type": ["SFH"] * 10,
            "annual_kwh":    [2700.0] * 10,
            "geometry": [
                Point(9.67 + i * 0.003, 45.69 + (i % 3) * 0.002)
                for i in range(10)
            ],
        },
        crs="EPSG:4326",
    )
    assignments = _assign_consumers_to_stations(
        stations, consumers, bbox=(9.62, 45.66, 9.78, 45.74)
    )
    assert len(assignments) == 2
    total_assigned = sum(len(c) for _, c in assignments)
    assert total_assigned == 10


def test_dingo_italian_config_voltage():
    """Italian config must use 15 kV MV, not the German 10 kV."""
    from case_studies.dingo_wrapper.italian_config import MV_VOLTAGE_KV, HV_VOLTAGE_KV
    assert MV_VOLTAGE_KV == 15.0
    assert HV_VOLTAGE_KV == 132.0


def test_trafo_sizing():
    from case_studies.common.cable_params_ita import get_closest_standard_trafo_kva
    # 200 kVA load → 250 kVA transformer
    assert get_closest_standard_trafo_kva(180.0) == 250
    # 50 kVA → 100 kVA
    assert get_closest_standard_trafo_kva(45.0) == 100
    # 700 kVA → 630 kVA (cap at largest standard size)
    assert get_closest_standard_trafo_kva(700.0) == 630


def test_kpi_plausibility_scoring():
    from case_studies.comparison.kpi_calculator import score_plausibility
    # Values within range should score 1.0
    kpis_good = {
        "avg_mv_feeder_length_km": 8.5,
        "specific_length_m_per_kw": 15.0,   # in (8, 25)
        "peak_density_mw_per_km2": 20.0,    # in (5, 40)
    }
    scores = score_plausibility(kpis_good)
    assert scores["avg_mv_feeder_length_km"] == pytest.approx(1.0, abs=1e-3)
    assert scores["specific_length_m_per_kw"] == pytest.approx(1.0, abs=1e-3)

    # Value far outside range should score < 0.5
    kpis_bad = {"avg_mv_feeder_length_km": 100.0}
    scores_bad = score_plausibility(kpis_bad)
    assert scores_bad["avg_mv_feeder_length_km"] < 0.5


def test_compare_tools_returns_dataframe():
    from case_studies.comparison.kpi_calculator import compare_tools
    import pandas as pd
    dingo_kpis  = {"avg_mv_feeder_length_km": 8.0, "lv_length_km": 50.0, "plausibility": {}}
    pylovo_kpis = {"avg_mv_feeder_length_km": None, "lv_length_km": 45.0, "plausibility": {}}
    df = compare_tools(dingo_kpis, pylovo_kpis)
    assert isinstance(df, pd.DataFrame)
    assert "kpi" in df.columns
    assert "delta_pct" in df.columns


def test_graph_metrics_simple_tree():
    """A simple star graph must have cyclomatic_number = 0."""
    import geopandas as gpd
    from shapely.geometry import LineString
    from case_studies.comparison.graph_metrics import compute_graph_metrics

    # 3-star: centre (0,0) connected to 3 leaves
    lines = gpd.GeoDataFrame(
        {"geometry": [
            LineString([(0, 0), (100, 0)]),
            LineString([(0, 0), (0, 100)]),
            LineString([(0, 0), (-100, 0)]),
        ]},
        crs="EPSG:32632",
    ).to_crs("EPSG:4326")

    metrics = compute_graph_metrics(lines)
    assert metrics["cyclomatic_number"] == 0
    assert metrics["n_edges"] == 3
    assert metrics["n_nodes"] == 4


def test_building_type_mapping():
    from case_studies.pylovo_wrapper.italian_config import map_building_type
    assert map_building_type("apartments") == "MFH"
    assert map_building_type("house") == "SFH"
    assert map_building_type("industrial") == "IND"
    assert map_building_type("yes") == "MFH"   # Italian default
    assert map_building_type("") == "MFH"


# ── Smoke tests ───────────────────────────────────────────────────────────────

@pytest.mark.smoke
def test_fetch_external_data_verify_without_download():
    """Verify function runs without crashing even if data is absent."""
    from scripts.fetch_external_data import verify_comune
    # Should return False (data not yet downloaded) without raising
    result = verify_comune("bergamo")
    assert isinstance(result, bool)


@pytest.mark.smoke
def test_topology_builder_on_synthetic_lines():
    """Topology builder runs on synthetic line data."""
    import geopandas as gpd
    from shapely.geometry import LineString
    from case_studies.common.topology_builder import extract_endpoints, build_edge_list

    lines = gpd.GeoDataFrame(
        {"geometry": [
            LineString([(9.67, 45.69), (9.675, 45.692)]),
            LineString([(9.675, 45.692), (9.68, 45.694)]),
        ], "voltage": [15.0, 15.0]},
        crs="EPSG:4326",
    )
    endpoints = extract_endpoints(lines)
    assert len(endpoints) >= 3   # at least 3 unique endpoints for 2 connected segments
