"""Building selection and building-level attributes from the 3DCityDB 4.x tables.

Measured on 2026-11-18 (port 65432): 52,003 Building rows (objectclass 26), no
BuildingParts. `cityobject_envelope_spx` is a 2D GiST index, so the bbox filter
uses `&&` on `cityobject.envelope`. `year_of_construction` is filled for 1,759
buildings only; missing values stay null.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, bindparam, text

BUILDING_CLASS_IDS = (25, 26)  # BuildingPart, Building

GENERIC_DATATYPES = {
    1: "string",
    2: "integer",
    3: "real",
    4: "uri",
    5: "date",
    6: "measure",
    7: "set",
    8: "blob",
    9: "geometry",
    10: "geometry",
}


@dataclass(frozen=True)
class BuildingSelection:
    """Which buildings a request asks for. All filters are optional and combine with AND."""

    gmlids: tuple[str, ...] | None = None
    bbox_4326: tuple[float, float, float, float] | None = None
    function: str | None = None
    citymodel: str | None = None  # gml:id of a CityModel (citymodel + cityobject_member)
    matches_nothing: bool = False  # e.g. a bbox entirely outside the storage CRS's area of use


_SELECT_IDS_SQL = """
    SELECT c.id
    FROM cityobject c
    JOIN building b ON b.id = c.id
    WHERE c.objectclass_id IN (25, 26)
      AND (CAST(:no_gmlids AS boolean) OR c.gmlid = ANY(:gmlids))
      AND (CAST(:function AS text) IS NULL OR b.function = :function)
      AND (CAST(:citymodel AS text) IS NULL OR EXISTS (
            SELECT 1 FROM cityobject_member m JOIN citymodel cm ON cm.id = m.citymodel_id
            WHERE m.cityobject_id = c.id AND cm.gmlid = :citymodel))
      AND (CAST(:minx AS float8) IS NULL OR c.envelope && ST_Transform(
            ST_Segmentize(ST_MakeEnvelope(:minx, :miny, :maxx, :maxy, 4326), 0.01), :srid))
