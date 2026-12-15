"""
Builds final.* tables by merging public.* (canonical/existing data) with
non-duplicate records from raw.* (newly ingested sources).

final.* tables are dropped and fully recreated on each run — they are
query/export tables, not the source of truth. The source of truth is always
public.* + raw.*.

Each final record carries:
  data_source  varchar  — e.g. 'dba_caches', 'osm', 'terna'
  source_schema varchar — 'public' | 'raw'  (to trace back to origin)
  original_id  integer  — id in the source table

Usage
-----
    from scripts.pipeline.merger import run_merge
    run_merge(conn)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

# ── Per-table merge SQL ────────────────────────────────────────────────────────
# Pattern: SELECT from public.* (data_source='dba_caches') UNION ALL
#          SELECT from raw.* WHERE NOT is_duplicate (data_source=r.source)
# NULLs fill columns that the raw schema doesn't carry.

_MERGE = {

"power_lines": """
DROP TABLE IF EXISTS final.power_lines;
CREATE TABLE final.power_lines AS
SELECT
    id AS original_id, 'public'::varchar AS source_schema,
    name, operator, source_type,
    line_type, power_line_type, installation_position,
    circuits, region, cable_type, cable_material, pipe_material,
    voltage, length, imputation_method,
    cod_rip, cod_reg, cod_prov, cod_cm, cod_uts, comune,
    cod_rip_list, cod_reg_list, cod_prov_list, cod_cm_list, cod_uts_list, comuni_list,
    source,
    COALESCE(source, 'dba_caches')::varchar AS data_source,
    wkb_geometry
FROM public.power_lines

UNION ALL

SELECT
    r.id AS original_id, 'raw'::varchar AS source_schema,
    r.name, r.operator,
    0 AS source_type,
    r.line_type, r.power_line_type,
    NULL::integer   AS installation_position,
    r.circuits,
    NULL::integer   AS region,
    NULL::integer   AS cable_type,
    NULL::integer   AS cable_material,
    NULL::integer   AS pipe_material,
    r.voltage,
    NULL::double precision AS length,
    NULL::varchar   AS imputation_method,
    r.cod_rip, r.cod_reg, r.cod_prov, r.cod_cm, r.cod_uts, r.comune,
    NULL::integer[] AS cod_rip_list,
    NULL::integer[] AS cod_reg_list,
    NULL::integer[] AS cod_prov_list,
    NULL::integer[] AS cod_cm_list,
    NULL::integer[] AS cod_uts_list,
    NULL::varchar[] AS comuni_list,
    r.source,
    r.source        AS data_source,
    r.wkb_geometry
FROM raw.power_lines r
WHERE NOT r.is_duplicate;

CREATE INDEX ON final.power_lines USING GIST(wkb_geometry);
CREATE INDEX ON final.power_lines(cod_reg);
CREATE INDEX ON final.power_lines(data_source);
""",

"power_substations": """
DROP TABLE IF EXISTS final.power_substations;
CREATE TABLE final.power_substations AS
SELECT
    id AS original_id, 'public'::varchar AS source_schema,
    name, source_type, substation_type, node_type,
    region, voltage, operator, istat_code,
    cod_rip, cod_reg, cod_prov, cod_cm, cod_uts, comune,
    source,
    COALESCE(source, 'dba_caches')::varchar AS data_source,
    wkb_geometry
FROM public.power_substations

UNION ALL

SELECT
    r.id AS original_id, 'raw'::varchar AS source_schema,
    r.name,
    0 AS source_type,
    r.substation_type, r.node_type,
    NULL::integer AS region,
    r.voltage, r.operator,
    NULL::varchar AS istat_code,
    r.cod_rip, r.cod_reg, r.cod_prov, r.cod_cm, r.cod_uts, r.comune,
    r.source,
    r.source AS data_source,
    r.wkb_geometry
FROM raw.power_substations r
WHERE NOT r.is_duplicate;

CREATE INDEX ON final.power_substations USING GIST(wkb_geometry);
CREATE INDEX ON final.power_substations(cod_reg);
CREATE INDEX ON final.power_substations(data_source);
""",

"power_generation": """
DROP TABLE IF EXISTS final.power_generation;
CREATE TABLE final.power_generation AS
SELECT
    id AS original_id, 'public'::varchar AS source_schema,
    name, operator, source_type, power_plant_type,
    region, power_kw, area, height, istat_code,
    cod_rip, cod_reg, cod_prov, cod_cm, cod_uts, comune,
    source,
    COALESCE(source, 'dba_caches')::varchar AS data_source,
    wkb_geometry
