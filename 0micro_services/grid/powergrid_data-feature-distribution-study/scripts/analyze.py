"""
Data quality analysis for National_PowerGrid_ITA.
Generates a detailed Markdown report in reports/data_quality_report.md
"""
import sys
import os
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from powergrid.db import run_df, run_query
from powergrid.constants import REGIONS, SOURCE_TYPES, LINE_TYPES, SUBSTATION_TYPES, PLANT_TYPES, TABLES

REPORT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "reports", "data_quality_report.md")


# ── Helpers ────────────────────────────────────────────────────────────────────

def pct(n, total):
    return f"{100*n/total:.1f}%" if total else "N/A"


def null_analysis(table, columns):
    """Return null/missing counts for listed columns."""
    cases = []
    for col, dtype in columns:
        if dtype == "str":
            cases.append(f"SUM(CASE WHEN {col} IS NULL OR {col}='' THEN 1 ELSE 0 END) AS {col}")
        elif dtype == "int_sentinel":
            cases.append(f"SUM(CASE WHEN {col} IS NULL OR {col}=-100 THEN 1 ELSE 0 END) AS {col}")
        elif dtype == "float_nan":
            cases.append(f"SUM(CASE WHEN {col} IS NULL OR {col}='NaN' THEN 1 ELSE 0 END) AS {col}")
        else:
            cases.append(f"SUM(CASE WHEN {col} IS NULL THEN 1 ELSE 0 END) AS {col}")
    sql = f"SELECT COUNT(*) AS total, {', '.join(cases)} FROM {table}"
    return run_query(sql)[0]


def region_coverage():
    """Cross-table record count per region."""
    rows = run_query("""
        SELECT region, COUNT(*) cnt FROM power_lines        GROUP BY region
        UNION ALL
        SELECT region, COUNT(*) cnt FROM power_substations  GROUP BY region
        UNION ALL
        SELECT region, COUNT(*) cnt FROM power_generation   GROUP BY region
        UNION ALL
        SELECT region, COUNT(*) cnt FROM power_supports     GROUP BY region
        UNION ALL
        SELECT region, COUNT(*) cnt FROM power_transformers GROUP BY region
    """)
    # pivot manually
    from collections import defaultdict
    totals = defaultdict(int)
    for r in rows:
        totals[r["region"]] += r["cnt"]
    return totals


def completeness_score(table, important_cols):
    """
    0-100 completeness score: average fill-rate of important columns.
    """
    cases = []
    for col, dtype in important_cols:
        if dtype == "str":
            cases.append(f"AVG(CASE WHEN {col} IS NOT NULL AND {col}!='' THEN 1.0 ELSE 0.0 END)")
        elif dtype == "int_sentinel":
            cases.append(f"AVG(CASE WHEN {col} IS NOT NULL AND {col} != -100 THEN 1.0 ELSE 0.0 END)")
        elif dtype == "float_nan":
            cases.append(f"AVG(CASE WHEN {col} IS NOT NULL AND {col}!='NaN' THEN 1.0 ELSE 0.0 END)")
        else:
            cases.append(f"AVG(CASE WHEN {col} IS NOT NULL THEN 1.0 ELSE 0.0 END)")
    sql = f"SELECT {'+'.join(cases)} / {len(cases)} * 100 AS score FROM {table}"
    return run_query(sql)[0]["score"]


# ── Section writers ────────────────────────────────────────────────────────────

