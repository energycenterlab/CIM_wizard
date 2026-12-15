"""
Orchestrates the full comparison between Dingo and PyLovo outputs.

Produces:
  - reports/comparison_{area_id}.md — KPI table, graph metrics, plausibility verdict
  - reports/case_study_{area_id}_confidence.md — quality/confidence breakdown
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Optional

import geopandas as gpd
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from case_studies.comparison.graph_metrics import compute_graph_metrics, metrics_to_df
from case_studies.comparison.kpi_calculator import (
    ITALY_BENCHMARKS,
    compare_tools,
    compute_kpis,
)
from case_studies.common.area_selector import StudyArea
from case_studies.dingo_wrapper.run_dingo import DingoResult
from case_studies.pylovo_wrapper.run_pylovo import PyLovoResult
from powergrid.quality import generate_confidence_report

REPORTS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "reports"
)


def run_comparison(
    area_id: str,
    study_area: StudyArea,
    dingo_result: DingoResult,
    pylovo_results: list[PyLovoResult],
    conn=None,
) -> str:
    """
    Compute all KPIs and write the comparison + confidence reports.
    Returns the comparison report as a string.
    """
    os.makedirs(REPORTS_DIR, exist_ok=True)

    area_km2     = _estimate_area_km2(study_area.bbox)
    total_peak_kw = _estimate_total_peak_kw(study_area)

    # Aggregate PyLovo LV lines across all stations
    pylovo_lv = _aggregate_pylovo_lv(pylovo_results)

    # Compute KPIs
    dingo_kpis = compute_kpis(
        mv_lines     = dingo_result.mv_lines_gdf if dingo_result.success else None,
        lv_lines     = dingo_result.lv_lines_gdf if dingo_result.success else None,
        nodes        = dingo_result.nodes_gdf if dingo_result.success else None,
        area_km2     = area_km2,
        total_peak_kw= total_peak_kw,
        tool_name    = "dingo",
    )
    pylovo_kpis = compute_kpis(
        mv_lines     = None,   # PyLovo is LV-only
        lv_lines     = pylovo_lv,
        nodes        = None,
        area_km2     = area_km2,
        total_peak_kw= total_peak_kw,
        tool_name    = "pylovo",
    )

    # Graph metrics (LV networks for head-to-head comparison)
    dingo_graph  = compute_graph_metrics(dingo_result.lv_lines_gdf if dingo_result.success else None)
    pylovo_graph = compute_graph_metrics(pylovo_lv)

    # Comparison table
    comparison_df = compare_tools(dingo_kpis, pylovo_kpis)
    graph_df      = metrics_to_df(dingo_graph, pylovo_graph)

    # Verdict
    verdict = _determine_verdict(dingo_kpis, pylovo_kpis)

    # Write comparison report
    report = _build_comparison_report(
        area_id, study_area, dingo_kpis, pylovo_kpis,
        comparison_df, graph_df, dingo_graph, pylovo_graph, verdict
    )
    comp_path = os.path.join(REPORTS_DIR, f"comparison_{area_id}.md")
    with open(comp_path, "w") as f:
        f.write(report)
    print(f"  Comparison report: {comp_path}")

    # Write confidence report
    if conn:
        conf_path = os.path.join(REPORTS_DIR, f"case_study_{area_id}_confidence.md")
        generate_confidence_report(area_id, conn, output_path=conf_path)
        print(f"  Confidence report: {conf_path}")

    return report


# ── Report builder ─────────────────────────────────────────────────────────────

def _build_comparison_report(
    area_id, study_area, dingo_kpis, pylovo_kpis,
    comparison_df, graph_df, dingo_graph, pylovo_graph, verdict
) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Distribution Grid Comparison: {area_id}",
        "",
        f"Generated: {ts}",
        f"Comune: {study_area.comune_name}",
        f"Population: {study_area.total_population:,}",
        f"HV backbone source: {study_area.hv_backbone_source} "
        f"(tag: {study_area.hv_backbone_tag}, confidence: {study_area.hv_backbone_confidence:.0f}%)",
        "",
        "---",
        "",
        "## KPI Comparison",
        "",
        "MV KPIs are Dingo-only (PyLovo is LV-only). LV KPIs are head-to-head.",
        "",
        "| KPI | Dingo | PyLovo | Δ% | Italian benchmark | Dingo score | PyLovo score |",
        "|---|---|---|---|---|---|---|",
    ]
    for _, row in comparison_df.iterrows():
        def fmt(v):
            if v is None:
                return "—"
            if isinstance(v, float):
                return f"{v:.2f}"
            return str(v)

        bench = row["benchmark"]
        bench_str = f"{bench[0]}–{bench[1]}" if isinstance(bench, tuple) else fmt(bench)
        lines.append(
            f"| {row['kpi']} | {fmt(row['dingo'])} | {fmt(row['pylovo'])} "
            f"| {fmt(row['delta_pct'])} | {bench_str} "
            f"| {fmt(row['dingo_score'])} | {fmt(row['pylovo_score'])} |"
        )

    lines += [
        "",
        "## Graph Metrics (LV Network)",
        "",
        "| Metric | Dingo | PyLovo |",
        "|---|---|---|",
    ]
    for _, row in graph_df.iterrows():
        def fmt(v):
            return "—" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))
        lines.append(f"| {row['metric']} | {fmt(row['dingo'])} | {fmt(row['pylovo'])} |")

    lines += [
        "",
        "## Plausibility Scores",
        "",
        f"Dingo overall: **{_mean_score(dingo_kpis):.2f} / 1.00**",
        f"PyLovo overall (LV only): **{_mean_score(pylovo_kpis):.2f} / 1.00**",
        "",
        "## Verdict",
        "",
        verdict,
        "",
        "---",
        "",
        "## Benchmark Sources",
        "",
        "| KPI | Benchmark | Source | Tag | Confidence |",
        "|---|---|---|---|---|",
    ]
    for kpi_name, bench in ITALY_BENCHMARKS.items():
        val = bench["value"]
        val_str = f"{val[0]}–{val[1]}" if isinstance(val, tuple) else str(val)
        lines.append(
            f"| {kpi_name} | {val_str} | {bench['source']} "
            f"| MEASURED | {bench['confidence']:.0f}% |"
        )

    lines += ["", "---", "_Report generated by case_studies.comparison.compare_"]
    return "\n".join(lines) + "\n"


def _determine_verdict(dingo_kpis: dict, pylovo_kpis: dict) -> str:
    dingo_score  = _mean_score(dingo_kpis)
    pylovo_score = _mean_score(pylovo_kpis)

    if abs(dingo_score - pylovo_score) < 0.05:
        return (
            "Both tools produce results within 5% of each other's plausibility score. "
            "Neither is clearly superior — differences likely reflect different algorithmic "
            "assumptions rather than accuracy. Manual review of feeder lengths and trafo "
            "sizing against local DSO data recommended."
        )
    elif dingo_score > pylovo_score:
        return (
            f"**Dingo scores higher** ({dingo_score:.2f} vs {pylovo_score:.2f}). "
            "Its combined MV+LV generation aligns better with Italian benchmarks. "
            "PyLovo's LV topology may overextend feeders or undersize transformers "
            "without the MV context that Dingo provides natively."
        )
    else:
        return (
            f"**PyLovo scores higher** ({pylovo_score:.2f} vs {dingo_score:.2f}) on LV metrics. "
            "PyLovo's building-level input produces more realistic LV feeder patterns "
            "in dense urban areas. Consider using Dingo for MV and PyLovo for LV "
            "as a combined pipeline."
        )


def _mean_score(kpis: dict) -> float:
    plaus = kpis.get("plausibility", {})
    vals = [v for v in plaus.values() if v is not None]
    return float(sum(vals) / len(vals)) if vals else 0.0


def _estimate_area_km2(bbox: tuple) -> float:
    from shapely.geometry import box
    import geopandas as gpd
    bbox_gdf = gpd.GeoDataFrame(
        geometry=[box(*bbox)], crs="EPSG:4326"
    ).to_crs("EPSG:32632")
    return float(bbox_gdf.area.iloc[0]) / 1e6


def _estimate_total_peak_kw(study_area: StudyArea) -> float:
    from case_studies.common.demand_estimator import (
        RESIDENTIAL_PEAK_KW_PER_DWELLING,
        RESIDENTIAL_KWH_PER_DWELLING,
    )
    if study_area.total_dwellings > 0:
        return study_area.total_dwellings * RESIDENTIAL_PEAK_KW_PER_DWELLING
    if study_area.total_population > 0:
        return (study_area.total_population / 2.4) * RESIDENTIAL_PEAK_KW_PER_DWELLING
    return 1.0


def _aggregate_pylovo_lv(results: list[PyLovoResult]) -> Optional[gpd.GeoDataFrame]:
    parts = [
        r.lv_lines_gdf for r in results
        if r.success and r.lv_lines_gdf is not None and not r.lv_lines_gdf.empty
    ]
    if not parts:
        return None
    import pandas as pd
    combined = gpd.GeoDataFrame(
        pd.concat([p for p in parts], ignore_index=True),
        crs=parts[0].crs,
    )
    return combined
