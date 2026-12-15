"""
Graph-theoretic metrics for synthetic distribution networks.

Converts line GeoDataFrames to networkx Graphs and computes:
  - Degree distribution
  - Mean/max path length to substation
  - Cyclomatic number (0 = purely radial)
  - Edge betweenness centrality
  - Simplified N-1 vulnerability (load disconnected per edge removal)
"""
from __future__ import annotations

import sys
import os
from typing import Optional

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


def lines_to_graph(lines_gdf: gpd.GeoDataFrame, snap_m: float = 5.0):
    """
    Build a networkx Graph from a line GeoDataFrame.

    Each LineString's start and end points become nodes (coordinates snapped
    to snap_m grid to merge near-duplicate endpoints from digitisation noise).
    Edge weight = line length in metres.
    """
    import networkx as nx
    from shapely.geometry import Point

    G = nx.Graph()

    def snap(coord, grid=snap_m):
        return (round(coord[0] / grid) * grid, round(coord[1] / grid) * grid)

    if lines_gdf is None or lines_gdf.empty:
        return G

    lines_proj = lines_gdf.to_crs("EPSG:32632")

    for idx, row in lines_proj.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue

        # Handle MultiLineString
        parts = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
        for part in parts:
            coords = list(part.coords)
            if len(coords) < 2:
                continue
            u = snap(coords[0])
            v = snap(coords[-1])
            length = part.length
            voltage = row.get("voltage_kv") if "voltage_kv" in row.index else None

            if not G.has_node(u):
                G.add_node(u, pos=u)
            if not G.has_node(v):
                G.add_node(v, pos=v)
            if u != v:
                G.add_edge(u, v, weight=length, voltage_kv=voltage, line_idx=idx)

    return G


def compute_graph_metrics(
    lines_gdf: gpd.GeoDataFrame,
    nodes_gdf: Optional[gpd.GeoDataFrame] = None,
    root_nodes: Optional[list] = None,   # substation node positions (snapped)
) -> dict:
    """
    Compute all graph metrics. Returns a dict of metric name → value.
    """
    import networkx as nx

    G = lines_to_graph(lines_gdf)

    if G.number_of_nodes() == 0:
        return {"error": "empty graph"}

    n_nodes     = G.number_of_nodes()
    n_edges     = G.number_of_edges()
    n_components = nx.number_connected_components(G)

    # Cyclomatic number: edges - nodes + connected_components
    # = 0 for a forest (purely radial), > 0 for meshed sections
    cyclomatic = n_edges - n_nodes + n_components

    # Degree distribution
    degrees = [d for _, d in G.degree()]
    avg_degree     = float(np.mean(degrees)) if degrees else 0.0
    max_degree     = int(max(degrees)) if degrees else 0
    terminal_nodes = sum(1 for d in degrees if d == 1)
    junction_nodes = sum(1 for d in degrees if d >= 3)

    metrics = {
        "n_nodes":          n_nodes,
        "n_edges":          n_edges,
        "n_components":     n_components,
        "cyclomatic_number": cyclomatic,
        "avg_degree":       round(avg_degree, 2),
        "max_degree":       max_degree,
        "terminal_nodes":   terminal_nodes,
        "junction_nodes":   junction_nodes,
    }

    # Path lengths (only for the largest component, to avoid disconnected issues)
    largest_cc = max(nx.connected_components(G), key=len)
    H = G.subgraph(largest_cc).copy()

    try:
        all_lengths = dict(nx.shortest_path_length(H, weight="weight"))
        flat = [v for d in all_lengths.values() for v in d.values() if v > 0]
        metrics["mean_path_length_m"]   = round(float(np.mean(flat)), 1) if flat else None
        metrics["max_path_length_m"]    = round(float(np.max(flat)), 1) if flat else None
        metrics["largest_cc_fraction"]  = round(len(largest_cc) / n_nodes, 3)
    except Exception:
        metrics["mean_path_length_m"]   = None
        metrics["max_path_length_m"]    = None
        metrics["largest_cc_fraction"]  = None

    # Edge betweenness centrality (expensive on large graphs — sample)
    try:
        if n_edges <= 5000:
            betweenness = nx.edge_betweenness_centrality(H, weight="weight", normalized=True)
            values = list(betweenness.values())
            metrics["max_betweenness"]  = round(float(max(values)), 4) if values else None
            metrics["mean_betweenness"] = round(float(np.mean(values)), 4) if values else None
        else:
            # Sample 1000 edges
            import random
            sample_nodes = random.sample(list(H.nodes()), min(200, len(H.nodes())))
            betweenness = nx.edge_betweenness_centrality_subset(
                H, sources=sample_nodes, targets=sample_nodes, weight="weight"
            )
            values = list(betweenness.values())
            metrics["max_betweenness"]  = round(float(max(values)), 4) if values else None
            metrics["mean_betweenness"] = round(float(np.mean(values)), 4) if values else None
    except Exception:
        metrics["max_betweenness"]  = None
        metrics["mean_betweenness"] = None

    # N-1 vulnerability: fraction of nodes disconnected when the highest-betweenness edge is removed
    try:
        if metrics.get("max_betweenness") is not None:
            top_edge = max(betweenness, key=betweenness.get)
            H_minus = H.copy()
            H_minus.remove_edge(*top_edge)
            n_after = max(len(c) for c in nx.connected_components(H_minus))
            metrics["n1_disconnected_fraction"] = round(1.0 - n_after / len(H), 3)
        else:
            metrics["n1_disconnected_fraction"] = None
    except Exception:
        metrics["n1_disconnected_fraction"] = None

    return metrics


def metrics_to_df(dingo_metrics: dict, pylovo_metrics: dict) -> pd.DataFrame:
    """Combine Dingo and PyLovo graph metrics into a comparison DataFrame."""
    keys = sorted(set(list(dingo_metrics.keys()) + list(pylovo_metrics.keys())))
    rows = []
    for k in keys:
        rows.append({
            "metric": k,
            "dingo":  dingo_metrics.get(k),
            "pylovo": pylovo_metrics.get(k),
        })
    return pd.DataFrame(rows)