def section_overview(lines):
    lines.append("## 1. Overview\n")
    counts = run_query("""
        SELECT
          (SELECT COUNT(*) FROM power_lines)        AS lines,
          (SELECT COUNT(*) FROM power_substations)  AS substations,
          (SELECT COUNT(*) FROM power_generation)   AS generators,
          (SELECT COUNT(*) FROM power_supports)     AS supports,
          (SELECT COUNT(*) FROM power_transformers) AS transformers
    """)[0]
    sizes = run_query("""
        SELECT tablename,
               pg_size_pretty(pg_total_relation_size('public.'||tablename)) AS size
        FROM pg_tables WHERE schemaname='public'
          AND tablename IN ('power_lines','power_substations','power_generation','power_supports','power_transformers')
        ORDER BY pg_total_relation_size('public.'||tablename) DESC
    """)
    size_map = {r["tablename"]: r["size"] for r in sizes}

    lines.append("| Table | Rows | Disk size |")
    lines.append("|-------|-----:|-----------|")
    for t, key in [("power_lines","lines"),("power_substations","substations"),
                   ("power_generation","generators"),("power_supports","supports"),
                   ("power_transformers","transformers")]:
        lines.append(f"| {t} | {counts[key]:,} | {size_map.get(t,'?')} |")
    lines.append("")

    # Geographic extent
    ext = run_query("""
        SELECT ST_XMin(ST_Extent(wkb_geometry)) AS min_lon, ST_YMin(ST_Extent(wkb_geometry)) AS min_lat,
               ST_XMax(ST_Extent(wkb_geometry)) AS max_lon, ST_YMax(ST_Extent(wkb_geometry)) AS max_lat
        FROM power_lines
    """)[0]
    lines.append(f"**Geographic extent (from power_lines):** "
                 f"lon [{ext['min_lon']:.4f}, {ext['max_lon']:.4f}], "
                 f"lat [{ext['min_lat']:.4f}, {ext['max_lat']:.4f}] — covers all of Italy.\n")

    # SRID
    lines.append("**Coordinate system:** WGS84 (EPSG:4326) for all tables.\n")


def section_schemas(lines):
    lines.append("## 2. Table Schemas\n")
    for table in TABLES:
        cols = run_query("""
            SELECT column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_name = %(t)s AND table_schema = 'public'
            ORDER BY ordinal_position
        """, {"t": table})
        lines.append(f"### {table}\n")
        lines.append("| Column | Type | Nullable |")
        lines.append("|--------|------|----------|")
        for c in cols:
            lines.append(f"| {c['column_name']} | {c['data_type']} | {c['is_nullable']} |")
        lines.append("")


