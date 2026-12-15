"""Database-level facts: 3DCityDB version, SRS, registered ADEs, object counts, extent.

Measured on 2026-11-18 against citydb-v4-4.4.0 (port 65432): version 4.4.0,
database_srs 32632, one ADE "Energy ADE" 3.0 beta 7 (prefix ng3), and the
objectclass count query takes about 0.5 s over 4.0 M city objects.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Connection, text

BUILDING_CLASS_ID = 26


def read_version(conn: Connection) -> dict[str, Any]:
    row = conn.execute(text("SELECT version FROM citydb_pkg.citydb_version()")).one()
    postgis = conn.execute(text("SELECT postgis_lib_version()")).scalar_one()
    postgres = conn.execute(text("SHOW server_version")).scalar_one()
    return {"citydb": row.version, "postgis": postgis, "postgres": postgres}


def read_srs(conn: Connection) -> dict[str, Any]:
    row = conn.execute(text("SELECT srid, gml_srs_name FROM database_srs")).one()
    return {"srid": row.srid, "gml_srs_name": row.gml_srs_name}


def read_ades(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text("SELECT adeid, name, description, version, db_prefix FROM ade ORDER BY id")
    ).mappings()
    return [dict(row) for row in rows]


def read_object_counts(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        text(
            """
            SELECT o.id AS objectclass_id, o.classname, counted.count
            FROM (SELECT objectclass_id, count(*) AS count FROM cityobject GROUP BY objectclass_id) AS counted
            JOIN objectclass o ON o.id = counted.objectclass_id
            ORDER BY counted.count DESC
            """
        )
    ).mappings()
    return [dict(row) for row in rows]


def read_building_extent_4326(conn: Connection, srid: int) -> dict[str, Any] | None:
    """Bounding box of all building envelopes, as a GeoJSON polygon in EPSG:4326."""
    raw = conn.execute(
        text(
            """
            SELECT ST_AsGeoJSON(ST_Transform(ST_SetSRID(ST_Extent(envelope)::geometry, :srid), 4326), 7)
            FROM cityobject
            WHERE objectclass_id = :building_class
            """
        ),
        {"srid": srid, "building_class": BUILDING_CLASS_ID},
    ).scalar_one()
    if raw is None:
        return None
    return json.loads(raw)


def read_meta(conn: Connection) -> dict[str, Any]:
    srs = read_srs(conn)
    counts = read_object_counts(conn)
    building_count = next(
        (row["count"] for row in counts if row["objectclass_id"] == BUILDING_CLASS_ID), 0
    )
    from app.citydb.buildings import read_citymodels

    return {
        "version": read_version(conn),
        "citymodels": read_citymodels(conn),
        "srs": srs,
        "ades": read_ades(conn),
        "building_count": building_count,
        "object_counts": counts,
        "building_extent_4326": read_building_extent_4326(conn, srs["srid"]),
    }
