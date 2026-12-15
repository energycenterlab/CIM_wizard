"""
Entry point for running PyLovo on a StudyArea with Italian configuration.

PyLovo generates LV (0.4 kV) networks only. It needs:
  - MV/LV substation locations (from Dingo MV result, or from DB)
  - Building footprints (from OSM) with consumer type and annual consumption

In the study:
  run_pylovo_for_area() accepts a DingoResult to reuse its MV station locations,
  ensuring both tools are compared on the same MV topology.
"""
from __future__ import annotations

import os
import sys
import time
import warnings
from dataclasses import dataclass, field
from typing import Optional

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import Voronoi
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from case_studies.common.area_selector import StudyArea
from case_studies.pylovo_wrapper.italian_config import (
    LV_MAX_FEEDER_M,
    LV_NOMINAL_KV,
    TRAFO_KVA_STANDARD,
    get_annual_kwh,
    map_building_type,
)
from powergrid.db import run_query
from powergrid.quality import QualityRecord, QualityTag, log_quality_bulk


@dataclass
class PyLovoResult:
    area_id: str
    station_id: str
    lv_lines_gdf: Optional[gpd.GeoDataFrame] = None
    nodes_gdf: Optional[gpd.GeoDataFrame] = None
    metadata: dict = field(default_factory=dict)
    success: bool = False
    error: Optional[str] = None


def run_pylovo_for_area(
    study_area: StudyArea,
    dingo_mv_result=None,    # DingoResult — if provided, reuse its MV station locations
    conn=None,
) -> list[PyLovoResult]:
    """
    Run PyLovo for every MV/LV station in the study area.
    Returns a list of PyLovoResult, one per station.
    """
    # Resolve station locations
    if dingo_mv_result is not None and dingo_mv_result.mv_stations_gdf is not None:
        stations = dingo_mv_result.mv_stations_gdf.copy()
        station_source = "dingo_mv"
    elif study_area.hv_substations is not None and not study_area.hv_substations.empty:
        stations = study_area.hv_substations.copy()
        station_source = "power_substations_db"
    else:
        print(f"  WARN: no MV station locations for PyLovo — cannot run LV generation")
        return []

    if study_area.buildings is None or study_area.buildings.empty:
        print("  WARN: no building footprints — PyLovo cannot generate LV network")
        return []

    # Build consumer dataframe from buildings
    consumers = _build_consumer_gdf(study_area.buildings, study_area.area_id, conn)

    # Assign consumers to stations via Voronoi
    station_consumers = _assign_consumers_to_stations(stations, consumers, study_area.bbox)

    # Run PyLovo per station
    results = []
    for station_idx, (station_row, cons_in_area) in enumerate(station_consumers):
        station_id = f"{study_area.area_id}_STA_{station_idx:03d}"
        result = _run_single_station(
            station_id=station_id,
            area_id=study_area.area_id,
            station_point=station_row.geometry,
            consumers=cons_in_area,
            conn=conn,
        )
        results.append(result)

    successful = sum(1 for r in results if r.success)
    print(f"  PyLovo: {successful}/{len(results)} stations completed")
    return results


def _build_consumer_gdf(
    buildings: gpd.GeoDataFrame, area_id: str, conn
) -> gpd.GeoDataFrame:
    """Convert OSM buildings GeoDataFrame to a consumer points GeoDataFrame."""
    rows = []
    quality_records = []
    for _, bld in buildings.iterrows():
        building_tag = str(bld.get("building", "yes") or "yes")
        consumer_type = map_building_type(building_tag)
        annual_kwh = get_annual_kwh(consumer_type, unit_count=1)
        centroid = bld.geometry.centroid if bld.geometry else None
        if centroid is None:
            continue
        rows.append({
            "consumer_type": consumer_type,
            "annual_kwh":    annual_kwh,
            "building_tag":  building_tag,
            "geometry":      centroid,
        })
        quality_records.append(QualityRecord(
            field_name="annual_kwh", entity_type="building",
            entity_id=str(bld.get("osmid", "")),
            tag=QualityTag.ESTIMATED, confidence_pct=60.0,
            source=f"ARERA 2022 {consumer_type} consumption constant",
            area_id=area_id,
        ))

    if conn and quality_records:
        log_quality_bulk(conn, quality_records[:min(len(quality_records), 5)])

    return gpd.GeoDataFrame(rows, crs="EPSG:4326") if rows else gpd.GeoDataFrame(crs="EPSG:4326")


