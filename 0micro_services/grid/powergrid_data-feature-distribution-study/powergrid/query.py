"""
Ready-to-use query helpers for common power grid data access patterns.
All functions return pandas DataFrames or GeoDataFrames unless noted.
"""
from .db import run_df, run_gdf, run_query
from .constants import REGIONS


# ── Region helpers ─────────────────────────────────────────────────────────────

def list_regions_with_data():
    """Return a DataFrame summarising record counts per region across all tables."""
    sql = """
        SELECT r.region_code, r.region_name,
               COALESCE(l.cnt,0)  AS lines,
               COALESCE(s.cnt,0)  AS substations,
               COALESCE(g.cnt,0)  AS generators,
               COALESCE(sp.cnt,0) AS supports,
               COALESCE(t.cnt,0)  AS transformers
        FROM (VALUES {region_vals}) AS r(region_code, region_name)
        LEFT JOIN (SELECT region, COUNT(*) cnt FROM power_lines  GROUP BY region) l  ON l.region  = r.region_code
        LEFT JOIN (SELECT region, COUNT(*) cnt FROM power_substations GROUP BY region) s ON s.region = r.region_code
        LEFT JOIN (SELECT region, COUNT(*) cnt FROM power_generation  GROUP BY region) g ON g.region = r.region_code
        LEFT JOIN (SELECT region, COUNT(*) cnt FROM power_supports    GROUP BY region) sp ON sp.region = r.region_code
        LEFT JOIN (SELECT region, COUNT(*) cnt FROM power_transformers GROUP BY region) t  ON t.region = r.region_code
        ORDER BY r.region_code
    """
    region_vals = ", ".join(f"({k}, $${v}$$)" for k, v in REGIONS.items())
    return run_df(sql.format(region_vals=region_vals))


def get_region_bbox(region_code):
    """Return (min_lon, min_lat, max_lon, max_lat) for a given region code."""
    sql = """
        SELECT ST_XMin(ext) as min_lon, ST_YMin(ext) as min_lat,
               ST_XMax(ext) as max_lon, ST_YMax(ext) as max_lat
        FROM (
            SELECT ST_Extent(wkb_geometry) ext FROM power_lines WHERE region = %(region)s
        ) sub
    """
    rows = run_query(sql, {"region": region_code})
    if rows and rows[0]["min_lon"] is not None:
        return rows[0]
    return None


# ── Spatial / bounding-box queries ─────────────────────────────────────────────

def get_lines_in_bbox(min_lon, min_lat, max_lon, max_lat, region=None, source_type=None):
    """Fetch power lines within a bounding box as a GeoDataFrame."""
    where = ["ST_Intersects(wkb_geometry, ST_MakeEnvelope(%(x1)s,%(y1)s,%(x2)s,%(y2)s,4326))"]
    params = {"x1": min_lon, "y1": min_lat, "x2": max_lon, "y2": max_lat}
    if region is not None:
        where.append("region = %(region)s")
        params["region"] = region
    if source_type is not None:
        where.append("source_type = %(st)s")
        params["st"] = source_type
    sql = f"SELECT * FROM power_lines WHERE {' AND '.join(where)}"
    return run_gdf(sql, params=params)


def get_substations_in_bbox(min_lon, min_lat, max_lon, max_lat):
    """Fetch substations within a bounding box as a GeoDataFrame."""
    sql = """
        SELECT * FROM power_substations
        WHERE ST_Within(wkb_geometry, ST_MakeEnvelope(%(x1)s,%(y1)s,%(x2)s,%(y2)s,4326))
    """
    return run_gdf(sql, params={"x1": min_lon, "y1": min_lat, "x2": max_lon, "y2": max_lat})


def get_generation_in_bbox(min_lon, min_lat, max_lon, max_lat):
    """Fetch generation plants within a bounding box as a GeoDataFrame."""
    sql = """
        SELECT * FROM power_generation
        WHERE ST_Within(wkb_geometry, ST_MakeEnvelope(%(x1)s,%(y1)s,%(x2)s,%(y2)s,4326))
    """
    return run_gdf(sql, params={"x1": min_lon, "y1": min_lat, "x2": max_lon, "y2": max_lat})


