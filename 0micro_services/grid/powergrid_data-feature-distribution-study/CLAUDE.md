# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Activate environment
conda activate powergrid

# Start PostGIS (Docker — port 5433)
docker compose up -d
export PGHOST=localhost PGPORT=5433 PGUSER=powergrid PGPASSWORD=powergrid

# Verify DB connection
python -c "from powergrid.db import test_connection; test_connection()"

# First-time DB setup (create schemas + tables)
python scripts/setup_schemas.py
python scripts/setup_db.py

# Fetch external data (ISTAT census, OSM buildings, PyPSA-Eur)
python scripts/fetch_external_data.py --all-case-studies

# Run case study pipeline
python scripts/run_case_study.py --area torino
python scripts/run_case_study.py --area bergamo

# Generate data quality report → reports/data_quality_report.md
python scripts/analyze.py

# Render maps → reports/powergrid_static.png + reports/powergrid_map.html
python scripts/render_map.py

# Run tests
pytest tests/ -v

# Direct psql access
psql -h localhost -p 5433 -U powergrid -d "National_PowerGrid_ITA"
```

## Architecture

### Package (`powergrid/`)
- **`db.py`** — single source of truth for the DB connection. Exposes `get_conn()` (raw psycopg2), `get_engine()` (SQLAlchemy), `run_query()` (list of dicts), `run_df()` (pandas DataFrame), `run_gdf()` (GeoDataFrame via geopandas). All other modules import from here.
- **`query.py`** — ready-made spatial and attribute queries. Functions return DataFrames or GeoDataFrames. CRUD helpers (`get_by_id`, `update_record`, `delete_record`) validate against an explicit allowlist of table names.
- **`constants.py`** — all integer enum dicts: `REGIONS`, `SOURCE_TYPES`, `LINE_TYPES`, `POWER_LINE_TYPES`, `SUBSTATION_TYPES`, `PLANT_TYPES`, `SUPPORT_TYPES`, plus `TABLES` and `SYNTHETIC_TABLES` lists.

### Scripts (`scripts/`)
All scripts add the repo root to `sys.path` so `powergrid` can be imported without a package install.
- **`setup_db.py`** — runs DDL (indexes, synthetic tables, views) idempotently via `CREATE IF NOT EXISTS` / `CREATE OR REPLACE`. Safe to re-run.
- **`analyze.py`** — queries the live DB and writes `reports/data_quality_report.md`.
- **`render_map.py`** — produces a full-Italy static PNG (matplotlib, all ~1M lines) and an interactive HTML map (folium, filtered to ~96K lines for browser performance).

## Database

- **Name:** `National_PowerGrid_ITA` — PostgreSQL 16 + PostGIS 3.4 via Docker on localhost:5433
- **Geometry column:** `wkb_geometry`, always WGS84 / EPSG:4326
- **Connection overrides:** env vars `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`

### Tables
| Table | Geometry | ~Rows |
|---|---|---|
| `power_lines` | MultiLineString | 1,015,000 |
| `power_supports` | Point | 675,000 |
| `power_generation` | Point | 119,000 |
| `power_substations` | Point | 47,000 |
| `power_transformers` | Point | 5,700 |
| `synthetic_distribution_lines` | LineString | (future) |
| `synthetic_distribution_nodes` | Point | (future) |
| `synthetic_distribution_loads` | — | (future) |

Convenience views: `v_lines_with_region`, `v_substations_with_region` (add a readable `region_name` text column).

## Key Data Conventions

- **`-100` sentinel** — used across all integer type fields (`line_type`, `power_line_type`, `substation_type`, `power_plant_type`, etc.) to mean "unknown/not assigned". Treat as NULL in analysis. `analyze.py`'s `null_analysis()` handles this via the `"int_sentinel"` dtype flag.
- **`source_type`** — `0` = OSM (open, sparse attributes), `1` = Official/Proprietary (higher quality, more fields populated).
- **`region`** — ISTAT integer codes (1–20). `-100` = not geographically assigned. Full mapping in `constants.REGIONS`.
- **SQL parameter styles** — `run_query()` uses psycopg2 `%(name)s` placeholders; `run_df()` uses SQLAlchemy `text()` with `:name` named params (though most callers pass no params and embed values directly via f-strings on trusted/constant data).