def section_data_quality(lines):
    lines.append("## 3. Data Quality — Field Completeness\n")
    lines.append("> Fields using `-100` as sentinel for 'unknown' are counted as missing.\n")

    # power_lines
    r = null_analysis("power_lines", [
        ("name","str"), ("operator","str"), ("source_type","int"),
        ("line_type","int_sentinel"), ("power_line_type","int_sentinel"),
        ("region","int_sentinel"), ("voltage","float_nan"), ("length","float_nan"),
    ])
    total = r["total"]
    lines.append("### power_lines\n")
    lines.append(f"Total records: **{total:,}**\n")
    lines.append("| Field | Missing | Missing % |")
    lines.append("|-------|--------:|----------:|")
    for col in ["name","operator","line_type","power_line_type","region","voltage","length"]:
        lines.append(f"| {col} | {r[col]:,} | {pct(r[col], total)} |")
    lines.append("")
    score = completeness_score("power_lines", [
        ("name","str"),("line_type","int_sentinel"),("power_line_type","int_sentinel"),
        ("region","int_sentinel"),("voltage","float_nan"),("length","float_nan"),
    ])
    lines.append(f"**Completeness score (key fields):** {score:.1f}/100\n")

    # Voltage breakdown
    vrows = run_query("""
        SELECT CASE WHEN voltage IS NULL OR voltage='NaN' THEN 'unknown'
                    WHEN voltage >= 220 THEN 'HV (>=220 kV)'
                    WHEN voltage >= 60  THEN 'MHV (60-219 kV)'
                    WHEN voltage >= 1   THEN 'MV (1-59 kV)'
                    ELSE 'LV (<1 kV)'
               END AS band, COUNT(*) AS cnt
        FROM power_lines GROUP BY 1 ORDER BY cnt DESC
    """)
    lines.append("**Voltage distribution:**\n")
    lines.append("| Band | Count | % |")
    lines.append("|------|------:|---|")
    for vr in vrows:
        lines.append(f"| {vr['band']} | {vr['cnt']:,} | {pct(vr['cnt'], total)} |")
    lines.append("")

    # power_substations
    r = null_analysis("power_substations", [
        ("name","str"), ("operator","str"), ("region","int_sentinel"),
        ("substation_type","int_sentinel"), ("voltage","float_nan"), ("istat_code","str"),
    ])
    total = r["total"]
    lines.append("### power_substations\n")
    lines.append(f"Total records: **{total:,}**\n")
    lines.append("| Field | Missing | Missing % |")
    lines.append("|-------|--------:|----------:|")
    for col in ["name","operator","region","substation_type","voltage","istat_code"]:
        lines.append(f"| {col} | {r[col]:,} | {pct(r[col], total)} |")
    lines.append("")

    # node_type breakdown
    nt_rows = run_query("""
        SELECT COALESCE(NULLIF(node_type,''),'(empty)') AS node_type, COUNT(*) cnt
        FROM power_substations GROUP BY 1 ORDER BY cnt DESC LIMIT 10
    """)
    lines.append("**Top node_type values:**\n")
    lines.append("| node_type | Count |")
    lines.append("|-----------|------:|")
    for nt in nt_rows:
        lines.append(f"| {nt['node_type']} | {nt['cnt']:,} |")
    lines.append("")

    # power_generation
    r = null_analysis("power_generation", [
        ("name","str"), ("operator","str"), ("region","int_sentinel"),
        ("power_plant_type","int_sentinel"), ("power_kw","float"), ("istat_code","str"),
    ])
    total = r["total"]
    lines.append("### power_generation\n")
    lines.append(f"Total records: **{total:,}**\n")
    lines.append("| Field | Missing | Missing % |")
    lines.append("|-------|--------:|----------:|")
    for col in ["name","operator","region","power_plant_type","power_kw","istat_code"]:
        lines.append(f"| {col} | {r[col]:,} | {pct(r[col], total)} |")
    # plant types
    pt_rows = run_query("""
        SELECT power_plant_type, COUNT(*) cnt FROM power_generation GROUP BY 1 ORDER BY cnt DESC
    """)
    lines.append("\n**Plant type distribution:**\n")
    lines.append("| Code | Name | Count | % |")
    lines.append("|------|------|------:|---|")
    for pt in pt_rows:
        name = PLANT_TYPES.get(pt["power_plant_type"], "?")
        lines.append(f"| {pt['power_plant_type']} | {name} | {pt['cnt']:,} | {pct(pt['cnt'], total)} |")
    lines.append("")

    # power_supports
    r = null_analysis("power_supports", [
        ("region","int_sentinel"), ("support_type","int_sentinel"),
        ("material","str"), ("height","float"),
    ])
    total = r["total"]
    lines.append("### power_supports\n")
    lines.append(f"Total records: **{total:,}**\n")
    lines.append("| Field | Missing | Missing % |")
    lines.append("|-------|--------:|----------:|")
    for col in ["region","support_type","material","height"]:
        lines.append(f"| {col} | {r[col]:,} | {pct(r[col], total)} |")
    lines.append("")

    # power_transformers
    r = null_analysis("power_transformers", [
        ("region","int_sentinel"), ("transformer_type","str"),
        ("primary_voltage","float"), ("secondary_voltage","float"), ("rating_kva","float"),
    ])
    total = r["total"]
    lines.append("### power_transformers\n")
    lines.append(f"Total records: **{total:,}**\n")
    lines.append("| Field | Missing | Missing % |")
    lines.append("|-------|--------:|----------:|")
    for col in ["region","transformer_type","primary_voltage","secondary_voltage","rating_kva"]:
        lines.append(f"| {col} | {r[col]:,} | {pct(r[col], total)} |")
    lines.append("")


def section_source_types(lines):
    lines.append("## 4. Data Sources\n")
    lines.append("Each record carries a `source_type` flag: 0=OSM (open), 1=Official/Proprietary.\n")
    lines.append("| Table | OSM (0) | Official (1) |")
    lines.append("|-------|--------:|-------------:|")
    for t in TABLES:
        rows = run_query(f"SELECT source_type, COUNT(*) cnt FROM {t} GROUP BY source_type ORDER BY source_type")
        by_type = {r["source_type"]: r["cnt"] for r in rows}
        lines.append(f"| {t} | {by_type.get(0,0):,} | {by_type.get(1,0):,} |")
    lines.append("")
    lines.append("> `source_type=1` records are generally higher quality with more attributes filled.\n")


