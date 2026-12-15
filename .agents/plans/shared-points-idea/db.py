"""Connect to the Torino 3DCityDB with the gateway's .env (credentials are never printed)."""
from pathlib import Path
import psycopg2

ENV = Path(__file__).resolve().parents[3] / "citydb_gateway" / ".env"


def connect(timeout_ms=600_000):
    env = dict(l.split("=", 1) for l in ENV.read_text().splitlines() if "=" in l and not l.startswith("#"))
    conn = psycopg2.connect(host=env["CITYDB_HOST"], port=env["CITYDB_PORT"], dbname=env["CITYDB_NAME"],
                            user=env["CITYDB_USERNAME"], password=env["CITYDB_PASSWORD"],
                            options=f"-c search_path={env['CITYDB_SCHEMA']},public -c statement_timeout={timeout_ms}")
    conn.autocommit = True
    return conn
