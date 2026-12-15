# National PowerGrid ITA — Workspace

PostgreSQL/PostGIS database of Italian power grid components, with Python tooling for analysis, querying, and future synthetic network generation.

---

## Quick start

```bash
# Install dependencies
pip install -r requirements.txt

# Verify connection
python -c "from powergrid.db import test_connection; test_connection()"

# Regenerate data quality report
python scripts/analyze.py

# Apply DB indexes / synthetic tables (run once)
python scripts/setup_db.py
```

---

## Project layout

```
powergrid_data/
├── data_powergridDBA/          # Original PostGIS backups
│   ├── power_lines_backup
│   ├── power_substations_backup
│   ├── power_generation_backup
│   ├── power_supports_backup
│   └── power_transformers_backup
│
├── powergrid/                  # Python package
│   ├── db.py                   # Connection helpers: get_conn(), run_df(), run_gdf()
│   ├── query.py                # Ready-made spatial + attribute queries
│   └── constants.py            # Region codes, type enums
│
├── scripts/
│   ├── setup_db.py             # Indexes, synthetic tables, views — run once
│   └── analyze.py              # Generate reports/data_quality_report.md
│
├── reports/
│   └── data_quality_report.md  # Latest generated report
│
└── requirements.txt
```

---

## Database

- **Name:** `National_PowerGrid_ITA`
- **Host:** localhost:5432
- **Extensions:** PostGIS, PostGIS Topology
- **Coordinate system:** WGS84 (EPSG:4326) for all geometry columns

### Tables

| Table | Rows | Description |
|-------|-----:|-------------|
| `power_lines` | ~1,015,000 | Transmission and distribution lines (MultiLineString) |
| `power_supports` | ~675,000 | Pylons/poles (Point) |
| `power_generation` | ~119,000 | Generation plants — solar, wind, hydro… (Point) |
| `power_substations` | ~47,000 | Substations and transformer cabins (Point) |
| `power_transformers` | ~5,700 | Transformers (Point) |
| `synthetic_distribution_lines` | — | **Future:** synthetic MV/LV lines |
| `synthetic_distribution_nodes` | — | **Future:** synthetic network buses |
| `synthetic_distribution_loads` | — | **Future:** synthetic load profiles |

### Views (convenience)
- `v_lines_with_region` — `power_lines` + readable `region_name` text column
- `v_substations_with_region` — same for `power_substations`

---

## Key field reference

### `region` (integer)
ISTAT region codes. `-100` = not geographically assigned.

| Code | Region |
|------|--------|
| 1 | Piemonte |
| 2 | Valle d'Aosta |
| 3 | Lombardia |
| 5 | Veneto |
| 6 | Friuli-Venezia Giulia |
| 7 | Liguria |
| 9 | Toscana |
| 12 | Lazio |
| 17 | Basilicata |
| 18 | Calabria |
| … | (see `powergrid/constants.py`) |

### `source_type`
- `0` = OSM (OpenStreetMap) — open, less complete attributes
- `1` = Official/Proprietary — higher quality

### `-100` sentinel
Used across integer type fields (`line_type`, `power_line_type`, `substation_type`, etc.) to mean "unknown/not assigned". Treat as NULL in analysis.

---

## Python usage examples

### 1. Basic connection and raw queries

```python
from powergrid.db import test_connection, run_df, run_query, run_gdf

test_connection()

# DataFrame query
df = run_df("SELECT region, COUNT(*) as n FROM power_lines GROUP BY region ORDER BY region")

# Dict result
rows = run_query("SELECT * FROM power_substations WHERE id = %s", (42,))

# GeoDataFrame (requires geopandas)
gdf = run_gdf("SELECT * FROM power_lines WHERE voltage >= 220 LIMIT 1000")
```

### 2. Region-based queries

```python
from powergrid.query import get_components_for_region, list_regions_with_data

# Summary of all regions
df = list_regions_with_data()
print(df)

# All components for Calabria (region 18)
components = get_components_for_region(18)
# Returns dict with keys: lines, substations, generation, supports, transformers
print(components["lines"].head())
print(f"Lines: {len(components['lines'])}")
print(f"Substations: {len(components['substations'])}")
```

### 3. Bounding-box spatial queries

```python
from powergrid.query import get_lines_in_bbox, get_substations_in_bbox

# Milan area
lines = get_lines_in_bbox(min_lon=9.0, min_lat=45.3, max_lon=9.5, max_lat=45.7)
subs  = get_substations_in_bbox(9.0, 45.3, 9.5, 45.7)
```

### 4. Attribute filters

```python
from powergrid.query import get_hv_lines, get_generation_by_type, get_substations_by_type

# High-voltage lines (>=132 kV) in Veneto
hv_lines = get_hv_lines(min_voltage_kv=132, region=5)

# Solar plants
solar = get_generation_by_type(plant_type=1)   # 1 = Solar/PV

# Transmission substations
tsubs = get_substations_by_type(substation_type=1)
```

### 5. Modify / delete records

```python
from powergrid.query import update_record, delete_record, get_by_id

# Read
rec = get_by_id("power_substations", 123)

# Update voltage
update_record("power_substations", 123, {"voltage": 132.0, "operator": "Terna"})

# Delete (be careful — no soft delete)
delete_record("power_substations", 999)
```

### 6. Raw psycopg2 connection (full control)

```python
from powergrid.db import get_conn

with get_conn() as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT id, ST_AsGeoJSON(wkb_geometry) FROM power_substations LIMIT 5")
        for row in cur.fetchall():
            print(row)
    conn.commit()
```

### 7. Query using psql CLI

```bash
psql -h localhost -p 5432 -d "National_PowerGrid_ITA"

-- Count per region with names
SELECT region_name, COUNT(*) FROM v_lines_with_region GROUP BY region_name ORDER BY COUNT(*) DESC;

-- HV lines bbox
SELECT ST_Extent(wkb_geometry) FROM power_lines WHERE voltage >= 132;

-- Substations near a point (within 10 km)
SELECT id, node_type, voltage
FROM power_substations
WHERE ST_DWithin(
    wkb_geometry::geography,
    ST_SetSRID(ST_Point(9.19, 45.46),4326)::geography,
    10000
);
```

---

## Adding synthetic distribution data

```python
from powergrid.db import run_query

# Insert a synthetic area's line segment
run_query("""
    INSERT INTO synthetic_distribution_lines
        (area_id, area_name, substation_id, voltage_kv, length_m, source, wkb_geometry)
    VALUES
        ('ISTAT_015063', 'Napoli Centro', 12345, 15.0, 850.0, 'SyntheticGridGen-v1',
         ST_GeomFromText('LINESTRING(14.268 40.853, 14.271 40.855)', 4326))
""", fetch=False)
```

---

## Restore backups (reference)

```bash
# Create DB
createdb -h localhost -p 5432 "National_PowerGrid_ITA"
psql   -h localhost -p 5432 -d "National_PowerGrid_ITA" -c "CREATE EXTENSION postgis;"

# Restore each backup
for f in power_lines power_substations power_generation power_supports power_transformers; do
  pg_restore -h localhost -p 5432 -d "National_PowerGrid_ITA" \
    --no-owner --no-privileges --clean --if-exists \
    data_powergridDBA/${f}_backup
done

# Apply indexes + synthetic tables
python scripts/setup_db.py
```

---

## Environment variables

Override connection parameters without editing code:

```bash
export PGHOST=localhost
export PGPORT=5432
export PGDATABASE="National_PowerGrid_ITA"
export PGUSER=pietrorandomazzarino
export PGPASSWORD=""   # empty for local trust auth
```
