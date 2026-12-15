# National PowerGrid ITA — Data Quality Report

*Generated: 2026-05-08 17:32:35*

---

## Table of Contents

1. [Overview](#1-overview)
2. [Table Schemas](#2-table-schemas)
3. [Data Quality — Field Completeness](#3-data-quality--field-completeness)
4. [Data Sources](#4-data-sources)
5. [Regional Coverage](#5-regional-coverage)
6. [Casefile Potential](#6-power-grid-casefile-potential)
7. [What Is Missing](#7-what-is-missing)
8. [Synthetic Network Extension](#8-synthetic-distribution-network-extension)
9. [Usage Guide](#9-how-to-use-the-data)
10. [Geographic Assignment & Plottability](#10-geographic-assignment--plottability)

---

## 1. Overview

| Table | Rows | Disk size |
|-------|-----:|-----------|
| power_lines | 1,015,584 | 233 MB |
| power_substations | 47,116 | 13 MB |
| power_generation | 119,433 | 20 MB |
| power_supports | 674,973 | 96 MB |
| power_transformers | 5,751 | 952 kB |

**Geographic extent (from power_lines):** lon [6.6612, 20.0151], lat [35.9438, 47.0374] — covers all of Italy.

**Coordinate system:** WGS84 (EPSG:4326) for all tables.

## 2. Table Schemas

### power_lines

| Column | Type | Nullable |
|--------|------|----------|
| id | integer | NO |
| name | character varying | YES |
| operator | character varying | YES |
| source_type | integer | NO |
| line_type | integer | YES |
| power_line_type | integer | YES |
| installation_position | integer | YES |
| circuits | integer | YES |
| region | integer | YES |
| cable_type | integer | YES |
| cable_material | integer | YES |
| pipe_material | integer | YES |
| voltage | double precision | YES |
| length | double precision | YES |
| wkb_geometry | USER-DEFINED | YES |

### power_substations

| Column | Type | Nullable |
|--------|------|----------|
| id | integer | NO |
| name | character varying | YES |
| source_type | integer | NO |
| substation_type | integer | YES |
| node_type | character varying | YES |
| region | integer | YES |
| voltage | double precision | YES |
| operator | character varying | YES |
| istat_code | character varying | YES |
| wkb_geometry | USER-DEFINED | YES |

### power_generation

| Column | Type | Nullable |
|--------|------|----------|
| id | integer | NO |
| name | character varying | YES |
| operator | character varying | YES |
| source_type | integer | NO |
| power_plant_type | integer | YES |
| region | integer | YES |
| power_kw | double precision | YES |
| area | double precision | YES |
| height | double precision | YES |
| istat_code | character varying | YES |
| wkb_geometry | USER-DEFINED | YES |

### power_supports

| Column | Type | Nullable |
|--------|------|----------|
| id | integer | NO |
| source_type | integer | NO |
| support_type | integer | YES |
| region | integer | YES |
| material | character varying | YES |
| structure | character varying | YES |
| height | double precision | YES |
| wkb_geometry | USER-DEFINED | YES |

### power_transformers

| Column | Type | Nullable |
|--------|------|----------|
| id | integer | NO |
| source_type | integer | NO |
| region | integer | YES |
| transformer_type | character varying | YES |
| primary_voltage | double precision | YES |
| secondary_voltage | double precision | YES |
| rating_kva | double precision | YES |
| operator | character varying | YES |
| wkb_geometry | USER-DEFINED | YES |

## 3. Data Quality — Field Completeness

> Fields using `-100` as sentinel for 'unknown' are counted as missing.

### power_lines

Total records: **1,015,584**

| Field | Missing | Missing % |
|-------|--------:|----------:|
| name | 983,227 | 96.8% |
| operator | 987,906 | 97.3% |
| line_type | 685,038 | 67.5% |
| power_line_type | 979,359 | 96.4% |
| region | 60,636 | 6.0% |
| voltage | 979,359 | 96.4% |
| length | 999,321 | 98.4% |

**Completeness score (key fields):** 1.6/100

**Voltage distribution:**

| Band | Count | % |
|------|------:|---|
| unknown | 979,359 | 96.4% |
| MHV (60-219 kV) | 12,521 | 1.2% |
| HV (>=220 kV) | 10,468 | 1.0% |
| LV (<1 kV) | 8,589 | 0.8% |
| MV (1-59 kV) | 4,647 | 0.5% |

### power_substations

Total records: **47,116**

| Field | Missing | Missing % |
|-------|--------:|----------:|
| name | 41,703 | 88.5% |
| operator | 38,676 | 82.1% |
| region | 44,715 | 94.9% |
| substation_type | 31,914 | 67.7% |
| voltage | 41,649 | 88.4% |
| istat_code | 39,777 | 84.4% |

**Top node_type values:**

| node_type | Count |
|-----------|------:|
| minor_distribution | 26,698 |
| substation | 7,819 |
| cabina di trasformazione media tensione | 5,344 |
| distribution | 2,422 |
| transmission | 1,075 |
| cabina elettrica | 798 |
| Stazione e Antenna per Telecomunicazioni | 773 |
| industrial | 657 |
| traction | 470 |
| Stazione Elettrica di Carico (Cabina Primaria) | 192 |

### power_generation

Total records: **119,433**

| Field | Missing | Missing % |
|-------|--------:|----------:|
| name | 117,396 | 98.3% |
| operator | 118,229 | 99.0% |
| region | 100,118 | 83.8% |
| power_plant_type | 494 | 0.4% |
| power_kw | 117,611 | 98.5% |
| istat_code | 117,615 | 98.5% |

**Plant type distribution:**

| Code | Name | Count | % |
|------|------|------:|---|
| 1 | Solar/PV | 103,707 | 86.8% |
| 2 | Wind | 12,287 | 10.3% |
| 0 | Thermal/Fossil | 1,539 | 1.3% |
| 5 | Biomass/Other renewables | 1,312 | 1.1% |
| -100 | Unknown | 494 | 0.4% |
| 3 | Hydro | 60 | 0.1% |
| 4 | Nuclear | 34 | 0.0% |

### power_supports

Total records: **674,973**

| Field | Missing | Missing % |
|-------|--------:|----------:|
| region | 604,069 | 89.5% |
| support_type | 19,579 | 2.9% |
| material | 652,651 | 96.7% |
| height | 593,424 | 87.9% |

### power_transformers

Total records: **5,751**

| Field | Missing | Missing % |
|-------|--------:|----------:|
| region | 5,751 | 100.0% |
| transformer_type | 0 | 0.0% |
| primary_voltage | 5,348 | 93.0% |
| secondary_voltage | 5,564 | 96.7% |
| rating_kva | 5,751 | 100.0% |

## 4. Data Sources

Each record carries a `source_type` flag: 0=OSM (open), 1=Official/Proprietary.

| Table | OSM (0) | Official (1) |
|-------|--------:|-------------:|
| power_lines | 955,009 | 60,575 |
| power_substations | 7,681 | 39,435 |
| power_generation | 19,650 | 99,783 |
| power_supports | 87,184 | 587,789 |
| power_transformers | 0 | 5,751 |

> `source_type=1` records are generally higher quality with more attributes filled.

## 5. Regional Coverage

> Region `-100` means 'not geographically assigned' in the source data.


| Region code | Region name | Lines | Substations | Generators | Supports | Transformers | Total |
|-------------|-------------|------:|------------:|-----------:|---------:|-------------:|------:|
| 1 | Piemonte | 601 | 0 | 0 | 0 | 0 | 601 |
| 2 | Valle d'Aosta | 6,380 | 993 | 0 | 98 | 0 | 7,471 |
| 3 | Lombardia | 235,520 | 0 | 7 | 0 | 0 | 235,527 |
| 5 | Veneto | 451,459 | 0 | 0 | 0 | 0 | 451,459 |
| 6 | Friuli-Venezia Giulia | 19,681 | 293 | 58 | 19,579 | 0 | 39,611 |
| 7 | Liguria | 3,300 | 0 | 0 | 6 | 0 | 3,306 |
| 9 | Toscana | 193,958 | 0 | 0 | 0 | 0 | 193,958 |
| 10 | Umbria | 4,987 | 0 | 0 | 0 | 0 | 4,987 |
| 11 | Marche | 7,564 | 0 | 0 | 0 | 0 | 7,564 |
| 12 | Lazio | 22,264 | 0 | 0 | 0 | 0 | 22,264 |
| 13 | Abruzzo | 2,380 | 0 | 0 | 0 | 0 | 2,380 |
| 14 | Molise | 50 | 0 | 0 | 0 | 0 | 50 |
| 15 | Campania | 0 | 0 | 0 | 6,059 | 0 | 6,059 |
| 16 | Puglia | 134 | 0 | 0 | 0 | 0 | 134 |
| 17 | Basilicata | 104 | 273 | 44 | 6,294 | 0 | 6,715 |
| 18 | Calabria | 6,566 | 842 | 19,206 | 38,868 | 0 | 65,482 |
| -100 | Unknown/Not assigned | 60,636 | 44,715 | 100,118 | 604,069 | 5,751 | 815,289 |

**Most complete region:** Veneto (region 5) — 451,459 total records

**Least complete region:** Molise (region 14) — 50 total records


### Coverage assessment by region

| Region | Coverage quality | Notes |
|--------|-----------------|-------|
| Piemonte (1) | Very low | 601 records across all tables |
| Valle d'Aosta (2) | Low | 7,471 records across all tables |
| Lombardia (3) | High | 235,527 records across all tables |
| Veneto (5) | High | 451,459 records across all tables |
| Friuli-Venezia Giulia (6) | Medium | 39,611 records across all tables |
| Liguria (7) | Low | 3,306 records across all tables |
| Toscana (9) | High | 193,958 records across all tables |
| Umbria (10) | Low | 4,987 records across all tables |
| Marche (11) | Low | 7,564 records across all tables |
| Lazio (12) | Medium | 22,264 records across all tables |
| Abruzzo (13) | Low | 2,380 records across all tables |
| Molise (14) | Very low | 50 records across all tables |
| Campania (15) | Low | 6,059 records across all tables |
| Puglia (16) | Very low | 134 records across all tables |
| Basilicata (17) | Low | 6,715 records across all tables |
| Calabria (18) | Medium | 65,482 records across all tables |

## 6. Power Grid Casefile Potential


A usable power grid casefile for a region requires at minimum:
- Transmission/HV lines with voltage data
- Substations with voltage levels
- Generation plants with capacity (power_kw)
- Transformer ratings

The following table assesses readiness per region for generating a casefile:

| Region | HV lines | Substations | Generators w/ kW | Ready for casefile? |
|--------|--------:|------------:|-----------------:|---------------------|
| Piemonte (1) | 100 | 0 | 335 | Sparse — insufficient for casefile |
| Valle d'Aosta (2) | 125 | 993 | 1 | Partial — missing attributes |
| Lombardia (3) | 4,759 | 0 | 7 | Lines only — needs substations/gen |
| Trentino-Alto Adige (4) | 0 | 0 | 0 | No HV data |
| Veneto (5) | 0 | 0 | 0 | No HV data |
| Friuli-Venezia Giulia (6) | 0 | 293 | 59 | No HV data |
| Liguria (7) | 0 | 0 | 0 | No HV data |
| Emilia-Romagna (8) | 0 | 0 | 0 | No HV data |
| Toscana (9) | 0 | 0 | 5 | No HV data |
| Umbria (10) | 289 | 0 | 3 | Lines only — needs substations/gen |
| Marche (11) | 1,155 | 0 | 1 | Lines only — needs substations/gen |
| Lazio (12) | 0 | 0 | 1 | No HV data |
| Abruzzo (13) | 0 | 0 | 0 | No HV data |
| Molise (14) | 0 | 0 | 0 | No HV data |
| Campania (15) | 0 | 0 | 0 | No HV data |
| Puglia (16) | 0 | 0 | 0 | No HV data |
| Basilicata (17) | 104 | 273 | 0 | Sparse — insufficient for casefile |
| Calabria (18) | 0 | 842 | 1,418 | No HV data |
| Sicilia (19) | 0 | 0 | 0 | No HV data |
| Sardegna (20) | 0 | 0 | 0 | No HV data |

> **Note:** No region currently has sufficient voltage + topology attributes for a complete N-1 security casefile. The data is best used as a geographic backbone (line routing, node locations) to be enriched with official Terna data for electrical parameters.

## 7. What Is Missing


The following critical power grid attributes are largely absent or poorly populated:

| Missing attribute | Impact | Where |
|-------------------|--------|-------|
| `voltage` on lines | Cannot classify HV/MV/LV | ~96% of power_lines |
| `length` on lines | Cannot compute impedances | ~96% of power_lines |
| `name` / `operator` | No asset identification | Most tables |
| `region` (assigned) | No geographic routing for ~60% of lines | power_lines (-100) |
| `power_kw` for generators | Cannot compute generation capacity | power_generation |
| `rating_kva` for transformers | Cannot compute transformer limits | power_transformers |
| `primary_voltage` / `secondary_voltage` on transformers | No voltage transformation levels | power_transformers |
| Line impedance / reactance | Required for load flow | Not in schema |
| Bus-bar / node connectivity | Required for topology | Not in schema |
| Feeder IDs | Required for distribution casefile | Not in schema |


## 8. Synthetic Distribution Network Extension


Three tables have been added to the database for storing synthetic distribution network portions:

### synthetic_distribution_lines
Stores synthetic MV/LV line segments attached to existing substations.

| Column | Type | Description |
|--------|------|-------------|
| id | serial PK | |
| area_id | varchar | Identifies the synthetic area (e.g. ISTAT code or bbox hash) |
| area_name | varchar | Human-readable area label |
| substation_id | int | FK to power_substations.id (attachment point) |
| voltage_kv | float | Line voltage |
| length_m | float | Length in metres |
| r_ohm_per_km | float | Resistance parameter |
| x_ohm_per_km | float | Reactance parameter |
| source | varchar | Generation method or model name |
| wkb_geometry | geometry(LineString,4326) | Line route |

### synthetic_distribution_nodes
Stores synthetic MV/LV buses/nodes.

| Column | Type | Description |
|--------|------|-------------|
| id | serial PK | |
| area_id | varchar | Same area key as lines |
| node_type | varchar | 'bus', 'load', 'generator', 'junction' |
| voltage_kv | float | Nominal voltage |
| source | varchar | Generation model |
| wkb_geometry | geometry(Point,4326) | Node location |

### synthetic_distribution_loads
Stores synthetic load demand profiles at nodes.

| Column | Type | Description |
|--------|------|-------------|
| id | serial PK | |
| node_id | int | FK to synthetic_distribution_nodes.id |
| area_id | varchar | |
| load_type | varchar | 'residential', 'commercial', 'industrial' |
| peak_kw | float | Peak demand |
| annual_kwh | float | Annual energy |
| source | varchar | Generation model |

## 9. How to Use the Data


See `README.md` for full examples. Quick reference:

```python
import sys
sys.path.insert(0, '/path/to/powergrid_data')
from powergrid.db import test_connection, run_df
from powergrid.query import get_hv_lines, get_components_for_region

test_connection()

# Get all HV lines for Lombardia (region 3)
hv = get_hv_lines(min_voltage_kv=132, region=3)

# Get all components in a bounding box
from powergrid.query import get_lines_in_bbox
lines = get_lines_in_bbox(9.0, 45.0, 10.0, 46.0)

# Raw SQL
df = run_df("SELECT region, COUNT(*) FROM power_lines GROUP BY region ORDER BY region")
```

## 10. Geographic Assignment & Plottability

> Italy bounding box used: lon [6.5, 19.0], lat [35.4, 47.2]

### 10.1 Geometry availability

| Table | Total | NULL geometry | Invalid geometry | Empty geometry | Plottable |
|-------|------:|--------------:|----------------:|---------------:|----------:|
| power_lines | 1,015,584 | 0 | 0 | 0 | 1,015,584 (100.0%) |
| power_substations | 47,116 | 0 | 0 | 0 | 47,116 (100.0%) |
| power_generation | 119,433 | 0 | 0 | 0 | 119,433 (100.0%) |
| power_supports | 674,973 | 0 | 0 | 0 | 674,973 (100.0%) |
| power_transformers | 5,751 | 0 | 0 | 0 | 5,751 (100.0%) |

> **All records have geometry and are within Italy. 100% are plottable.**

### 10.2 Geometry type breakdown

Geometry type affects how features are rendered (points vs centroids vs lines):

| Table | Geometry type | Count | Render method |
|-------|--------------|------:|---------------|
| power_lines | MULTILINESTRING | 1,015,584 | Multi-segment line |
| power_substations | POLYGON | 38,231 | Centroid for point maps, outline for polygon maps |
| power_substations | MULTIPOINT | 7,339 | Centroid or explode to points |
| power_substations | POINT | 1,477 | Direct point marker |
| power_substations | MULTIPOLYGON | 69 | Centroid for point maps, outline for polygon maps |
| power_generation | POINT | 99,827 | Direct point marker |
| power_generation | MULTIPOLYGON | 17,788 | Centroid for point maps, outline for polygon maps |
| power_generation | MULTIPOINT | 1,818 | Centroid or explode to points |
| power_supports | POINT | 674,973 | Direct point marker |
| power_transformers | POINT | 5,751 | Direct point marker |

### 10.3 Spatial extent per table

| Table | Min lon | Min lat | Max lon | Max lat | Span (°lon × °lat) |
|-------|--------:|--------:|--------:|--------:|---------------------|
| power_lines | 6.6612 | 35.9438 | 20.0151 | 47.0374 | 13.35° × 11.09° |
| power_substations | 6.6612 | 35.5141 | 18.5012 | 46.9953 | 11.84° × 11.48° |
| power_generation | 6.6608 | 35.5043 | 18.4533 | 47.0498 | 11.79° × 11.55° |
| power_supports | 6.6616 | 35.5265 | 18.5171 | 47.0075 | 11.86° × 11.48° |
| power_transformers | 6.8872 | 36.7178 | 18.3902 | 46.8903 | 11.5° × 10.17° |

### 10.4 Line density by region (plottable lines per region)

| Region | Total lines | Lines with voltage (plottable by kV) | Lines geometry type |
|--------|------------:|-------------------------------------:|---------------------|
| Veneto (5) | 451,459 | 0 | MultiLineString |
| Lombardia (3) | 235,520 | 4,759 | MultiLineString |
| Toscana (9) | 193,958 | 0 | MultiLineString |
| Lazio (12) | 22,264 | 0 | MultiLineString |
| Friuli-Venezia Giulia (6) | 19,681 | 0 | MultiLineString |
| Marche (11) | 7,564 | 1,155 | MultiLineString |
| Calabria (18) | 6,566 | 0 | MultiLineString |
| Valle d'Aosta (2) | 6,380 | 1,981 | MultiLineString |
| Umbria (10) | 4,987 | 355 | MultiLineString |
| Liguria (7) | 3,300 | 0 | MultiLineString |
| Abruzzo (13) | 2,380 | 0 | MultiLineString |
| Piemonte (1) | 601 | 100 | MultiLineString |
| Puglia (16) | 134 | 0 | MultiLineString |
| Basilicata (17) | 104 | 104 | MultiLineString |
| Molise (14) | 50 | 0 | MultiLineString |

### 10.5 What can be rendered on a map


| Layer | Records | Geometry | Render quality | Notes |
|-------|--------:|---------|---------------|-------|
| All power lines | 1,015,584 | MultiLineString | Full network backbone visible | 96% no voltage label |
| Lines with voltage | 36,225 | MultiLineString | Best for HV/MV classification | Color-coded by voltage band |
| Official lines (src=1) | 60,575 | MultiLineString | Higher attribute quality | Subset of above |
| Substations (centroid) | 47,116 | Mixed → Centroid | Point markers | Color by node_type |
| Generation plants (centroid) | 119,433 | Mixed → Centroid | Point markers | Color by plant type |
| Supports / pylons | 674,973 | Point | Dense point cloud / heatmap | Too dense for individual markers |
| Transformers | 5,751 | Mixed → Centroid | Point markers | Sparse, easy to render |

**Recommendation:** Use a layered map with:
1. Background: all lines (light gray, thin) to show network density
2. Mid-layer: voltage-known lines colored by kV band
3. Top layer: substations + generation + transformers as point markers
4. Optional heatmap for supports/pylons density