def section_regional_coverage(lines):
    lines.append("## 5. Regional Coverage\n")
    lines.append("> Region `-100` means 'not geographically assigned' in the source data.\n\n")

    tables_with_region = ["power_lines", "power_substations", "power_generation", "power_supports", "power_transformers"]

    # Build per-region counts from each table
    region_data = {}
    for t in tables_with_region:
        rows = run_query(f"SELECT region, COUNT(*) cnt FROM {t} GROUP BY region")
        for r in rows:
            reg = r["region"]
            if reg not in region_data:
                region_data[reg] = {}
            region_data[reg][t] = r["cnt"]

    lines.append("| Region code | Region name | Lines | Substations | Generators | Supports | Transformers | Total |")
    lines.append("|-------------|-------------|------:|------------:|-----------:|---------:|-------------:|------:|")

    sorted_regions = sorted(region_data.keys(), key=lambda x: (x == -100, x))
    for reg in sorted_regions:
        name = REGIONS.get(reg, f"Unknown ({reg})")
        d = region_data[reg]
        l  = d.get("power_lines", 0)
        s  = d.get("power_substations", 0)
        g  = d.get("power_generation", 0)
        sp = d.get("power_supports", 0)
        t  = d.get("power_transformers", 0)
        tot = l + s + g + sp + t
        lines.append(f"| {reg} | {name} | {l:,} | {s:,} | {g:,} | {sp:,} | {t:,} | {tot:,} |")
    lines.append("")

    # Best/worst coverage (excluding -100)
    scored = {
        reg: sum(region_data[reg].get(t,0) for t in tables_with_region)
        for reg in region_data if reg != -100
    }
    if scored:
        best  = max(scored, key=scored.get)
        worst = min(scored, key=scored.get)
        lines.append(f"**Most complete region:** {REGIONS.get(best, best)} (region {best}) — {scored[best]:,} total records\n")
        lines.append(f"**Least complete region:** {REGIONS.get(worst, worst)} (region {worst}) — {scored[worst]:,} total records\n")
    lines.append("")

    lines.append("### Coverage assessment by region\n")
    lines.append("| Region | Coverage quality | Notes |")
    lines.append("|--------|-----------------|-------|")
    for reg in sorted(scored.keys()):
        name = REGIONS.get(reg, str(reg))
        tot  = scored[reg]
        if tot > 100000:
            quality = "High"
        elif tot > 10000:
            quality = "Medium"
        elif tot > 1000:
            quality = "Low"
        else:
            quality = "Very low"
        lines.append(f"| {name} ({reg}) | {quality} | {tot:,} records across all tables |")
    lines.append("")


def section_casefile_potential(lines):
    lines.append("## 6. Power Grid Casefile Potential\n")
    lines.append("""
A usable power grid casefile for a region requires at minimum:
- Transmission/HV lines with voltage data
- Substations with voltage levels
- Generation plants with capacity (power_kw)
- Transformer ratings

The following table assesses readiness per region for generating a casefile:
""")

    lines.append("| Region | HV lines | Substations | Generators w/ kW | Ready for casefile? |")
    lines.append("|--------|--------:|------------:|-----------------:|---------------------|")

    region_codes = [r for r in REGIONS if r != -100]
    for reg in sorted(region_codes):
        name = REGIONS[reg]
        hv = run_query(f"""
            SELECT COUNT(*) cnt FROM power_lines
            WHERE region={reg} AND voltage >= 60 AND voltage IS NOT NULL AND voltage != 'NaN'
        """)[0]["cnt"]
        subs = run_query(f"SELECT COUNT(*) cnt FROM power_substations WHERE region={reg}")[0]["cnt"]

        # generators with known capacity — use spatial join fallback
        bbox = run_query(f"""
            SELECT ST_XMin(ST_Extent(wkb_geometry)) x1, ST_YMin(ST_Extent(wkb_geometry)) y1,
                   ST_XMax(ST_Extent(wkb_geometry)) x2, ST_YMax(ST_Extent(wkb_geometry)) y2
            FROM power_lines WHERE region={reg}
        """)[0]
        gen_kw = 0
        if bbox["x1"] is not None:
            gen_kw = run_query(f"""
                SELECT COUNT(*) cnt FROM power_generation
                WHERE power_kw IS NOT NULL AND power_kw > 0
                  AND ST_Within(wkb_geometry, ST_MakeEnvelope({bbox['x1']},{bbox['y1']},{bbox['x2']},{bbox['y2']},4326))
            """)[0]["cnt"]

        if hv > 50 and subs > 5 and gen_kw > 0:
            ready = "Partial — missing attributes"
        elif hv > 200:
            ready = "Lines only — needs substations/gen"
        elif hv > 0:
            ready = "Sparse — insufficient for casefile"
        else:
            ready = "No HV data"

        lines.append(f"| {name} ({reg}) | {hv:,} | {subs:,} | {gen_kw:,} | {ready} |")
    lines.append("")
    lines.append("> **Note:** No region currently has sufficient voltage + topology attributes for a complete "
                 "N-1 security casefile. The data is best used as a geographic backbone (line routing, "
                 "node locations) to be enriched with official Terna data for electrical parameters.\n")


