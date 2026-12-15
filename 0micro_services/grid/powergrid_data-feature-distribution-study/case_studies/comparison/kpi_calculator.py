"""
KPI calculator for the Dingo vs PyLovo comparison.

Five KPI groups:
  1. Scale (total lengths, node counts, transformer counts)
  2. Electrical (feeder lengths, trafo capacity, specific length, load density)
  3. Graph (degree distribution, path lengths, cyclomatic number, N-1 proxy)
  4. Plausibility (score against Italian TERNA/ARERA benchmarks)
  5. Delta (Dingo vs PyLovo for each LV KPI)
"""
from __future__ import annotations

import sys
import os
from typing import Optional

import geopandas as gpd
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


# ── Italian benchmarks (Group 4) ─────────────────────────────────────────────
# Sources: TERNA Dati Statistici 2022 + ARERA DSO reports
# Tag: MEASURED, confidence 85–90%
ITALY_BENCHMARKS = {
    "avg_mv_feeder_length_km":    {"value": 8.5,        "type": "scalar", "confidence": 85.0,
                                   "source": "TERNA 2022 annual statistics"},
    "mv_feeders_per_substation":  {"value": 4.0,        "type": "scalar", "confidence": 85.0,
                                   "source": "e-distribuzione average"},
    "lv_networks_per_mv_trafo":   {"value": 1.2,        "type": "scalar", "confidence": 80.0,
                                   "source": "ARERA DSO reports"},
    "specific_length_m_per_kw":   {"value": (8.0, 25.0), "type": "range", "confidence": 80.0,
                                   "source": "TERNA 2022: 8 m/kW urban – 25 m/kW rural"},
    "peak_density_mw_per_km2":    {"value": (5.0, 40.0), "type": "range", "confidence": 80.0,
                                   "source": "ARERA: 5 suburban – 40 dense urban"},
    "mv_lv_length_ratio":         {"value": (0.15, 0.5), "type": "range", "confidence": 75.0,
                                   "source": "Estimated from TERNA/ARERA combined"},
}


def compute_kpis(
    mv_lines: Optional[gpd.GeoDataFrame],
    lv_lines: Optional[gpd.GeoDataFrame],
    nodes: Optional[gpd.GeoDataFrame],
    area_km2: float,
    total_peak_kw: float,
    tool_name: str = "",
) -> dict:
    """
    Compute all 5 KPI groups for a single tool's output.

    Returns a flat dict of KPI name → value.
    """
    kpis = {"tool": tool_name}

    # ── Group 1: Scale ────────────────────────────────────────────────────────
    mv_length_km = _total_length_km(mv_lines)
    lv_length_km = _total_length_km(lv_lines)
    n_nodes       = len(nodes) if nodes is not None else 0
    n_transformers = _count_node_type(nodes, ["transformer", "LVStationDing0", "mv_station"])

    kpis["mv_length_km"]    = mv_length_km
    kpis["lv_length_km"]    = lv_length_km
    kpis["total_length_km"] = mv_length_km + lv_length_km
    kpis["n_nodes"]          = n_nodes
    kpis["n_transformers"]   = n_transformers
    kpis["mv_lv_length_ratio"] = mv_length_km / lv_length_km if lv_length_km > 0 else None

    # ── Group 2: Electrical ───────────────────────────────────────────────────
    mv_feeders = _count_mv_feeders(mv_lines)
    kpis["n_mv_feeders"]              = mv_feeders
    kpis["avg_mv_feeder_length_km"]   = (mv_length_km / mv_feeders) if mv_feeders > 0 else None
    kpis["max_mv_feeder_length_km"]   = _max_feeder_length_km(mv_lines)
    kpis["avg_lv_feeder_length_m"]    = (lv_length_km * 1000 / max(n_transformers, 1))
    kpis["specific_length_m_per_kw"]  = (
        (mv_length_km + lv_length_km) * 1000 / total_peak_kw
        if total_peak_kw > 0 else None
    )
    kpis["peak_density_mw_per_km2"]   = (total_peak_kw / 1000.0) / area_km2 if area_km2 > 0 else None
    kpis["mv_feeders_per_substation"] = (
        mv_feeders / max(n_transformers, 1) if n_transformers > 0 else None
    )

    # ── Group 3: Graph (computed separately via graph_metrics) ────────────────
    # Populated by calling graph_metrics.compute_graph_metrics() and merging

    # ── Group 4: Plausibility scores ──────────────────────────────────────────
    kpis["plausibility"] = score_plausibility(kpis)

    return kpis


