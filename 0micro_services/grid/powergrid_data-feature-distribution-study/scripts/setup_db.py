"""
DB setup script:
- Adds useful indexes (region, source_type, voltage) to existing tables
- Creates synthetic distribution network tables
- Creates a helper view per region
- Derives geodesic length for all power_lines rows missing it
- Adds imputation_method column for voltage provenance tracking
- Creates data_quality_log table for pipeline quality tagging
- Creates generation_log table for resumable full-Italy generation (future)
Run once after restoring backups. Safe to re-run (idempotent).
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from powergrid.db import get_conn


DDL = """
-- ── Additional indexes ─────────────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_power_lines_region
    ON power_lines (region);

CREATE INDEX IF NOT EXISTS idx_power_lines_voltage
    ON power_lines (voltage)
    WHERE voltage IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_power_lines_source_type
    ON power_lines (source_type);

CREATE INDEX IF NOT EXISTS idx_power_substations_region
    ON power_substations (region);

CREATE INDEX IF NOT EXISTS idx_power_substations_source_type
    ON power_substations (source_type);

CREATE INDEX IF NOT EXISTS idx_power_generation_region
    ON power_generation (region);

CREATE INDEX IF NOT EXISTS idx_power_supports_region
    ON power_supports (region);

-- ── Synthetic distribution network tables ───────────────────────────────────

CREATE TABLE IF NOT EXISTS synthetic_distribution_lines (
    id              SERIAL PRIMARY KEY,
    area_id         VARCHAR(64)  NOT NULL,
    area_name       VARCHAR(128),
    substation_id   INTEGER      REFERENCES power_substations(id),
    voltage_kv      DOUBLE PRECISION,
    length_m        DOUBLE PRECISION,
    r_ohm_per_km    DOUBLE PRECISION,
    x_ohm_per_km    DOUBLE PRECISION,
    source          VARCHAR(128),
    created_at      TIMESTAMPTZ DEFAULT now(),
    wkb_geometry    geometry(LineString, 4326)
);

CREATE INDEX IF NOT EXISTS idx_syn_lines_area_id
    ON synthetic_distribution_lines (area_id);

CREATE INDEX IF NOT EXISTS idx_syn_lines_geom
    ON synthetic_distribution_lines USING gist (wkb_geometry);


CREATE TABLE IF NOT EXISTS synthetic_distribution_nodes (
    id              SERIAL PRIMARY KEY,
    area_id         VARCHAR(64)  NOT NULL,
    node_type       VARCHAR(32),   -- 'bus','load','generator','junction'
    voltage_kv      DOUBLE PRECISION,
    source          VARCHAR(128),
    created_at      TIMESTAMPTZ DEFAULT now(),
    wkb_geometry    geometry(Point, 4326)
);

CREATE INDEX IF NOT EXISTS idx_syn_nodes_area_id
    ON synthetic_distribution_nodes (area_id);

CREATE INDEX IF NOT EXISTS idx_syn_nodes_geom
    ON synthetic_distribution_nodes USING gist (wkb_geometry);


