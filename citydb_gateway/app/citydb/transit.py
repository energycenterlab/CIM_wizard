"""Reads for the GTT transit routes: the GTFS tables in schema `cim_transit` (same database as
3DCityDB, loaded by cim-database/transit/load_gtfs.py) and the draped route curves in 3DCityDB.

Route curves: gen:GenericCityObject with gml:id `route_<shape_id>`, lineage `torino_transit_routes`,
a 3D MultiCurve in `generic_cityobject.lod1_other_geom` (EPSG:32632, 0.35 m above the relief,
clipped to the Comune di Torino; cim-database/transit/load_transit_network.py).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import shapely
from sqlalchemy import Connection, text

ROUTE_LINEAGE = "torino_transit_routes"


def read_feed_version(conn: Connection) -> str | None:
    return conn.execute(text("SELECT max(feed_version) FROM cim_transit.gtfs_feed")).scalar()


def read_routes(conn: Connection) -> dict[str, dict[str, Any]]:
    rows = conn.execute(text("""
        SELECT route_id, agency_id, short_name, long_name, mode, color, text_color
        FROM cim_transit.gtfs_routes""")).mappings()
    return {r["route_id"]: dict(r) for r in rows}


def read_network_extent(conn: Connection) -> tuple[float, float, float, float]:
    """minLon, minLat, maxLon, maxLat of every GTFS stop."""
    row = conn.execute(text("SELECT min(lon), min(lat), max(lon), max(lat) FROM cim_transit.gtfs_stops")).first()
    return tuple(float(v) for v in row)  # type: ignore[return-value]


def read_trips(conn: Connection, trip_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not trip_ids:
        return {}
    rows = conn.execute(text("""
        SELECT trip_id, route_id, shape_id, headsign, direction_id
        FROM cim_transit.gtfs_trips WHERE trip_id = ANY(:ids)"""), {"ids": trip_ids}).mappings()
    return {r["trip_id"]: dict(r) for r in rows}


def read_route_shapes(conn: Connection, route_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Every shape of each route, with its most common headsign and direction (for fixes without a trip)."""
    if not route_ids:
        return {}
    rows = conn.execute(text("""
        SELECT route_id, shape_id, mode() WITHIN GROUP (ORDER BY headsign) AS headsign,
               mode() WITHIN GROUP (ORDER BY direction_id) AS direction_id, count(*) AS trips
        FROM cim_transit.gtfs_trips WHERE route_id = ANY(:ids) AND shape_id IS NOT NULL
        GROUP BY route_id, shape_id"""), {"ids": route_ids}).mappings()
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["route_id"], []).append(dict(r))
    return out


def read_fleet(conn: Connection, vehicle_ids: list[str]) -> dict[str, dict[str, Any]]:
    """vehicles.txt joined with vehicle_categories.txt (model, length, capacity)."""
    if not vehicle_ids:
        return {}
    rows = conn.execute(text("""
        SELECT v.vehicle_id, v.label, v.vehicle_category_id AS category_id, c.name AS category,
               c.length_m, c.max_capacity AS capacity, c.vehicle_type_code
        FROM cim_transit.gtfs_vehicles v
        LEFT JOIN cim_transit.gtfs_vehicle_categories c USING (vehicle_category_id)
        WHERE v.vehicle_id = ANY(:ids)"""), {"ids": vehicle_ids}).mappings()
    return {r["vehicle_id"]: dict(r) for r in rows}


def _coords(wkb: bytes | memoryview | None) -> list[np.ndarray]:
    if wkb is None:
        return []
    g = shapely.from_wkb(bytes(wkb))
    return [shapely.get_coordinates(p, include_z=True) for p in getattr(g, "geoms", [g]) if not p.is_empty]


def read_shapes(conn: Connection, shape_ids: list[str]) -> dict[str, dict[str, Any]]:
    """GTFS shape (WGS84 lon/lat) and its draped route curve parts (lon, lat, z), if modelled."""
    if not shape_ids:
        return {}
    rows = conn.execute(text("""
        SELECT s.shape_id, ST_AsBinary(s.geom_wgs84) AS shape,
               (SELECT ST_AsBinary(ST_Transform(g.lod1_other_geom, 4326))
                  FROM cityobject c JOIN generic_cityobject g ON g.id = c.id
                 WHERE c.gmlid = 'route_' || s.shape_id AND c.lineage = :lineage LIMIT 1) AS curve
        FROM cim_transit.gtfs_shapes s WHERE s.shape_id = ANY(:ids)"""),
        {"ids": shape_ids, "lineage": ROUTE_LINEAGE}).mappings()
    out = {}
    for r in rows:
        line = shapely.get_coordinates(shapely.from_wkb(bytes(r["shape"])))
        out[r["shape_id"]] = {"lonlat": line, "curves": _coords(r["curve"])}
    return out


def nearest_route_height(conn: Connection, lon: float, lat: float) -> float | None:
    """Height of the route-curve vertex nearest to a point (any route): a fallback where a vehicle
    or shape is outside every modelled route."""
    return conn.execute(text("""
        WITH p AS (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), 32632) AS g)
        SELECT (SELECT ST_Z(dp.geom) FROM ST_DumpPoints(n.geom) dp ORDER BY dp.geom <-> p.g LIMIT 1)
        FROM p, LATERAL (
            SELECT g.lod1_other_geom AS geom FROM generic_cityobject g
            JOIN cityobject c ON c.id = g.id AND c.lineage = :lineage
            ORDER BY g.lod1_other_geom <-> p.g LIMIT 1) n"""),
        {"lon": lon, "lat": lat, "lineage": ROUTE_LINEAGE}).scalar()
