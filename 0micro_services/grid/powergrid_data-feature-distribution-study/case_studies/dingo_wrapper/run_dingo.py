"""
Entry point for running Dingo on a StudyArea with Italian configuration.

Usage:
  from case_studies.dingo_wrapper.run_dingo import run_dingo_for_area, export_to_db

Dingo generates MV (15 kV) + LV (0.4 kV) networks.
Results are exported to synthetic_distribution_lines/_nodes/_loads.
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
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from case_studies.common.area_selector import StudyArea
from case_studies.common.demand_estimator import build_load_areas_gdf
from case_studies.dingo_wrapper.italian_config import (
    MV_VOLTAGE_KV,
    apply_italian_config_to_grid,
    build_mv_cable_config,
    override_load_areas,
)
from powergrid.db import run_query
from powergrid.quality import QualityRecord, QualityTag, log_quality_bulk


@dataclass
class DingoResult:
    area_id: str
    mv_lines_gdf: Optional[gpd.GeoDataFrame] = None
    lv_lines_gdf: Optional[gpd.GeoDataFrame] = None
    nodes_gdf: Optional[gpd.GeoDataFrame] = None
    mv_stations_gdf: Optional[gpd.GeoDataFrame] = None
    metadata: dict = field(default_factory=dict)
    success: bool = False
    error: Optional[str] = None


def run_dingo_for_area(
    study_area: StudyArea,
    mv_voltage_kv: float = MV_VOLTAGE_KV,
    conn=None,
) -> DingoResult:
    """
    Run Dingo for a StudyArea with Italian parameters applied.

    Returns a DingoResult. On ImportError prints an install hint.
    On any runtime error sets result.error and returns partial results.
    """
    t0 = time.time()
    result = DingoResult(area_id=study_area.area_id)

    try:
        from ding0.core import NetworkDing0
    except (ImportError, Exception) as e:
        print(f"  INFO: ding0 unavailable ({type(e).__name__}) — using MV MST fallback generator")
        return _run_mv_mst_fallback(study_area, mv_voltage_kv, conn)

    if study_area.hv_substations is None or study_area.hv_substations.empty:
        result.error = "No HV substations available — cannot initialise Dingo MV grid."
        print(f"  ERROR: {result.error}")
        return result

    # Build load areas GDF from census sections
    if study_area.census_sections is not None and not study_area.census_sections.empty:
        load_areas = build_load_areas_gdf(
            study_area.census_sections, conn=conn, area_id=study_area.area_id
        )
    else:
        print("  WARN: No census sections — using zero demand placeholder")
        load_areas = gpd.GeoDataFrame(
            {"sezione_id": [], "peak_kw": [], "annual_kwh": [], "load_type": [], "geometry": []},
            crs="EPSG:4326",
        )

    try:
        # Initialise Dingo network
        nd = NetworkDing0(name=study_area.area_id)

        # Apply Italian config
        apply_italian_config_to_grid(nd)

        # Override load estimates with ISTAT data
        override_load_areas(nd, load_areas)

        # Replace cable type table
        cable_conf = build_mv_cable_config()
        # Dingo stores cable types in config dicts — patch if the interface exists
        if hasattr(nd, "config") and nd.config:
            for k, v in cable_conf.items():
                nd.config[k] = v

        # Run the generator
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nd.run_ding0(session=None)  # session=None uses in-memory mode

        # Extract results
        result.mv_lines_gdf  = _extract_lines(nd, voltage_level="mv")
        result.lv_lines_gdf  = _extract_lines(nd, voltage_level="lv")
        result.nodes_gdf     = _extract_nodes(nd)
        result.mv_stations_gdf = _extract_mv_stations(nd)
        result.success = True

    except Exception as e:
        result.error = str(e)
        print(f"  ERROR running Dingo: {e}")

    result.metadata["runtime_s"]    = round(time.time() - t0, 1)
    result.metadata["mv_voltage_kv"] = mv_voltage_kv
    result.metadata["n_substations"] = len(study_area.hv_substations)
    result.metadata["total_pop"]     = study_area.total_population

    return result


# ── MV MST fallback (used when ding0 is not installed) ───────────────────────

# AAAC 95mm² overhead conductor — e-distribuzione catalog
_MV_R_OHM_PER_KM = 0.306
_MV_X_OHM_PER_KM = 0.363
_MV_MAX_REACH_M   = 15_000   # Italian max MV feeder length


def _run_mv_mst_fallback(
    study_area: StudyArea,
    mv_voltage_kv: float,
    conn,
) -> DingoResult:
    """
    Synthetic MV feeder generator based on a minimum spanning tree.

    Algorithm
    ---------
    1. Use census section centroids as demand points.
    2. Assign demand points to HV substations via Voronoi tessellation.
    3. For each substation's service area, build an MST connecting the
       substation to all demand centroids within 15 km.
    4. Convert MST edges to EPSG:4326 LineString geometries.
    5. Create synthetic MV-station nodes at each substation location.
    6. Create synthetic MV/LV transformer nodes: one per 5 census sections
       (minimum 1) placed at section centroids.

    Quality tag: SYNTHETIC, confidence 12%.
    """
    import networkx as nx

    t0 = time.time()
    result = DingoResult(area_id=study_area.area_id)

    substations = study_area.hv_substations
    if substations is None or substations.empty:
        result.error = "No HV substations — cannot run MV MST fallback."
        print(f"  ERROR: {result.error}")
        return result

    census = study_area.census_sections
    if census is None or census.empty:
        result.error = "No census sections — cannot run MV MST fallback."
        print(f"  ERROR: {result.error}")
        return result

    # Project to UTM32N for metric distances
    subs_proj  = substations.to_crs("EPSG:32632").copy()
    # Normalize to Point — DB may return MultiPoint for some records
    subs_proj["geometry"] = subs_proj.geometry.representative_point()
    census_proj = census.copy().to_crs("EPSG:32632")
    census_proj["centroid_proj"] = census_proj.geometry.centroid

    # --- Voronoi assignment of census centroids to substations ----------------
    sub_coords = np.array([[r.geometry.x, r.geometry.y] for _, r in subs_proj.iterrows()])
    centroids  = np.array([[p.x, p.y] for p in census_proj["centroid_proj"]])

    if len(sub_coords) == 1:
        # Single substation — all centroids belong to it
        assignments = np.zeros(len(centroids), dtype=int)
    else:
        margin = 150_000
        x_min = sub_coords[:, 0].min() - margin
        y_min = sub_coords[:, 1].min() - margin
        x_max = sub_coords[:, 0].max() + margin
        y_max = sub_coords[:, 1].max() + margin
        mirror = np.array([
            [x_min, y_min], [x_max, y_min],
            [x_min, y_max], [x_max, y_max],
        ])
        all_pts = np.vstack([sub_coords, mirror])
        vor = Voronoi(all_pts)

        # Build Voronoi polygons
        regions_polys = []
        for si in range(len(sub_coords)):
            region_idx = vor.point_region[si]
            region = vor.regions[region_idx]
            if -1 in region or not region:
                poly = box(x_min, y_min, x_max, y_max)
            else:
                poly = Polygon([vor.vertices[v] for v in region])
            regions_polys.append(poly)

        # Assign each centroid to its Voronoi cell
        assignments = np.full(len(centroids), -1, dtype=int)
        for ci, (cx, cy) in enumerate(centroids):
            pt = Point(cx, cy)
            for si, poly in enumerate(regions_polys):
                if poly.contains(pt):
                    assignments[ci] = si
                    break
            if assignments[ci] == -1:
                # Nearest substation fallback
                dists = np.linalg.norm(sub_coords - np.array([cx, cy]), axis=1)
                assignments[ci] = int(np.argmin(dists))

    # --- Build MST per substation ──────────────────────────────────────────────
    mv_line_rows  = []
    mv_station_rows = []
    transformer_rows = []

    for si, (_, sub_row) in enumerate(subs_proj.iterrows()):
        mask = assignments == si
        if not mask.any():
            continue

        sub_pt_proj = sub_row.geometry

        # Filter demand points within 15 km reach
        pts_in_area = []
        for ci in np.where(mask)[0]:
            cx, cy = centroids[ci]
            if Point(cx, cy).distance(sub_pt_proj) <= _MV_MAX_REACH_M:
                pts_in_area.append((ci, cx, cy))

        if not pts_in_area:
            continue

        # Build graph: node 0 = substation, nodes 1..n = demand centroids
        G = nx.Graph()
        all_nodes = [(sub_pt_proj.x, sub_pt_proj.y)] + [(cx, cy) for _, cx, cy in pts_in_area]
        for ni, (nx_, ny_) in enumerate(all_nodes):
            G.add_node(ni, pos=(nx_, ny_))
        for i in range(len(all_nodes)):
            for j in range(i + 1, len(all_nodes)):
                xi, yi = all_nodes[i]
                xj, yj = all_nodes[j]
                dist = np.hypot(xi - xj, yi - yj)
                G.add_edge(i, j, weight=dist)

        mst = nx.minimum_spanning_tree(G)

        # Convert MST edges back to EPSG:4326
        inv_proj = gpd.GeoDataFrame(
            [{"geometry": Point(x, y)} for x, y in all_nodes],
            crs="EPSG:32632",
        ).to_crs("EPSG:4326")

        for u, v_node in mst.edges():
            pu_wgs = inv_proj.geometry.iloc[u]
            pv_wgs = inv_proj.geometry.iloc[v_node]
            seg_proj_len = np.hypot(
                all_nodes[u][0] - all_nodes[v_node][0],
                all_nodes[u][1] - all_nodes[v_node][1],
            )
            mv_line_rows.append({
                "voltage_kv":    mv_voltage_kv,
                "length_m":      round(seg_proj_len, 1),
                "r_ohm_per_km":  _MV_R_OHM_PER_KM,
                "x_ohm_per_km":  _MV_X_OHM_PER_KM,
                "source":        "dingo_mst_fallback",
                "geometry":      LineString([
                    (pu_wgs.x, pu_wgs.y),
                    (pv_wgs.x, pv_wgs.y),
                ]),
            })

        # MV station node at substation location
        sub_wgs = gpd.GeoDataFrame(
            [{"geometry": sub_pt_proj}], crs="EPSG:32632"
        ).to_crs("EPSG:4326").geometry.iloc[0]
        mv_station_rows.append({
            "node_type":  "mv_station",
            "voltage_kv": mv_voltage_kv,
            "source":     "dingo_mst_fallback",
            "geometry":   sub_wgs,
        })

        # MV/LV transformer nodes: one per 5 demand points (min 1)
        n_demand = len(pts_in_area)
        step = max(1, n_demand // max(1, n_demand // 5))
        for k in range(0, n_demand, step):
            ci_idx, cx, cy = pts_in_area[k]
            trafo_wgs = gpd.GeoDataFrame(
                [{"geometry": Point(cx, cy)}], crs="EPSG:32632"
            ).to_crs("EPSG:4326").geometry.iloc[0]
            transformer_rows.append({
                "node_type":  "mv_lv_trafo",
                "voltage_kv": mv_voltage_kv,
                "source":     "dingo_mst_fallback",
                "geometry":   trafo_wgs,
            })

    # --- Assemble GeoDataFrames ────────────────────────────────────────────────
    if mv_line_rows:
        mv_lines_gdf = gpd.GeoDataFrame(mv_line_rows, crs="EPSG:4326")
    else:
        mv_lines_gdf = gpd.GeoDataFrame(crs="EPSG:4326")

    all_node_rows = mv_station_rows + transformer_rows
    if all_node_rows:
        nodes_gdf = gpd.GeoDataFrame(all_node_rows, crs="EPSG:4326")
    else:
        nodes_gdf = gpd.GeoDataFrame(crs="EPSG:4326")

    if mv_station_rows:
        mv_stations_gdf = gpd.GeoDataFrame(mv_station_rows, crs="EPSG:4326")
    else:
        mv_stations_gdf = gpd.GeoDataFrame(crs="EPSG:4326")

    result.mv_lines_gdf   = mv_lines_gdf
    result.lv_lines_gdf   = None
    result.nodes_gdf      = nodes_gdf
    result.mv_stations_gdf = mv_stations_gdf
    result.success = True
    result.metadata["method"]        = "mst_fallback"
    result.metadata["runtime_s"]     = round(time.time() - t0, 1)
    result.metadata["mv_voltage_kv"] = mv_voltage_kv
    result.metadata["n_substations"] = len(subs_proj)
    result.metadata["total_pop"]     = study_area.total_population
    result.metadata["n_mv_lines"]    = len(mv_line_rows)
    result.metadata["n_nodes"]       = len(all_node_rows)

    print(
        f"  MV MST fallback: {len(mv_line_rows)} MV lines, "
        f"{len(mv_station_rows)} MV stations, {len(transformer_rows)} MV/LV trafos "
        f"({result.metadata['runtime_s']}s)"
    )

    if conn:
        log_quality_bulk(conn, [QualityRecord(
            field_name="mv_topology", entity_type="mv_line",
            entity_id=study_area.area_id,
            tag=QualityTag.SYNTHETIC, confidence_pct=12.0,
            source=(
                "MV MST fallback (ding0 not installed): Voronoi + minimum spanning tree "
                "on census centroids. AAAC 95mm² params (r=0.306, x=0.363 Ω/km)."
            ),
            area_id=study_area.area_id,
        )])

    return result


# ── Extraction helpers ────────────────────────────────────────────────────────

def _extract_lines(nd, voltage_level: str) -> gpd.GeoDataFrame:
    """Extract MV or LV lines from a Dingo NetworkDing0 as a GeoDataFrame."""
    from shapely.geometry import LineString
    rows = []
    try:
        for mv_grid in nd.mv_grids():
            for branch in mv_grid.graph_edges():
                geom = getattr(branch.get("branch"), "geometry", None)
                v    = getattr(branch.get("branch"), "v_level", None) or 0.0
                r    = getattr(branch.get("branch"), "type", {}).get("R", None)
                x    = getattr(branch.get("branch"), "type", {}).get("x", None)
                length = getattr(branch.get("branch"), "length", None)

                is_mv = (v >= 10.0)
                is_lv = (v > 0.0 and v < 10.0)
                if voltage_level == "mv" and not is_mv:
                    continue
                if voltage_level == "lv" and not is_lv:
                    continue

                rows.append({
                    "voltage_kv":    v,
                    "length_m":      (length or 0.0) * 1000,
                    "r_ohm_per_km":  r,
                    "x_ohm_per_km":  x,
                    "geometry":      geom,
                })
    except Exception:
        pass

    if not rows:
        return gpd.GeoDataFrame(crs="EPSG:4326")
    gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
    gdf["source"] = "dingo"
    return gdf


def _extract_nodes(nd) -> gpd.GeoDataFrame:
    from shapely.geometry import Point
    rows = []
    try:
        for mv_grid in nd.mv_grids():
            for node in mv_grid.graph_nodes_sorted():
                pt = getattr(node, "geo_data", None)
                v  = getattr(node, "v_level", None)
                nt = type(node).__name__
                if pt is None:
                    continue
                rows.append({
                    "node_type":  nt,
                    "voltage_kv": v,
                    "geometry":   pt,
                })
    except Exception:
        pass

    if not rows:
        return gpd.GeoDataFrame(crs="EPSG:4326")
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


def _extract_mv_stations(nd) -> gpd.GeoDataFrame:
    rows = []
    try:
        for mv_grid in nd.mv_grids():
            station = mv_grid.station()
            pt = getattr(station, "geo_data", None)
            if pt:
                rows.append({"geometry": pt, "voltage_kv": MV_VOLTAGE_KV, "node_type": "mv_station"})
    except Exception:
        pass
    if not rows:
        return gpd.GeoDataFrame(crs="EPSG:4326")
    return gpd.GeoDataFrame(rows, crs="EPSG:4326")


# ── DB export ──────────────────────────────────────────────────────────────────

def export_to_db(result: DingoResult, conn) -> None:
    """
    Write DingoResult lines and nodes to synthetic_distribution_* tables.
    Logs quality records: topology → SYNTHETIC, electrical params → ESTIMATED.
    """
    if not result.success:
        print(f"  SKIP export: Dingo did not complete successfully")
        return

    area_id = result.area_id
    quality_records: list[QualityRecord] = []

    # MV lines
    if result.mv_lines_gdf is not None and not result.mv_lines_gdf.empty:
        _insert_lines(result.mv_lines_gdf, area_id, conn, quality_records)

    # LV lines
    if result.lv_lines_gdf is not None and not result.lv_lines_gdf.empty:
        _insert_lines(result.lv_lines_gdf, area_id, conn, quality_records)

    # Nodes
    if result.nodes_gdf is not None and not result.nodes_gdf.empty:
        _insert_nodes(result.nodes_gdf, area_id, conn, quality_records)

    if quality_records:
        log_quality_bulk(conn, quality_records)
    print(
        f"  Exported Dingo results for {area_id}: "
        f"MV lines={len(result.mv_lines_gdf) if result.mv_lines_gdf is not None else 0}, "
        f"LV lines={len(result.lv_lines_gdf) if result.lv_lines_gdf is not None else 0}"
    )


def _insert_lines(gdf: gpd.GeoDataFrame, area_id: str, conn, quality_records: list) -> None:
    sql = """
        INSERT INTO synthetic_distribution_lines
            (area_id, voltage_kv, length_m, r_ohm_per_km, x_ohm_per_km, source, wkb_geometry)
        VALUES
            (%(area_id)s, %(voltage_kv)s, %(length_m)s, %(r_ohm_per_km)s,
             %(x_ohm_per_km)s, %(source)s,
             ST_GeomFromText(%(geom_wkt)s, 4326))
    """
    for _, row in gdf.iterrows():
        if row.get("geometry") is None:
            continue
        run_query(sql, {
            "area_id":       area_id,
            "voltage_kv":    row.get("voltage_kv"),
            "length_m":      row.get("length_m"),
            "r_ohm_per_km":  row.get("r_ohm_per_km"),
            "x_ohm_per_km":  row.get("x_ohm_per_km"),
            "source":        "dingo",
            "geom_wkt":      row["geometry"].wkt,
        }, fetch=False)

    quality_records.append(QualityRecord(
        field_name="line_geometry", entity_type="mv_line",
        entity_id=area_id, tag=QualityTag.SYNTHETIC, confidence_pct=15.0,
        source="Dingo generated topology — synthetic routing",
        area_id=area_id,
    ))
    quality_records.append(QualityRecord(
        field_name="r_ohm_per_km", entity_type="mv_line",
        entity_id=area_id, tag=QualityTag.ESTIMATED, confidence_pct=65.0,
        source="Italian cable catalog (CEI EN 60228/60502) via italian_config",
        area_id=area_id,
    ))


def _insert_nodes(gdf: gpd.GeoDataFrame, area_id: str, conn, quality_records: list) -> None:
    sql = """
        INSERT INTO synthetic_distribution_nodes
            (area_id, node_type, voltage_kv, source, wkb_geometry)
        VALUES
            (%(area_id)s, %(node_type)s, %(voltage_kv)s, %(source)s,
             ST_GeomFromText(%(geom_wkt)s, 4326))
    """
    for _, row in gdf.iterrows():
        if row.get("geometry") is None:
            continue
        run_query(sql, {
            "area_id":    area_id,
            "node_type":  str(row.get("node_type", "bus")),
            "voltage_kv": row.get("voltage_kv"),
            "source":     "dingo",
            "geom_wkt":   row["geometry"].wkt,
        }, fetch=False)

    quality_records.append(QualityRecord(
        field_name="node_location", entity_type="mv_node",
        entity_id=area_id, tag=QualityTag.SYNTHETIC, confidence_pct=15.0,
        source="Dingo generated node positions",
        area_id=area_id,
    ))
