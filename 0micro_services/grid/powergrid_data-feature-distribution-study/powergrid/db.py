"""
Core database connection helpers.
All other modules import from here — change connection params in one place.
"""
import os
import psycopg2
import psycopg2.extras
from sqlalchemy import create_engine, text

DB_PARAMS = {
    "host": os.getenv("PGHOST", "localhost"),
    "port": int(os.getenv("PGPORT", 5432)),
    "dbname": os.getenv("PGDATABASE", "National_PowerGrid_ITA"),
    "user": os.getenv("PGUSER", "pietrorandomazzarino"),
    "password": os.getenv("PGPASSWORD", ""),
}


def get_conn():
    """Return a raw psycopg2 connection. Caller is responsible for closing."""
    params = {k: v for k, v in DB_PARAMS.items() if v != ""}
    return psycopg2.connect(**params)


def get_engine():
    """Return a SQLAlchemy engine (for pandas/geopandas read_postgis)."""
    p = DB_PARAMS
    pw = f":{p['password']}" if p.get("password") else ""
    url = f"postgresql+psycopg2://{p['user']}{pw}@{p['host']}:{p['port']}/{p['dbname']}"
    return create_engine(url)


def run_query(sql, params=None, fetch=True):
    """
    Execute a SQL query and return results as a list of dicts.
    For INSERT/UPDATE/DELETE set fetch=False.
    """
    with get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            if fetch:
                return [dict(r) for r in cur.fetchall()]
            conn.commit()
            return cur.rowcount


def run_df(sql, params=None):
    """Execute a query and return a pandas DataFrame."""
    import pandas as pd
    engine = get_engine()
    with engine.connect() as conn:
        from sqlalchemy import text
        result = conn.execute(text(sql), params or {})
        return pd.DataFrame(result.fetchall(), columns=result.keys())


def run_gdf(sql, geom_col="wkb_geometry", crs="EPSG:4326", params=None):
    """Execute a query and return a GeoDataFrame."""
    import geopandas as gpd
    engine = get_engine()
    return gpd.read_postgis(sql, engine, geom_col=geom_col, crs=crs, params=params)


def test_connection():
    """Quick connectivity check."""
    try:
        rows = run_query("SELECT version(), PostGIS_version() AS postgis")
        print("Connected.")
        print("  PG :", rows[0]["version"].split(",")[0])
        print("  PostGIS:", rows[0]["postgis"])
        return True
    except Exception as e:
        print(f"Connection failed: {e}")
        return False
