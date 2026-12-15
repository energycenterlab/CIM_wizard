"""
Pipeline CLI: runs deduplication then rebuilds final.* tables.

Run this after one or more ingest steps to update the final dataset.

Usage
-----
    # Deduplicate only rows from a specific region, then rebuild finals:
    conda run -n powergrid python scripts/pipeline/run_pipeline.py \\
        --area "Piemonte, Italy"

    # Full rebuild (all raw data, all regions):
    conda run -n powergrid python scripts/pipeline/run_pipeline.py
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from powergrid.db import get_conn
from scripts.pipeline.deduplicator import run_deduplication
from scripts.pipeline.merger import run_merge


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deduplicate raw.* and rebuild final.* tables."
    )
    parser.add_argument(
        "--area",
        default=None,
        help=(
            'Limit deduplication to a specific area_fetched value, '
            'e.g. "Piemonte, Italy". Merge always uses all non-duplicate raw data.'
        ),
    )
    parser.add_argument(
        "--skip-dedup", action="store_true",
        help="Skip deduplication and go straight to merge (useful if dedup was already run).",
    )
    args = parser.parse_args()

    conn = get_conn()
    t0 = time.time()

    if not args.skip_dedup:
        print(f"\n[1/2] Deduplication{f' (area: {args.area})' if args.area else ''} …")
        counts = run_deduplication(conn, area_fetched=args.area)
        total_dups = sum(counts.values())
        print(f"  Total duplicates flagged: {total_dups:,}")
    else:
        print("\n[1/2] Deduplication — SKIPPED")

    print("\n[2/2] Building final.* tables …")
    stats = run_merge(conn)

    conn.close()
    elapsed = time.time() - t0

    print(f"\n{'─'*50}")
    print(f"Pipeline complete ({elapsed:.1f}s)")
    print(f"{'─'*50}")
    for table, s in stats.items():
        print(
            f"  final.{table:<25} {s['total']:>8,} rows  "
            f"({s['from_raw']:,} from raw sources)"
        )


if __name__ == "__main__":
    main()