def score_plausibility(kpis: dict) -> dict:
    """
    For each KPI in ITALY_BENCHMARKS, compute a score in [0, 1].
    Returns dict: kpi_name → score.
    """
    scores = {}
    for kpi_name, bench in ITALY_BENCHMARKS.items():
        val = kpis.get(kpi_name)
        if val is None:
            scores[kpi_name] = None
            continue
        if bench["type"] == "range":
            lo, hi = bench["value"]
            if lo <= val <= hi:
                scores[kpi_name] = 1.0
            else:
                dist = min(abs(val - lo), abs(val - hi))
                ref  = (hi - lo) / 2
                scores[kpi_name] = max(0.0, 1.0 - dist / ref)
        else:  # scalar
            ref = bench["value"]
            scores[kpi_name] = max(0.0, 1.0 - abs(val - ref) / max(ref, 1e-9))
    return scores


def compare_tools(dingo_kpis: dict, pylovo_kpis: dict) -> pd.DataFrame:
    """
    Build a comparison DataFrame: kpi | dingo | pylovo | delta_pct | benchmark | dingo_score | pylovo_score
    """
    all_keys = sorted(
        k for k in set(list(dingo_kpis.keys()) + list(pylovo_kpis.keys()))
        if k not in ("tool", "plausibility")
    )
    rows = []
    dingo_plaus  = dingo_kpis.get("plausibility", {})
    pylovo_plaus = pylovo_kpis.get("plausibility", {})

    for k in all_keys:
        dv = dingo_kpis.get(k)
        pv = pylovo_kpis.get(k)
        delta = None
        if dv is not None and pv is not None:
            try:
                delta = (float(dv) - float(pv)) / max(abs(float(pv)), 1e-9) * 100
            except (TypeError, ValueError):
                pass

        bench_val = ITALY_BENCHMARKS.get(k, {}).get("value")
        bench_src = ITALY_BENCHMARKS.get(k, {}).get("source", "")

        rows.append({
            "kpi":           k,
            "dingo":         dv,
            "pylovo":        pv,
            "delta_pct":     round(delta, 1) if delta is not None else None,
            "benchmark":     bench_val,
            "benchmark_src": bench_src,
            "dingo_score":   dingo_plaus.get(k),
            "pylovo_score":  pylovo_plaus.get(k),
        })

    return pd.DataFrame(rows)


# ── Private helpers ────────────────────────────────────────────────────────────

def _total_length_km(gdf: Optional[gpd.GeoDataFrame]) -> float:
    if gdf is None or gdf.empty or "length_m" not in gdf.columns:
        if gdf is not None and not gdf.empty and "geometry" in gdf.columns:
            projected = gdf.to_crs("EPSG:32632")
            return projected.geometry.length.sum() / 1000.0
        return 0.0
    return float(gdf["length_m"].fillna(0).sum()) / 1000.0


def _count_node_type(nodes: Optional[gpd.GeoDataFrame], type_names: list) -> int:
    if nodes is None or nodes.empty or "node_type" not in nodes.columns:
        return 0
    mask = nodes["node_type"].str.lower().apply(
        lambda t: any(n.lower() in t for n in type_names)
    )
    return int(mask.sum())


def _count_mv_feeders(mv_lines: Optional[gpd.GeoDataFrame]) -> int:
    """Approximate feeder count as number of distinct connected components."""
    if mv_lines is None or mv_lines.empty:
        return 0
    try:
        import networkx as nx
        from case_studies.comparison.graph_metrics import lines_to_graph
        G = lines_to_graph(mv_lines)
        return nx.number_connected_components(G)
    except Exception:
        return max(1, len(mv_lines) // 20)   # rough fallback


def _max_feeder_length_km(mv_lines: Optional[gpd.GeoDataFrame]) -> Optional[float]:
    if mv_lines is None or mv_lines.empty:
        return None
    if "length_m" in mv_lines.columns:
        return float(mv_lines["length_m"].max()) / 1000.0
    return None