"""
# psycopg2 binds parameters client-side, so the planner sees literals and folds the
# `IS NULL OR` guards; EXPLAIN (2026-11-18) shows cityobject_envelope_spx for bbox and
# cityobject_inx for gmlid selections.


def _selection_params(selection: BuildingSelection, srid: int) -> dict[str, Any]:
    bbox = selection.bbox_4326 or (None, None, None, None)
    gmlids = list(selection.gmlids) if selection.gmlids else [""]
    return {
        "no_gmlids": not selection.gmlids,
        "gmlids": gmlids,
        "function": selection.function,
        "citymodel": selection.citymodel,
        "minx": bbox[0],
        "miny": bbox[1],
        "maxx": bbox[2],
        "maxy": bbox[3],
        "srid": srid,
    }


def select_building_ids(
    conn: Connection, selection: BuildingSelection, srid: int, limit: int, offset: int = 0
) -> list[int]:
    if selection.matches_nothing:
        return []
    sql = text(_SELECT_IDS_SQL + " ORDER BY c.id LIMIT :limit OFFSET :offset")
    params = _selection_params(selection, srid) | {"limit": limit, "offset": offset}
    return [row.id for row in conn.execute(sql, params)]


def matched_gmlids(conn: Connection, selection: BuildingSelection, srid: int) -> set[str]:
    """gml:ids of every building the selection matches (use only with a gmlid list)."""
    if selection.matches_nothing:
        return set()
    sql = text(_SELECT_IDS_SQL.replace("SELECT c.id", "SELECT c.gmlid", 1))
    return {row.gmlid for row in conn.execute(sql, _selection_params(selection, srid))}


def count_buildings(conn: Connection, selection: BuildingSelection, srid: int) -> int:
    if selection.matches_nothing:
        return 0
    sql = text(f"SELECT count(*) FROM ({_SELECT_IDS_SQL}) AS selected")
    return conn.execute(sql, _selection_params(selection, srid)).scalar_one()


def read_citymodels(conn: Connection) -> list[dict[str, Any]]:
    """The CityModels stored in 3DCityDB, with how many buildings each holds."""
    sql = text(
        """
        SELECT cm.gmlid, cm.name, cm.description, cm.lineage,
               (SELECT count(*) FROM cityobject_member m JOIN cityobject c ON c.id = m.cityobject_id
                WHERE m.citymodel_id = cm.id AND c.objectclass_id IN (25, 26)) AS buildings
        FROM citymodel cm ORDER BY cm.id
        """
    )
    return [dict(row) for row in conn.execute(sql).mappings()]


def citymodel_exists(conn: Connection, gmlid: str) -> bool:
    return conn.execute(text("SELECT 1 FROM citymodel WHERE gmlid = :gmlid LIMIT 1"), {"gmlid": gmlid}).first() is not None


def find_building_id(conn: Connection, gmlid: str) -> int | None:
    sql = text(
        "SELECT c.id FROM cityobject c JOIN building b ON b.id = c.id "
        "WHERE c.gmlid = :gmlid AND c.objectclass_id IN (25, 26) LIMIT 1"
    )
    return conn.execute(sql, {"gmlid": gmlid}).scalar_one_or_none()


def read_buildings(conn: Connection, building_ids: Sequence[int]) -> list[dict[str, Any]]:
    """Core attributes, in the order of `building_ids`."""
    if not building_ids:
        return []
    sql = text(
        """
        SELECT c.id, c.gmlid, c.objectclass_id, c.name, c.description, c.lineage,
               c.creation_date, c.last_modification_date,
               b.class, b.function, b.usage, b.year_of_construction, b.year_of_demolition,
               b.roof_type, b.measured_height, b.measured_height_unit,
               b.storeys_above_ground, b.storeys_below_ground,
               b.building_parent_id, b.building_root_id
        FROM cityobject c
        JOIN building b ON b.id = c.id
        WHERE c.id IN :ids
        """
    ).bindparams(bindparam("ids", expanding=True))
    rows = {row["id"]: dict(row) for row in conn.execute(sql, {"ids": list(building_ids)}).mappings()}
    return [rows[building_id] for building_id in building_ids if building_id in rows]


def read_footprints_4326(conn: Connection, building_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """Union of each building's GroundSurface polygons, 2D, as GeoJSON in EPSG:4326.

    A building without a GroundSurface gets no entry (its feature geometry is null).
    """
    if not building_ids:
        return {}
    sql = text(
        """
        SELECT building_id, ST_AsGeoJSON(footprint, 7) AS geojson
        FROM (
            SELECT ts.building_id,
                   ST_ForcePolygonCCW(ST_CollectionExtract(ST_Transform(
                       ST_Union(ST_MakeValid(ST_Force2D(sg.geometry))), 4326), 3)) AS footprint
            FROM thematic_surface ts
            JOIN surface_geometry sg
              ON sg.root_id = COALESCE(ts.lod2_multi_surface_id, ts.lod3_multi_surface_id, ts.lod4_multi_surface_id)
             AND sg.geometry IS NOT NULL
            WHERE ts.building_id IN :ids AND ts.objectclass_id = 35
            GROUP BY ts.building_id
        ) AS unioned
        WHERE NOT ST_IsEmpty(footprint)
        """
    ).bindparams(bindparam("ids", expanding=True))
    rows = conn.execute(sql, {"ids": list(building_ids)})
    return {row.building_id: json.loads(row.geojson) for row in rows if row.geojson}


def _generic_value(row: Any) -> Any:
    datatype = GENERIC_DATATYPES.get(row.datatype, "string")
    if datatype == "integer":
        return row.intval
    if datatype in ("real", "measure"):
        return row.realval
    if datatype == "uri":
        return row.urival
    if datatype == "date":
        return row.dateval.isoformat() if row.dateval else None
    return row.strval


def read_generic_attributes(
    conn: Connection, cityobject_ids: Sequence[int]
) -> dict[int, list[dict[str, Any]]]:
    """Flat (non-set) generic attributes per city object."""
    if not cityobject_ids:
        return {}
    sql = text(
        """
        SELECT cityobject_id, attrname, datatype, strval, intval, realval, urival, dateval, unit
        FROM cityobject_genericattrib
        WHERE cityobject_id IN :ids AND parent_genattrib_id IS NULL AND datatype <> 7
        ORDER BY cityobject_id, id
        """
    ).bindparams(bindparam("ids", expanding=True))
    attributes: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in conn.execute(sql, {"ids": list(cityobject_ids)}):
        attributes[row.cityobject_id].append(
            {
                "name": row.attrname,
                "type": GENERIC_DATATYPES.get(row.datatype, "string"),
                "value": _generic_value(row),
                "unit": row.unit,
            }
        )
    return dict(attributes)


def read_envelope_3d(conn: Connection, cityobject_ids: Sequence[int]) -> tuple[float, ...] | None:
    """(minx, miny, minz, maxx, maxy, maxz) of the selected envelopes in the storage SRS."""
    if not cityobject_ids:
        return None
    sql = text(
        """
        SELECT ST_XMin(e) AS minx, ST_YMin(e) AS miny, ST_ZMin(e) AS minz,
               ST_XMax(e) AS maxx, ST_YMax(e) AS maxy, ST_ZMax(e) AS maxz
        FROM (SELECT ST_3DExtent(envelope) AS e FROM cityobject WHERE id IN :ids) AS extent
        """
    ).bindparams(bindparam("ids", expanding=True))
    row = conn.execute(sql, {"ids": list(cityobject_ids)}).one()
    if row.minx is None:
        return None
    return (row.minx, row.miny, row.minz, row.maxx, row.maxy, row.maxz)


def read_addresses(conn: Connection, building_ids: Sequence[int]) -> dict[int, list[dict[str, Any]]]:
    if not building_ids:
        return {}
    sql = text(
        """
        SELECT ab.building_id, a.gmlid, a.street, a.house_number, a.po_box, a.zip_code,
               a.city, a.state, a.country
        FROM address_to_building ab
        JOIN address a ON a.id = ab.address_id
        WHERE ab.building_id IN :ids
        ORDER BY ab.building_id, a.id
        """
    ).bindparams(bindparam("ids", expanding=True))
    addresses: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in conn.execute(sql, {"ids": list(building_ids)}).mappings():
        record = dict(row)
        addresses[record.pop("building_id")].append(record)
    return dict(addresses)
