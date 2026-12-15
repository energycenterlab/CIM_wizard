"""
Run voltage imputation passes on power_lines in priority order.

Usage:
  python scripts/impute_attributes.py --all
  python scripts/impute_attributes.py --strategy spatial_neighbor
  python scripts/impute_attributes.py --dry-run
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from powergrid.db import get_conn
from powergrid.imputation import (
    STRATEGY_FUNCS,
    STRATEGY_ORDER,
    print_imputation_summary,
    run_all_strategies,
)


def main():
    parser = argparse.ArgumentParser(description="Impute missing voltage values on power_lines")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="Run all strategies in priority order")
    group.add_argument(
        "--strategy",
        choices=list(STRATEGY_FUNCS.keys()),
        help="Run a single named strategy",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print what would run without executing")
    args = parser.parse_args()

    conn = get_conn()
    try:
        if args.all:
            print("Running all imputation strategies...")
            totals = run_all_strategies(conn, dry_run=args.dry_run)
            if not args.dry_run:
                print_imputation_summary(conn)
                total_updated = sum(totals.values())
                print(f"\nTotal rows updated: {total_updated:,}")
        else:
            print(f"Running strategy: {args.strategy}")
            if not args.dry_run:
                n = STRATEGY_FUNCS[args.strategy](conn)
                print(f"  {n:,} rows updated")
                print_imputation_summary(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