CREATE TABLE IF NOT EXISTS synthetic_distribution_loads (
    id              SERIAL PRIMARY KEY,
    node_id         INTEGER REFERENCES synthetic_distribution_nodes(id),
    area_id         VARCHAR(64)  NOT NULL,
    load_type       VARCHAR(32),   -- 'residential','commercial','industrial'
    peak_kw         DOUBLE PRECISION,
    annual_kwh      DOUBLE PRECISION,
    source          VARCHAR(128),
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_syn_loads_node_id
    ON synthetic_distribution_loads (node_id);

CREATE INDEX IF NOT EXISTS idx_syn_loads_area_id
    ON synthetic_distribution_loads (area_id);


-- ── Attribute derivation and imputation support ────────────────────────────

-- Derive geodesic length (metres) for all rows that are missing it.
-- Uses ST_Length with geography cast for accuracy. Tag: DERIVED, confidence 95%.
UPDATE power_lines
SET length = ST_Length(wkb_geometry::geography)
WHERE length IS NULL OR length::text = 'NaN';

-- Column to record which imputation strategy assigned the voltage value.
ALTER TABLE power_lines ADD COLUMN IF NOT EXISTS imputation_method VARCHAR(32);

-- ── Quality tracking table ───────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS data_quality_log (
    id             SERIAL PRIMARY KEY,
    area_id        VARCHAR(64),
    field_name     VARCHAR(64)   NOT NULL,
    entity_type    VARCHAR(64)   NOT NULL,
    entity_id      VARCHAR(128),
    tag            VARCHAR(16)   NOT NULL,  -- MEASURED/DERIVED/ESTIMATED/ASSUMED/SYNTHETIC
    confidence_pct DOUBLE PRECISION NOT NULL,
    source         TEXT,
    notes          TEXT,
    created_at     TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dql_area_id
    ON data_quality_log (area_id);

CREATE INDEX IF NOT EXISTS idx_dql_tag
    ON data_quality_log (tag);

-- ── Generation log for future full-Italy run ────────────────────────────────

CREATE TABLE IF NOT EXISTS generation_log (
    id           SERIAL PRIMARY KEY,
    area_id      VARCHAR(64),
    comune_name  VARCHAR(128),
    region_code  INTEGER,
    tool         VARCHAR(32),     -- 'dingo' / 'pylovo' / 'both'
    status       VARCHAR(32),     -- 'pending' / 'running' / 'done' / 'failed'
    n_mv_lines   INTEGER,
    n_lv_lines   INTEGER,
    n_nodes      INTEGER,
    peak_kw      DOUBLE PRECISION,
    runtime_s    DOUBLE PRECISION,
    error_msg    TEXT,
    created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_gen_log_status
    ON generation_log (status);

-- ── Convenience view: all components with region name ───────────────────────

CREATE OR REPLACE VIEW v_lines_with_region AS
SELECT l.*,
       CASE l.region
           WHEN -100 THEN 'Unknown'
           WHEN 1  THEN 'Piemonte'
           WHEN 2  THEN 'Valle d''Aosta'
           WHEN 3  THEN 'Lombardia'
           WHEN 4  THEN 'Trentino-Alto Adige'
           WHEN 5  THEN 'Veneto'
           WHEN 6  THEN 'Friuli-Venezia Giulia'
           WHEN 7  THEN 'Liguria'
           WHEN 8  THEN 'Emilia-Romagna'
           WHEN 9  THEN 'Toscana'
           WHEN 10 THEN 'Umbria'
           WHEN 11 THEN 'Marche'
           WHEN 12 THEN 'Lazio'
           WHEN 13 THEN 'Abruzzo'
           WHEN 14 THEN 'Molise'
           WHEN 15 THEN 'Campania'
           WHEN 16 THEN 'Puglia'
           WHEN 17 THEN 'Basilicata'
           WHEN 18 THEN 'Calabria'
           WHEN 19 THEN 'Sicilia'
           WHEN 20 THEN 'Sardegna'
           ELSE 'Unknown'
       END AS region_name
FROM power_lines l;


CREATE OR REPLACE VIEW v_substations_with_region AS
SELECT s.*,
       CASE s.region
           WHEN -100 THEN 'Unknown'
           WHEN 1  THEN 'Piemonte'
           WHEN 2  THEN 'Valle d''Aosta'
           WHEN 3  THEN 'Lombardia'
           WHEN 4  THEN 'Trentino-Alto Adige'
           WHEN 5  THEN 'Veneto'
           WHEN 6  THEN 'Friuli-Venezia Giulia'
           WHEN 7  THEN 'Liguria'
           WHEN 8  THEN 'Emilia-Romagna'
           WHEN 9  THEN 'Toscana'
           WHEN 10 THEN 'Umbria'
           WHEN 11 THEN 'Marche'
           WHEN 12 THEN 'Lazio'
           WHEN 13 THEN 'Abruzzo'
           WHEN 14 THEN 'Molise'
           WHEN 15 THEN 'Campania'
           WHEN 16 THEN 'Puglia'
           WHEN 17 THEN 'Basilicata'
           WHEN 18 THEN 'Calabria'
           WHEN 19 THEN 'Sicilia'
           WHEN 20 THEN 'Sardegna'
           ELSE 'Unknown'
       END AS region_name
FROM power_substations s;
"""


def main():
    print("Applying DB setup (indexes + synthetic tables + views)…")
    conn = get_conn()
    conn.autocommit = True
    cur = conn.cursor()
    for stmt in DDL.strip().split(";"):
        stmt = stmt.strip()
        if stmt:
            try:
                cur.execute(stmt)
                # Print first word of statement as progress
                print(f"  OK: {stmt.split()[0]} {stmt.split()[2] if len(stmt.split())>2 else ''}")
            except Exception as e:
                print(f"  WARN: {e}")
    cur.close()
    conn.close()
    print("\nDone.")


if __name__ == "__main__":
    main()
