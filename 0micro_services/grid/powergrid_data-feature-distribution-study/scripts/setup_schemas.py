"""
One-time DB setup for the multi-source ingestion pipeline.
Creates raw, final, and reference schemas plus all raw staging tables.
Also loads the Italian comuni boundary into reference.admin_comuni.

Safe to re-run (IF NOT EXISTS / existence checks throughout).

Usage
-----
    conda run -n powergrid python scripts/setup_schemas.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from powergrid.db import get_conn, get_engine

SHAPEFILE_PATH = (
    Path(__file__).parent.parent
    / "data/external/Limiti01012026/Com01012026/Com01012026_WGS84.shp"
)

_SCHEMAS_AND_RAW_DDL = """
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS final;
CREATE SCHEMA IF NOT EXISTS reference;

-- ── reference.admin_comuni ─────────────────────────────────────────────────
-- Loaded from shapefile by this script; used for spatial admin code enrichment.
CREATE TABLE IF NOT EXISTS reference.admin_comuni (
    id          serial PRIMARY KEY,
    cod_rip     integer,
    cod_reg     integer,
    cod_prov    integer,
    cod_cm      integer,
    cod_uts     integer,
    comune      varchar,
    wkb_geometry geometry(MultiPolygon, 4326)
);
CREATE INDEX IF NOT EXISTS idx_ref_comuni_geom   ON reference.admin_comuni USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_ref_comuni_codreg ON reference.admin_comuni(cod_reg);

-- ── raw.power_lines ────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw.power_lines (
    id               serial PRIMARY KEY,
    source           varchar NOT NULL,
    source_id        varchar,
    area_fetched     varchar,
    fetched_at       timestamp DEFAULT now(),
    name             varchar,
    operator         varchar,
    voltage          double precision,
    line_type        integer,
    power_line_type  integer,
    circuits         integer,
    cables           integer,
    cod_rip          integer,
    cod_reg          integer,
    cod_prov         integer,
    cod_cm           integer,
    cod_uts          integer,
    comune           varchar,
    is_duplicate     boolean DEFAULT false,
    match_id         integer,
    match_confidence double precision,
    wkb_geometry     geometry(MultiLineString, 4326)
);
CREATE INDEX IF NOT EXISTS idx_raw_pl_geom   ON raw.power_lines USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_raw_pl_src    ON raw.power_lines(source);
CREATE INDEX IF NOT EXISTS idx_raw_pl_codreg ON raw.power_lines(cod_reg);
CREATE INDEX IF NOT EXISTS idx_raw_pl_dup    ON raw.power_lines(is_duplicate);

-- ── raw.power_substations ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw.power_substations (
    id               serial PRIMARY KEY,
    source           varchar NOT NULL,
    source_id        varchar,
    area_fetched     varchar,
    fetched_at       timestamp DEFAULT now(),
    name             varchar,
    operator         varchar,
    voltage          double precision,
    substation_type  integer,
    node_type        varchar,
    cod_rip          integer,
    cod_reg          integer,
    cod_prov         integer,
    cod_cm           integer,
    cod_uts          integer,
    comune           varchar,
    is_duplicate     boolean DEFAULT false,
    match_id         integer,
    match_confidence double precision,
    wkb_geometry     geometry(Geometry, 4326)
);
CREATE INDEX IF NOT EXISTS idx_raw_ps_geom   ON raw.power_substations USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_raw_ps_src    ON raw.power_substations(source);
CREATE INDEX IF NOT EXISTS idx_raw_ps_codreg ON raw.power_substations(cod_reg);
CREATE INDEX IF NOT EXISTS idx_raw_ps_dup    ON raw.power_substations(is_duplicate);

-- ── raw.power_generation ───────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw.power_generation (
    id               serial PRIMARY KEY,
    source           varchar NOT NULL,
    source_id        varchar,
    area_fetched     varchar,
    fetched_at       timestamp DEFAULT now(),
    name             varchar,
    operator         varchar,
    power_plant_type integer,
    power_kw         double precision,
    cod_rip          integer,
    cod_reg          integer,
    cod_prov         integer,
    cod_cm           integer,
    cod_uts          integer,
    comune           varchar,
    is_duplicate     boolean DEFAULT false,
    match_id         integer,
    match_confidence double precision,
    wkb_geometry     geometry(Geometry, 4326)
);
CREATE INDEX IF NOT EXISTS idx_raw_pg_geom   ON raw.power_generation USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_raw_pg_src    ON raw.power_generation(source);
CREATE INDEX IF NOT EXISTS idx_raw_pg_codreg ON raw.power_generation(cod_reg);
CREATE INDEX IF NOT EXISTS idx_raw_pg_dup    ON raw.power_generation(is_duplicate);

