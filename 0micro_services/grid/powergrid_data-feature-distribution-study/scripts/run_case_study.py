"""
Case study pipeline runner.

Orchestrates the full distribution grid generation + comparison workflow for
one or both of the pre-defined Italian case studies (Torino, Bergamo).

Usage
-----
    conda run -n powergrid python scripts/run_case_study.py --area torino
    conda run -n powergrid python scripts/run_case_study.py --area bergamo
    conda run -n powergrid python scripts/run_case_study.py --all
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from case_studies.common.area_selector import CASE_STUDIES, get_study_area
from case_studies.comparison.compare import run_comparison
from case_studies.dingo_wrapper.run_dingo import DingoResult, export_to_db, run_dingo_for_area
from case_studies.pylovo_wrapper.run_pylovo import export_results_to_db, run_pylovo_for_area


def _get_conn_or_none():
    """Attempt DB connection; return None if unavailable (pipeline continues offline)."""
    try:
        from powergrid.db import get_conn, test_connection
        conn = get_conn()
        # Lightweight smoke-test
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        print("  DB connection: OK")
        return conn
    except Exception as e:
        print(f"  DB connection: UNAVAILABLE ({e})")
        print("  Generation will proceed in offline mode (no DB export/quality logging).")
        return None


def _fmt_result(dingo_result: DingoResult, pylovo_results: list) -> str:
    mv = len(dingo_result.mv_lines_gdf) if dingo_result.mv_lines_gdf is not None else 0
    lv_d = len(dingo_result.lv_lines_gdf) if dingo_result.lv_lines_gdf is not None else 0
    nodes = len(dingo_result.nodes_gdf) if dingo_result.nodes_gdf is not None else 0
    pylovo_ok = sum(1 for r in pylovo_results if r.success)
    lv_p = sum(
        len(r.lv_lines_gdf) for r in pylovo_results
        if r.success and r.lv_lines_gdf is not None
    )
    method = dingo_result.metadata.get("method", "dingo")
    return (
        f"    Dingo ({method}):  {mv} MV lines, {lv_d} LV lines, {nodes} nodes\n"
        f"    PyLovo:           {pylovo_ok}/{len(pylovo_results)} stations, {lv_p} LV lines"
    )


def run_case_study(case_key: str) -> None:
    """Run the full pipeline for a single case study."""
    print(f"\n{'='*60}")
    print(f"CASE STUDY: {case_key.upper()}")
    print(f"{'='*60}")
    t_total = time.time()

    # 1. DB connection (gracefully optional)
    print("\n[1/6] Database connection")
    conn = _get_conn_or_none()

    # 2. Assemble study area
    print(f"\n[2/6] Assembling study area: {case_key}")
    t1 = time.time()
    try:
        study_area = get_study_area(case_key, conn=conn)
    except Exception as e:
        print(f"  ERROR assembling study area: {e}")
        traceback.print_exc()
        if conn:
            conn.close()
        return
    print(f"  Done ({time.time()-t1:.1f}s)")

    # 3. Run Dingo / MV MST fallback
    print(f"\n[3/6] Running Dingo (MV generation)")
    t2 = time.time()
    dingo_result = run_dingo_for_area(study_area, conn=conn)
    status = "OK" if dingo_result.success else f"FAILED: {dingo_result.error}"
    print(f"  Status: {status} ({time.time()-t2:.1f}s)")

    # 4. Run PyLovo / LV MST fallback
    print(f"\n[4/6] Running PyLovo (LV generation)")
    t3 = time.time()
    pylovo_results = run_pylovo_for_area(study_area, dingo_mv_result=dingo_result, conn=conn)
    n_ok = sum(1 for r in pylovo_results if r.success)
    print(f"  Done: {n_ok}/{len(pylovo_results)} stations ({time.time()-t3:.1f}s)")

    # 5. DB export
    print(f"\n[5/6] Exporting to database")
    if conn:
        try:
            export_to_db(dingo_result, conn)
            export_results_to_db(pylovo_results, conn)
        except Exception as e:
            print(f"  WARN: DB export failed: {e}")
    else:
        print("  SKIP: no DB connection — skipping export")

    # 6. Comparison report
    print(f"\n[6/6] Running comparison and writing reports")
    t5 = time.time()
    try:
        run_comparison(
            area_id=study_area.area_id,
            study_area=study_area,
            dingo_result=dingo_result,
            pylovo_results=pylovo_results,
            conn=conn,
        )
        print(f"  Done ({time.time()-t5:.1f}s)")
    except Exception as e:
        print(f"  WARN: comparison failed: {e}")
        traceback.print_exc()

    # Summary
    elapsed = time.time() - t_total
    print(f"\n{'─'*60}")
    print(f"SUMMARY: {study_area.comune_name} ({study_area.area_id})")
    print(f"  Population:  {study_area.total_population:,}")
    print(f"  Dwellings:   {study_area.total_dwellings:,}")
    print(_fmt_result(dingo_result, pylovo_results))
    print(f"  Total time:  {elapsed:.1f}s")
    print(f"{'─'*60}")

    if conn:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run case study distribution grid generation pipeline."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--area",
        choices=list(CASE_STUDIES.keys()),
        help="Run a single case study by key (e.g. torino, bergamo).",
    )
    group.add_argument(
        "--all",
        action="store_true",
        help="Run all pre-defined case studies sequentially.",
    )
    args = parser.parse_args()

    if args.all:
        for key in CASE_STUDIES:
            run_case_study(key)
    else:
        run_case_study(args.area)

    print("\nDone.")


if __name__ == "__main__":
    main()