def _assign_consumers_to_stations(
    stations: gpd.GeoDataFrame,
    consumers: gpd.GeoDataFrame,
    bbox: tuple,
) -> list[tuple]:
    """Voronoi tessellation of stations → assign consumers to nearest station."""
    if stations.empty or consumers.empty:
        return []

    stations = stations.to_crs("EPSG:32632")
    consumers = consumers.to_crs("EPSG:32632")

    station_coords = np.array([[r.geometry.x, r.geometry.y] for _, r in stations.iterrows()])

    if len(station_coords) == 1:
        # Single station — all consumers belong to it
        return [(stations.iloc[0], consumers)]

    # Add 4 far-away mirror points so all Voronoi regions are bounded
    margin = 100_000
    x_min, y_min, x_max, y_max = (
        station_coords[:, 0].min() - margin,
        station_coords[:, 1].min() - margin,
        station_coords[:, 0].max() + margin,
        station_coords[:, 1].max() + margin,
    )
    mirror = np.array([
        [x_min, y_min], [x_max, y_min],
        [x_min, y_max], [x_max, y_max],
    ])
    all_pts = np.vstack([station_coords, mirror])
    vor = Voronoi(all_pts)

    results = []
    for idx, station_row in stations.iterrows():
        region_idx = vor.point_region[list(stations.index).index(idx)]
        region = vor.regions[region_idx]
        if -1 in region or not region:
            # Unbounded region — use bounding box
            cell_polygon = box(x_min, y_min, x_max, y_max)
        else:
            cell_polygon = Polygon([vor.vertices[v] for v in region])

        # Find consumers in this cell
        cell_consumers = consumers[consumers.within(cell_polygon)].copy()
        results.append((station_row, cell_consumers))

    return results


def _run_single_station(
    station_id: str,
    area_id: str,
    station_point,
    consumers: gpd.GeoDataFrame,
    conn,
) -> PyLovoResult:
    """Run PyLovo for one MV/LV station. Falls back to MST heuristic if PyLovo unavailable."""
    t0 = time.time()
    result = PyLovoResult(area_id=area_id, station_id=station_id)

    if consumers.empty:
        result.error = "no consumers in service area"
        return result

    try:
        from pylovo import GridGenerator
        result = _run_pylovo_native(station_id, area_id, station_point, consumers, conn)
    except (ImportError, ValueError, Exception) as e:
        # pylovo v0.7+ requires its own DB + German PLZ data — use MST fallback for Italian grids
        result = _run_mst_fallback(station_id, area_id, station_point, consumers, conn)

    result.metadata["runtime_s"]   = round(time.time() - t0, 2)
    result.metadata["n_consumers"] = len(consumers)
    return result


def _run_pylovo_native(
    station_id, area_id, station_point, consumers, conn
) -> PyLovoResult:
    """Run using the actual PyLovo library."""
    from pylovo import GridGenerator
    result = PyLovoResult(area_id=area_id, station_id=station_id)
    try:
        consumers_proj = consumers.to_crs("EPSG:32632").copy()
        gen = LVGridGenerator(
            trafo_location=station_point,
            consumer_data=consumers_proj[["consumer_type", "annual_kwh", "geometry"]],
            max_line_length=LV_MAX_FEEDER_M,
        )
        grid = gen.generate()
        result.lv_lines_gdf = grid.lines.to_crs("EPSG:4326") if hasattr(grid, "lines") else None
        result.nodes_gdf    = grid.buses.to_crs("EPSG:4326") if hasattr(grid, "buses") else None
        result.success = True
    except Exception as e:
        result.error = str(e)
    return result