FROM public.power_generation

UNION ALL

SELECT
    r.id AS original_id, 'raw'::varchar AS source_schema,
    r.name, r.operator,
    0 AS source_type,
    r.power_plant_type,
    NULL::integer AS region,
    r.power_kw,
    NULL::double precision AS area,
    NULL::double precision AS height,
    NULL::varchar AS istat_code,
    r.cod_rip, r.cod_reg, r.cod_prov, r.cod_cm, r.cod_uts, r.comune,
    r.source,
    r.source AS data_source,
    r.wkb_geometry
FROM raw.power_generation r
WHERE NOT r.is_duplicate;

CREATE INDEX ON final.power_generation USING GIST(wkb_geometry);
CREATE INDEX ON final.power_generation(cod_reg);
CREATE INDEX ON final.power_generation(data_source);
""",

"power_supports": """
DROP TABLE IF EXISTS final.power_supports;
CREATE TABLE final.power_supports AS
SELECT
    id AS original_id, 'public'::varchar AS source_schema,
    source_type, support_type, region,
    material, structure, height,
    cod_rip, cod_reg, cod_prov, cod_cm, cod_uts, comune,
    source,
    COALESCE(source, 'dba_caches')::varchar AS data_source,
    wkb_geometry
FROM public.power_supports

UNION ALL

SELECT
    r.id AS original_id, 'raw'::varchar AS source_schema,
    0 AS source_type,
    r.support_type,
    NULL::integer AS region,
    r.material,
    NULL::varchar AS structure,
    r.height,
    r.cod_rip, r.cod_reg, r.cod_prov, r.cod_cm, r.cod_uts, r.comune,
    r.source,
    r.source AS data_source,
    r.wkb_geometry
FROM raw.power_supports r
WHERE NOT r.is_duplicate;

CREATE INDEX ON final.power_supports USING GIST(wkb_geometry);
CREATE INDEX ON final.power_supports(cod_reg);
CREATE INDEX ON final.power_supports(data_source);
""",

"power_transformers": """
DROP TABLE IF EXISTS final.power_transformers;
CREATE TABLE final.power_transformers AS
SELECT
    id AS original_id, 'public'::varchar AS source_schema,
    source_type, region, transformer_type,
    primary_voltage, secondary_voltage, rating_kva, operator,
    cod_rip, cod_reg, cod_prov, cod_cm, cod_uts, comune,
    source,
    COALESCE(source, 'dba_caches')::varchar AS data_source,
    wkb_geometry
FROM public.power_transformers

UNION ALL

SELECT
    r.id AS original_id, 'raw'::varchar AS source_schema,
    0 AS source_type,
    NULL::integer AS region,
    NULL::varchar AS transformer_type,
    r.primary_voltage, r.secondary_voltage,
    NULL::double precision AS rating_kva,
    r.operator,
    r.cod_rip, r.cod_reg, r.cod_prov, r.cod_cm, r.cod_uts, r.comune,
    r.source,
    r.source AS data_source,
    r.wkb_geometry
FROM raw.power_transformers r
WHERE NOT r.is_duplicate;

CREATE INDEX ON final.power_transformers USING GIST(wkb_geometry);
CREATE INDEX ON final.power_transformers(cod_reg);
CREATE INDEX ON final.power_transformers(data_source);
""",
}


def run_merge(conn) -> dict[str, dict]:
    """
    Rebuild all final.* tables.

    Returns {table: {total, from_public, from_raw}} for each table.
    """
    stats: dict[str, dict] = {}

    with conn.cursor() as cur:
        for table, sql in _MERGE.items():
            cur.execute(sql)

            cur.execute(f"SELECT count(*) FROM final.{table}")
            total = cur.fetchone()[0]

            cur.execute(
                f"SELECT count(*) FROM final.{table} WHERE source_schema = 'raw'"
            )
            from_raw = cur.fetchone()[0]

            stats[table] = {
                "total":       total,
                "from_public": total - from_raw,
                "from_raw":    from_raw,
            }
            print(
                f"  final.{table}: {total:,} rows "
                f"({total - from_raw:,} existing + {from_raw:,} new from raw)"
            )

    conn.commit()
    return stats