def get_components_for_region(region_code):
    """
    Return a dict of GeoDataFrames for all components in a region.
    Uses region column where available, falls back to spatial overlap with
    the bounding box of that region's power_lines.
    """
    bbox = get_region_bbox(region_code)
    if bbox is None:
        raise ValueError(f"No lines found for region code {region_code}")

    x1, y1, x2, y2 = bbox["min_lon"], bbox["min_lat"], bbox["max_lon"], bbox["max_lat"]
    envelope = f"ST_MakeEnvelope({x1},{y1},{x2},{y2},4326)"

    result = {}

    result["lines"] = run_gdf(
        f"SELECT * FROM power_lines WHERE region = {region_code}"
    )
    result["substations"] = run_gdf(
        f"SELECT * FROM power_substations WHERE ST_Within(wkb_geometry, {envelope})"
    )
    result["generation"] = run_gdf(
        f"SELECT * FROM power_generation WHERE ST_Within(wkb_geometry, {envelope})"
    )
    result["supports"] = run_gdf(
        f"SELECT * FROM power_supports WHERE ST_Within(wkb_geometry, {envelope})"
    )
    result["transformers"] = run_gdf(
        f"SELECT * FROM power_transformers WHERE ST_Within(wkb_geometry, {envelope})"
    )
    return result


# ── Attribute filters ──────────────────────────────────────────────────────────

def get_hv_lines(min_voltage_kv=100, region=None):
    """Fetch high-voltage transmission lines (voltage >= min_voltage_kv)."""
    where = ["voltage >= %(v)s"]
    params = {"v": min_voltage_kv}
    if region is not None:
        where.append("region = %(r)s")
        params["r"] = region
    sql = f"SELECT * FROM power_lines WHERE {' AND '.join(where)}"
    return run_gdf(sql, params=params)


def get_substations_by_type(node_type=None, substation_type=None, region=None):
    """Fetch substations filtered by type or region."""
    where, params = [], {}
    if node_type:
        where.append("node_type ILIKE %(nt)s")
        params["nt"] = f"%{node_type}%"
    if substation_type is not None:
        where.append("substation_type = %(st)s")
        params["st"] = substation_type
    if region is not None:
        where.append("region = %(r)s")
        params["r"] = region
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return run_gdf(f"SELECT * FROM power_substations {clause}", params=params)


def get_generation_by_type(plant_type=None, min_power_kw=None, region=None):
    """Fetch generation plants by type or minimum capacity."""
    where, params = [], {}
    if plant_type is not None:
        where.append("power_plant_type = %(pt)s")
        params["pt"] = plant_type
    if min_power_kw is not None:
        where.append("power_kw >= %(p)s")
        params["p"] = min_power_kw
    if region is not None:
        where.append("region = %(r)s")
        params["r"] = region
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    return run_gdf(f"SELECT * FROM power_generation {clause}", params=params)


# ── CRUD helpers ───────────────────────────────────────────────────────────────

def update_record(table, record_id, fields: dict):
    """
    Update a single record by id.
    fields: dict of column_name -> new_value
    Returns number of rows affected.
    """
    allowed_tables = {"power_lines", "power_substations", "power_generation",
                      "power_supports", "power_transformers",
                      "synthetic_distribution_lines", "synthetic_distribution_nodes",
                      "synthetic_distribution_loads"}
    if table not in allowed_tables:
        raise ValueError(f"Unknown table: {table}")
    set_clause = ", ".join(f"{k} = %({k})s" for k in fields)
    params = {"id": record_id, **fields}
    sql = f"UPDATE {table} SET {set_clause} WHERE id = %(id)s"
    return run_query(sql, params, fetch=False)


def delete_record(table, record_id):
    """Delete a single record by id. Returns rows affected."""
    allowed_tables = {"power_lines", "power_substations", "power_generation",
                      "power_supports", "power_transformers",
                      "synthetic_distribution_lines", "synthetic_distribution_nodes",
                      "synthetic_distribution_loads"}
    if table not in allowed_tables:
        raise ValueError(f"Unknown table: {table}")
    return run_query(f"DELETE FROM {table} WHERE id = %(id)s", {"id": record_id}, fetch=False)


def get_by_id(table, record_id):
    """Fetch a single record as a dict."""
    rows = run_query(f"SELECT * FROM {table} WHERE id = %(id)s", {"id": record_id})
    return rows[0] if rows else None


# ── Synthetic network helpers ───────────────────────────────────────────────────

def get_synthetic_lines(area_id=None):
    """Fetch synthetic distribution lines, optionally filtered by area_id."""
    if area_id:
        return run_gdf("SELECT * FROM synthetic_distribution_lines WHERE area_id = %(a)s",
                       params={"a": area_id})
    return run_gdf("SELECT * FROM synthetic_distribution_lines")


def get_synthetic_nodes(area_id=None):
    if area_id:
        return run_gdf("SELECT * FROM synthetic_distribution_nodes WHERE area_id = %(a)s",
                       params={"a": area_id})
    return run_gdf("SELECT * FROM synthetic_distribution_nodes")
