"""
Reconstruct bus/node connectivity from power_lines geometry.

The DB stores lines as raw geometries with no explicit bus IDs or connectivity.
This module extracts endpoints, snaps near-duplicate points, classifies nodes,
builds an edge list, and validates the resulting graph topology.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Optional

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from shapely.geometry import MultiLineString, Point

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


@dataclass
class TopologyReport:
    n_nodes: int
    n_edges: int
    n_connected_components: int
    largest_component_fraction: float
    isolated_nodes: int
    floating_terminals: int     # degree-1 nodes far from any substation


def extract_endpoints(
    lines_gdf: gpd.GeoDataFrame,
    snap_m: float = 10.0,
) -> gpd.GeoDataFrame:
    """
    Extract unique endpoints from all line geometries.

    Endpoints are snapped to a snap_m-metre grid in EPSG:32632 (UTM32N)
    to merge near-duplicate digitisation noise.

    Returns GeoDataFrame with columns: endpoint_id, lon, lat, geometry
    """
    lines_proj = lines_gdf.to_crs("EPSG:32632")
    seen: dict[tuple, int] = {}
    rows = []

    def snap(x, y, grid=snap_m):
        return (round(x / grid) * grid, round(y / grid) * grid)

    for _, row in lines_proj.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if isinstance(geom, MultiLineString) else [geom]
        for part in parts:
            coords = list(part.coords)
            for c in [coords[0], coords[-1]]:
                key = snap(c[0], c[1])
                if key not in seen:
                    seen[key] = len(seen)
                    rows.append({
                        "endpoint_id": seen[key],
                        "x_utm": key[0],
                        "y_utm": key[1],
                        "geometry": Point(key[0], key[1]),
                    })

    if not rows:
        return gpd.GeoDataFrame(
            columns=["endpoint_id", "x_utm", "y_utm", "geometry"],
            crs="EPSG:32632",
        )

    gdf = gpd.GeoDataFrame(rows, crs="EPSG:32632").to_crs("EPSG:4326")
    return gdf


def classify_nodes(
    endpoints: gpd.GeoDataFrame,
    substations: Optional[gpd.GeoDataFrame] = None,
    generation: Optional[gpd.GeoDataFrame] = None,
    snap_radius_m: float = 30.0,
) -> gpd.GeoDataFrame:
    """
    Assign node_type to each endpoint:
      'substation'  — within snap_radius_m of power_substations
      'generator'   — within snap_radius_m of power_generation
      'intermediate'— default
    Degree classification (junction/terminal) requires the full edge list.
    """
    if endpoints is None or endpoints.empty:
        return endpoints

    eps_proj = endpoints.to_crs("EPSG:32632").copy()
    eps_proj["node_type"] = "intermediate"
    eps_proj["substation_id"] = None

    if substations is not None and not substations.empty:
        subs_proj = substations.to_crs("EPSG:32632")
        for idx, pt in eps_proj.iterrows():
            dists = subs_proj.geometry.distance(pt.geometry)
            if dists.min() <= snap_radius_m:
                nearest = dists.idxmin()
                eps_proj.at[idx, "node_type"] = "substation"
                eps_proj.at[idx, "substation_id"] = subs_proj.loc[nearest].get("id")

    if generation is not None and not generation.empty:
        gen_proj = generation.to_crs("EPSG:32632")
        for idx, pt in eps_proj[eps_proj["node_type"] == "intermediate"].iterrows():
            dists = gen_proj.geometry.distance(pt.geometry)
            if dists.min() <= snap_radius_m:
                eps_proj.at[idx, "node_type"] = "generator"

    return eps_proj.to_crs("EPSG:4326")


def build_edge_list(
    lines_gdf: gpd.GeoDataFrame,
    nodes: gpd.GeoDataFrame,
    snap_m: float = 10.0,
) -> pd.DataFrame:
    """
    Match each line's endpoints to the nearest node.

    Returns DataFrame with columns:
      from_node_id, to_node_id, line_id, length_m, voltage_kv, imputation_method
    """
    lines_proj = lines_gdf.to_crs("EPSG:32632")
    nodes_proj = nodes.to_crs("EPSG:32632") if nodes.crs.to_epsg() != 32632 else nodes

    node_points = np.array([[r.geometry.x, r.geometry.y] for _, r in nodes_proj.iterrows()])
    node_ids    = list(nodes_proj["endpoint_id"])

    rows = []
    for line_id, row in lines_proj.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        parts = list(geom.geoms) if isinstance(geom, MultiLineString) else [geom]
        for part in parts:
            coords = list(part.coords)
            from_pt = np.array(coords[0])
            to_pt   = np.array(coords[-1])

            from_idx = int(np.argmin(np.linalg.norm(node_points - from_pt, axis=1)))
            to_idx   = int(np.argmin(np.linalg.norm(node_points - to_pt, axis=1)))

            rows.append({
                "from_node_id":       node_ids[from_idx],
                "to_node_id":         node_ids[to_idx],
                "line_id":            line_id,
                "length_m":           part.length,
                "voltage_kv":         row.get("voltage"),
                "imputation_method":  row.get("imputation_method"),
            })

    return pd.DataFrame(rows)


def validate_topology(edge_list: pd.DataFrame, nodes: gpd.GeoDataFrame) -> TopologyReport:
    """Build a networkx Graph from the edge list and report structural metrics."""
    G = nx.Graph()
    for node_id in nodes["endpoint_id"]:
        G.add_node(node_id)
    for _, row in edge_list.iterrows():
        if row["from_node_id"] != row["to_node_id"]:
            G.add_edge(row["from_node_id"], row["to_node_id"], weight=row["length_m"])

    n_components   = nx.number_connected_components(G)
    largest_cc     = max(nx.connected_components(G), key=len) if G.nodes else set()
    isolated       = sum(1 for n in G.nodes if G.degree(n) == 0)

    # Floating terminals: degree-1 nodes whose node_type is not 'substation' or 'generator'
    node_types = dict(zip(nodes["endpoint_id"], nodes.get("node_type", ["intermediate"] * len(nodes))))
    floating = sum(
        1 for n in G.nodes
        if G.degree(n) == 1 and node_types.get(n, "intermediate") == "intermediate"
    )

    return TopologyReport(
        n_nodes                    = G.number_of_nodes(),
        n_edges                    = G.number_of_edges(),
        n_connected_components     = n_components,
        largest_component_fraction = len(largest_cc) / max(G.number_of_nodes(), 1),
        isolated_nodes             = isolated,
        floating_terminals         = floating,
    )