def _run_mst_fallback(
    station_id, area_id, station_point, consumers, conn
) -> PyLovoResult:
    """
    Minimum spanning tree fallback when PyLovo is not installed.
    Connects all consumers to the station using a greedy MST on distance.
    This is a structural approximation only — not electrically designed.
    Quality: SYNTHETIC, confidence 10%.
    """
    import networkx as nx
    from shapely.geometry import LineString

    result = PyLovoResult(area_id=area_id, station_id=station_id)
    try:
        consumers_proj = consumers.to_crs("EPSG:32632").copy()
        sta_proj = gpd.GeoDataFrame(
            [{"geometry": station_point}], crs="EPSG:4326"
        ).to_crs("EPSG:32632").geometry.iloc[0]

        # Build distance graph: station + all consumers
        nodes = [sta_proj] + list(consumers_proj.geometry)
        G = nx.Graph()
        for i, n in enumerate(nodes):
            G.add_node(i, pos=(n.x, n.y))
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                dist = nodes[i].distance(nodes[j])
                if dist < LV_MAX_FEEDER_M * 3:   # only connect nearby nodes
                    G.add_edge(i, j, weight=dist)

        mst = nx.minimum_spanning_tree(G)
        lines, node_rows = [], []
        for u, v in mst.edges():
            pu, pv = nodes[u], nodes[v]
            segment = LineString([(pu.x, pu.y), (pv.x, pv.y)])
            lines.append({
                "voltage_kv": LV_NOMINAL_KV,
                "length_m":   pu.distance(pv),
                "source":     "pylovo_mst_fallback",
                "geometry":   segment,
            })

        lv_gdf = gpd.GeoDataFrame(lines, crs="EPSG:32632").to_crs("EPSG:4326") if lines else None
        result.lv_lines_gdf = lv_gdf
        result.success = True
        result.metadata["method"] = "mst_fallback"

        if conn:
            log_quality_bulk(conn, [QualityRecord(
                field_name="lv_topology", entity_type="lv_line",
                entity_id=station_id, tag=QualityTag.SYNTHETIC, confidence_pct=10.0,
                source="MST fallback (PyLovo not installed) — install with: pip install pylovo",
                area_id=area_id,
            )])

    except Exception as e:
        result.error = str(e)
    return result


# ── DB export ─────────────────────────────────────────────────────────────────

def export_results_to_db(results: list[PyLovoResult], conn) -> None:
    """Write all PyLovo LV lines to synthetic_distribution_lines."""
    quality_records = []
    n_lines = 0
    for res in results:
        if not res.success or res.lv_lines_gdf is None or res.lv_lines_gdf.empty:
            continue
        for _, row in res.lv_lines_gdf.iterrows():
            if row.get("geometry") is None:
                continue
            run_query("""
                INSERT INTO synthetic_distribution_lines
                    (area_id, voltage_kv, length_m, source, wkb_geometry)
                VALUES
                    (%(area_id)s, %(voltage_kv)s, %(length_m)s, %(source)s,
                     ST_GeomFromText(%(geom_wkt)s, 4326))
            """, {
                "area_id":    res.area_id,
                "voltage_kv": row.get("voltage_kv", LV_NOMINAL_KV),
                "length_m":   row.get("length_m"),
                "source":     row.get("source", "pylovo"),
                "geom_wkt":   row["geometry"].wkt,
            }, fetch=False)
            n_lines += 1

        method = res.metadata.get("method", "pylovo")
        quality_records.append(QualityRecord(
            field_name="lv_topology", entity_type="lv_line",
            entity_id=res.station_id,
            tag=QualityTag.SYNTHETIC if "fallback" in method else QualityTag.ESTIMATED,
            confidence_pct=10.0 if "fallback" in method else 30.0,
            source=f"PyLovo LV generation ({method})",
            area_id=res.area_id,
        ))

    if quality_records:
        log_quality_bulk(conn, quality_records)
    print(f"  PyLovo exported {n_lines} LV line segments to DB")
