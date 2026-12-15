"""
CLI entry point for the ingestion pipeline.

Usage
-----
    conda run -n powergrid python scripts/ingest/run_ingest.py \\
        --source osm --region "Piemonte, Italy"

    # Re-run dedup+merge immediately after ingest:
    conda run -n powergrid python scripts/ingest/run_ingest.py \\
        --source osm --region "Piemonte, Italy" --run-pipeline

Adding a new source
-------------------
1. Implement BaseIngestor in scripts/ingest/<name>_ingestor.py
2. Add an entry to REGISTRY below.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from powergrid.db import get_conn, get_engine

# ── Source registry ────────────────────────────────────────────────────────────
# To add a new source: import its class and add it here.
from scripts.ingest.osm_ingestor import OsmIngestor  # noqa: E402

REGISTRY = {
    "osm": OsmIngestor,
    # "terna":  TernaIngestor,
    # "arera":  AreraIngestor,
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest power grid data from an external source.")
    parser.add_argument(
        "--source", required=True,
        choices=list(REGISTRY.keys()),
        help="Data source to ingest (e.g. osm).",
    )
    parser.add_argument(
        "--region", required=True,
        help='Region name for geocoding / filtering, e.g. "Piemonte, Italy".',
    )
    parser.add_argument(
        "--run-pipeline", action="store_true",
        help="Run deduplication + merge into final.* tables after ingest.",
    )
    args = parser.parse_args()

    conn   = get_conn()
    engine = get_engine()

    ingestor = REGISTRY[args.source]()
    counts   = ingestor.ingest(args.region, engine, conn)

    print(f"\nIngest summary ({args.source} / {args.region}):")
    for entity, n in counts.items():
        print(f"  {entity}: {n:,} rows")

    if args.run_pipeline:
        from scripts.pipeline.deduplicator import run_deduplication
        from scripts.pipeline.merger import run_merge

        print("\n[Pipeline] Running deduplication …")
        run_deduplication(conn, area_fetched=args.region)

        print("\n[Pipeline] Rebuilding final.* tables …")
        run_merge(conn)

    conn.close()
    print("\nDone.")


if __name__ == "__main__":
    main()