-- ── raw.power_supports ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw.power_supports (
    id               serial PRIMARY KEY,
    source           varchar NOT NULL,
    source_id        varchar,
    area_fetched     varchar,
    fetched_at       timestamp DEFAULT now(),
    support_type     integer,
    material         varchar,
    height           double precision,
    cod_rip          integer,
    cod_reg          integer,
    cod_prov         integer,
    cod_cm           integer,
    cod_uts          integer,
    comune           varchar,
    is_duplicate     boolean DEFAULT false,
    match_id         integer,
    match_confidence double precision,
    wkb_geometry     geometry(Point, 4326)
);
CREATE INDEX IF NOT EXISTS idx_raw_psu_geom   ON raw.power_supports USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_raw_psu_src    ON raw.power_supports(source);
CREATE INDEX IF NOT EXISTS idx_raw_psu_codreg ON raw.power_supports(cod_reg);
CREATE INDEX IF NOT EXISTS idx_raw_psu_dup    ON raw.power_supports(is_duplicate);

-- ── raw.power_transformers ─────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS raw.power_transformers (
    id                serial PRIMARY KEY,
    source            varchar NOT NULL,
    source_id         varchar,
    area_fetched      varchar,
    fetched_at        timestamp DEFAULT now(),
    operator          varchar,
    primary_voltage   double precision,
    secondary_voltage double precision,
    cod_rip           integer,
    cod_reg           integer,
    cod_prov          integer,
    cod_cm            integer,
    cod_uts           integer,
    comune            varchar,
    is_duplicate      boolean DEFAULT false,
    match_id          integer,
    match_confidence  double precision,
    wkb_geometry      geometry(Geometry, 4326)
);
CREATE INDEX IF NOT EXISTS idx_raw_pt_geom   ON raw.power_transformers USING GIST(wkb_geometry);
CREATE INDEX IF NOT EXISTS idx_raw_pt_src    ON raw.power_transformers(source);
CREATE INDEX IF NOT EXISTS idx_raw_pt_codreg ON raw.power_transformers(cod_reg);
CREATE INDEX IF NOT EXISTS idx_raw_pt_dup    ON raw.power_transformers(is_duplicate);
"""


def _load_admin_comuni(conn, engine) -> None:
    """Load shapefile into reference.admin_comuni (skips if already populated)."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM reference.admin_comuni")
        if cur.fetchone()[0] > 0:
            print("  reference.admin_comuni already populated — skipping shapefile load")
            return

    if not SHAPEFILE_PATH.exists():
        print(f"  WARN: shapefile not found at {SHAPEFILE_PATH} — skipping comuni load")
        return

    import geopandas as gpd
    print(f"  Loading comuni shapefile …")
    gdf = gpd.read_file(SHAPEFILE_PATH).to_crs("EPSG:4326")
    gdf = gdf[["COD_RIP", "COD_REG", "COD_PROV", "COD_CM", "COD_UTS", "COMUNE", "geometry"]].copy()
    gdf.columns = ["cod_rip", "cod_reg", "cod_prov", "cod_cm", "cod_uts", "comune", "geometry"]
    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: g if g.geom_type == "MultiPolygon" else
                  __import__("shapely.ops", fromlist=["unary_union"]).unary_union([g])
        if g else None
    )
    from shapely.geometry import MultiPolygon
    gdf["geometry"] = gdf["geometry"].apply(
        lambda g: MultiPolygon([g]) if g and g.geom_type == "Polygon" else g
    )
    gdf = gdf.rename_geometry("wkb_geometry")
    gdf.to_postgis("admin_comuni", engine, schema="reference", if_exists="append", index=False)
    print(f"  Loaded {len(gdf)} comuni into reference.admin_comuni")


def main() -> None:
    conn = get_conn()
    engine = get_engine()

    print("[1/2] Creating schemas and raw tables …")
    with conn.cursor() as cur:
        cur.execute(_SCHEMAS_AND_RAW_DDL)
    conn.commit()
    print("  Done.")

    print("[2/2] Loading reference.admin_comuni …")
    _load_admin_comuni(conn, engine)
    conn.commit()

    conn.close()
    print("\nSetup complete.")


if __name__ == "__main__":
    main()