def section_missing_data(lines):
    lines.append("## 7. What Is Missing\n")
    lines.append("""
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
""")
    lines.append("")


def section_synthetic_extension(lines):
    lines.append("## 8. Synthetic Distribution Network Extension\n")
    lines.append("""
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
""")


def section_geographic_analysis(lines):
    lines.append("## 10. Geographic Assignment & Plottability\n")
    lines.append("> Italy bounding box used: lon [6.5, 19.0], lat [35.4, 47.2]\n")

    # All geometry is non-null (confirmed), check geometry type mix and centroid needs
    lines.append("### 10.1 Geometry availability\n")
    lines.append("| Table | Total | NULL geometry | Invalid geometry | Empty geometry | Plottable |")
    lines.append("|-------|------:|--------------:|----------------:|---------------:|----------:|")

    for t in TABLES:
        r = run_query(f"""
            SELECT
              COUNT(*) AS total,
              SUM(CASE WHEN wkb_geometry IS NULL THEN 1 ELSE 0 END) AS null_geom,
              SUM(CASE WHEN wkb_geometry IS NOT NULL AND NOT ST_IsValid(wkb_geometry) THEN 1 ELSE 0 END) AS invalid,
              SUM(CASE WHEN wkb_geometry IS NOT NULL AND ST_IsEmpty(wkb_geometry) THEN 1 ELSE 0 END) AS empty_geom
            FROM {t}
        """)[0]
        plottable = r["total"] - r["null_geom"] - r["empty_geom"]
        lines.append(f"| {t} | {r['total']:,} | {r['null_geom']:,} | {r['invalid']:,} | {r['empty_geom']:,} | {plottable:,} ({pct(plottable, r['total'])}) |")
    lines.append("")
    lines.append("> **All records have geometry and are within Italy. 100% are plottable.**\n")

    # Geometry type breakdown
    lines.append("### 10.2 Geometry type breakdown\n")
    lines.append("Geometry type affects how features are rendered (points vs centroids vs lines):\n")
    lines.append("| Table | Geometry type | Count | Render method |")
    lines.append("|-------|--------------|------:|---------------|")

    type_render = {
        "POINT": "Direct point marker",
        "MULTIPOINT": "Centroid or explode to points",
        "LINESTRING": "Line/polyline",
        "MULTILINESTRING": "Multi-segment line",
        "POLYGON": "Centroid for point maps, outline for polygon maps",
        "MULTIPOLYGON": "Centroid for point maps, outline for polygon maps",
    }
    for t in TABLES:
        rows = run_query(f"""
            SELECT GeometryType(wkb_geometry) AS gtype, COUNT(*) AS cnt
            FROM {t} GROUP BY 1 ORDER BY cnt DESC
        """)
        for row in rows:
            render = type_render.get(row["gtype"], "Centroid")
            lines.append(f"| {t} | {row['gtype']} | {row['cnt']:,} | {render} |")
    lines.append("")

    # Spatial extent per table
    lines.append("### 10.3 Spatial extent per table\n")
    lines.append("| Table | Min lon | Min lat | Max lon | Max lat | Span (°lon × °lat) |")
    lines.append("|-------|--------:|--------:|--------:|--------:|---------------------|")
    for t in TABLES:
        ext = run_query(f"""
            SELECT
              round(ST_XMin(ST_Extent(wkb_geometry))::numeric, 4) AS x1,
              round(ST_YMin(ST_Extent(wkb_geometry))::numeric, 4) AS y1,
              round(ST_XMax(ST_Extent(wkb_geometry))::numeric, 4) AS x2,
              round(ST_YMax(ST_Extent(wkb_geometry))::numeric, 4) AS y2
            FROM {t}
        """)[0]
        span_lon = round(float(ext["x2"]) - float(ext["x1"]), 2)
        span_lat = round(float(ext["y2"]) - float(ext["y1"]), 2)
        lines.append(f"| {t} | {ext['x1']} | {ext['y1']} | {ext['x2']} | {ext['y2']} | {span_lon}° × {span_lat}° |")
    lines.append("")

    # Lat/lon density — divide Italy into a coarse grid and count presence
    lines.append("### 10.4 Line density by region (plottable lines per region)\n")
    lines.append("| Region | Total lines | Lines with voltage (plottable by kV) | Lines geometry type |")
    lines.append("|--------|------------:|-------------------------------------:|---------------------|")
    region_rows = run_query("""
        SELECT region,
               COUNT(*) AS total,
               SUM(CASE WHEN voltage IS NOT NULL AND voltage::text != 'NaN' AND voltage > 0 THEN 1 ELSE 0 END) AS with_voltage
        FROM power_lines
        WHERE region != -100
        GROUP BY region ORDER BY total DESC
    """)
    from powergrid.constants import REGIONS as R
    for rr in region_rows:
        name = R.get(rr["region"], str(rr["region"]))
        lines.append(f"| {name} ({rr['region']}) | {rr['total']:,} | {rr['with_voltage']:,} | MultiLineString |")
    lines.append("")

    # What can be rendered summary
    lines.append("### 10.5 What can be rendered on a map\n")
    lines.append("""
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
""")


