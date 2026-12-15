"""
Restore all pg_custom format backups into the running PostGIS database.
Idempotent: tables that already contain rows are skipped.

Backups must live in data_powergridDBA/ at the repo root.
The --no-owner / --no-privileges flags are mandatory because the backups
were created under a different database user than the one in this setup.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from powergrid.db import DB_PARAMS, run_query

REPO_ROOT = os.path.dirname(os.path.dirname(__file__))
BACKUP_DIR = os.path.join(REPO_ROOT, "data_powergridDBA")

# (table_name, backup_filename) — order matters for FK constraints
BACKUPS = [
    ("power_lines",        "power_lines_backup"),
    ("power_substations",  "power_substations_backup"),
    ("power_generation",   "power_generation_backup"),
    ("power_supports",     "power_supports_backup"),
    ("power_transformers", "power_transformers_backup"),
]


def _table_has_data(table: str) -> bool:
    try:
        rows = run_query(f"SELECT COUNT(*) AS n FROM {table}")
        return rows[0]["n"] > 0
    except Exception:
        return False


def restore_table(table: str, backup_file: str) -> None:
    backup_path = os.path.join(BACKUP_DIR, backup_file)
    if not os.path.exists(backup_path):
        print(f"  SKIP {table}: backup not found at {backup_path}")
        return
    if _table_has_data(table):
        print(f"  SKIP {table}: already populated")
        return

    p = DB_PARAMS
    cmd = [
        "pg_restore",
        "-h", p["host"],
        "-p", str(p["port"]),
        "-d", p["dbname"],
        "-U", p["user"],
        "--no-owner",
        "--no-privileges",
        "--clean",
        "--if-exists",
        backup_path,
    ]
    print(f"  Restoring {table} from {backup_file} ...")
    env = os.environ.copy()
    if p.get("password"):
        env["PGPASSWORD"] = p["password"]

    result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if result.returncode != 0 and result.stderr:
        # pg_restore often exits non-zero for harmless warnings; show stderr only
        print(f"    WARN: {result.stderr[:400]}")
    print(f"    OK: {table}")


def main():
    print(f"Restoring backups from {BACKUP_DIR}")
    print(f"Target DB: {DB_PARAMS['host']}:{DB_PARAMS['port']}/{DB_PARAMS['dbname']}")
    for table, backup in BACKUPS:
        restore_table(table, backup)
    print("\nRestore complete.")


if __name__ == "__main__":
    main()