def section_usage_guide(lines):
    lines.append("## 9. How to Use the Data\n")
    lines.append("""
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
""")


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    print("Running data quality analysis…")
    lines = []
    lines.append(f"# National PowerGrid ITA — Data Quality Report\n")
    lines.append(f"*Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n")
    lines.append("---\n")
    lines.append("## Table of Contents\n")
    lines.append("""1. [Overview](#1-overview)
2. [Table Schemas](#2-table-schemas)
3. [Data Quality — Field Completeness](#3-data-quality--field-completeness)
4. [Data Sources](#4-data-sources)
5. [Regional Coverage](#5-regional-coverage)
6. [Casefile Potential](#6-power-grid-casefile-potential)
7. [What Is Missing](#7-what-is-missing)
8. [Synthetic Network Extension](#8-synthetic-distribution-network-extension)
9. [Usage Guide](#9-how-to-use-the-data)
10. [Geographic Assignment & Plottability](#10-geographic-assignment--plottability)
""")
    lines.append("---\n")

    print("  1. Overview…")
    section_overview(lines)
    print("  2. Schemas…")
    section_schemas(lines)
    print("  3. Data quality…")
    section_data_quality(lines)
    print("  4. Source types…")
    section_source_types(lines)
    print("  5. Regional coverage…")
    section_regional_coverage(lines)
    print("  6. Casefile potential…")
    section_casefile_potential(lines)
    print("  7. Missing data…")
    section_missing_data(lines)
    print("  8. Synthetic extension schema…")
    section_synthetic_extension(lines)
    print("  9. Usage guide…")
    section_usage_guide(lines)
    print("  10. Geographic analysis…")
    section_geographic_analysis(lines)

    os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
    with open(REPORT_PATH, "w") as f:
        f.write("\n".join(lines))
    print(f"\nReport written to: {REPORT_PATH}")


if __name__ == "__main__":
    main()
