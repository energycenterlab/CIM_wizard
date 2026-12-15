"""Boundary surfaces and openings of buildings, with their polygons.

Torino layout (measured 2026-11-18, port 65432): every building surface is a
thematic_surface (roof 33, wall 34, ground 35, outer ceiling 60, outer floor
61) whose lod2/lod3 multi-surface root points into surface_geometry; 466 walls
carry both LoD2 and LoD3. Windows (38) are LoD3 openings linked to walls via
opening_to_them_surface. No polygon has is_reverse = 1; 470 polygons are
xlink copies that repeat another polygon's gml:id.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import shapely
from shapely.geometry import Polygon
from sqlalchemy import Connection, bindparam, text

SURFACE_ELEMENT = {
    30: "CeilingSurface",
    31: "InteriorWallSurface",
    32: "FloorSurface",
    33: "RoofSurface",
    34: "WallSurface",
    35: "GroundSurface",
    36: "ClosureSurface",
    60: "OuterCeilingSurface",
    61: "OuterFloorSurface",
}
OPENING_ELEMENT = {38: "Window", 39: "Door"}


@dataclass(frozen=True)
class GmlPolygon:
    """One surface_geometry polygon. `gmlid` is the stored gml:id, if any."""

    id: int
    gmlid: str | None
    polygon: Polygon


@dataclass(frozen=True)
class BoundarySurface:
    id: int
    gmlid: str | None
    building_id: int
    objectclass_id: int
    lod: int
    polygons: tuple[GmlPolygon, ...]

    @property
    def element(self) -> str:
        return SURFACE_ELEMENT.get(self.objectclass_id, "WallSurface")


@dataclass(frozen=True)
class BuildingOpening:
    id: int
    gmlid: str | None
    building_id: int
    surface_id: int
    objectclass_id: int
    lod: int
    polygons: tuple[GmlPolygon, ...]

    @property
    def element(self) -> str:
        return OPENING_ELEMENT.get(self.objectclass_id, "Window")


_SURFACES_SQL = """
    SELECT l.building_id, l.owner_id, sco.gmlid AS owner_gmlid, l.objectclass_id, l.lod,
           sg.id AS polygon_id, sg.gmlid AS polygon_gmlid, ST_AsBinary({geometry}) AS wkb
    FROM (
        SELECT ts.building_id, ts.id AS owner_id, ts.objectclass_id, 2 AS lod, ts.lod2_multi_surface_id AS root_id
        FROM thematic_surface ts WHERE ts.building_id IN :ids AND ts.lod2_multi_surface_id IS NOT NULL
        UNION ALL
        SELECT ts.building_id, ts.id, ts.objectclass_id, 3, ts.lod3_multi_surface_id
        FROM thematic_surface ts WHERE ts.building_id IN :ids AND ts.lod3_multi_surface_id IS NOT NULL
        UNION ALL
        SELECT ts.building_id, ts.id, ts.objectclass_id, 4, ts.lod4_multi_surface_id
        FROM thematic_surface ts WHERE ts.building_id IN :ids AND ts.lod4_multi_surface_id IS NOT NULL
    ) AS l
    JOIN cityobject sco ON sco.id = l.owner_id
    JOIN surface_geometry sg ON sg.root_id = l.root_id AND sg.geometry IS NOT NULL
    ORDER BY l.building_id, l.owner_id, l.lod, sg.id
"""
# One branch per LoD instead of a LATERAL VALUES list: with VALUES the planner overestimated
# the roots ~100x and hash-joined a sequential scan of all of surface_geometry (6 s for 199
# buildings, measured 2026-12-02); the UNION ALL uses the root_id index.

_OPENINGS_SQL = """
    SELECT l.building_id, l.surface_id, l.owner_id, oco.gmlid AS owner_gmlid, l.objectclass_id, l.lod,
           sg.id AS polygon_id, sg.gmlid AS polygon_gmlid, ST_AsBinary({geometry}) AS wkb
    FROM (
        SELECT ts.building_id, ots.thematic_surface_id AS surface_id, o.id AS owner_id, o.objectclass_id,
               3 AS lod, o.lod3_multi_surface_id AS root_id
        FROM thematic_surface ts
        JOIN opening_to_them_surface ots ON ots.thematic_surface_id = ts.id
        JOIN opening o ON o.id = ots.opening_id
        WHERE ts.building_id IN :ids AND o.lod3_multi_surface_id IS NOT NULL
        UNION ALL
        SELECT ts.building_id, ots.thematic_surface_id, o.id, o.objectclass_id, 4, o.lod4_multi_surface_id
        FROM thematic_surface ts
        JOIN opening_to_them_surface ots ON ots.thematic_surface_id = ts.id
        JOIN opening o ON o.id = ots.opening_id
        WHERE ts.building_id IN :ids AND o.lod4_multi_surface_id IS NOT NULL
    ) AS l
    JOIN cityobject oco ON oco.id = l.owner_id
    JOIN surface_geometry sg ON sg.root_id = l.root_id AND sg.geometry IS NOT NULL
    ORDER BY l.building_id, l.surface_id, l.owner_id, l.lod, sg.id
"""


def _geometry_expression(target_srid: int | None) -> str:
    if target_srid is None:
        return "sg.geometry"
    return "ST_Transform(sg.geometry, CAST(:target_srid AS integer))"


def _fetch(conn: Connection, template: str, building_ids: Sequence[int], target_srid: int | None):
    sql = text(template.format(geometry=_geometry_expression(target_srid)))
    sql = sql.bindparams(bindparam("ids", expanding=True))
    params: dict[str, object] = {"ids": list(building_ids)}
    if target_srid is not None:
        params["target_srid"] = target_srid
    return conn.execute(sql, params).fetchall()


def _polygons_from_rows(rows: list) -> tuple[GmlPolygon, ...]:
    geometries = shapely.from_wkb([bytes(row.wkb) for row in rows])
    return tuple(
        GmlPolygon(id=row.polygon_id, gmlid=row.polygon_gmlid, polygon=geometry)
        for row, geometry in zip(rows, geometries)
    )


def _group_rows(rows: list, key_fields: tuple[str, ...]) -> list[list]:
    groups: list[list] = []
    current_key: tuple | None = None
    for row in rows:
        key = tuple(getattr(row, field) for field in key_fields)
        if key != current_key:
            groups.append([])
            current_key = key
        groups[-1].append(row)
    return groups


def read_surfaces(
    conn: Connection, building_ids: Sequence[int], target_srid: int | None = None
) -> list[BoundarySurface]:
    """One BoundarySurface per (thematic surface, LoD). Coordinates in the storage SRS unless
    `target_srid` is given."""
    if not building_ids:
        return []
    rows = _fetch(conn, _SURFACES_SQL, building_ids, target_srid)
    surfaces = []
    for group in _group_rows(rows, ("owner_id", "lod")):
        first = group[0]
        surfaces.append(
            BoundarySurface(
                id=first.owner_id,
                gmlid=first.owner_gmlid,
                building_id=first.building_id,
                objectclass_id=first.objectclass_id,
                lod=first.lod,
                polygons=_polygons_from_rows(group),
            )
        )
    return surfaces


def read_openings(
    conn: Connection, building_ids: Sequence[int], target_srid: int | None = None
) -> list[BuildingOpening]:
    """One BuildingOpening per (opening, host surface, LoD)."""
    if not building_ids:
        return []
    rows = _fetch(conn, _OPENINGS_SQL, building_ids, target_srid)
    openings = []
    for group in _group_rows(rows, ("owner_id", "surface_id", "lod")):
        first = group[0]
        openings.append(
            BuildingOpening(
                id=first.owner_id,
                gmlid=first.owner_gmlid,
                building_id=first.building_id,
                surface_id=first.surface_id,
                objectclass_id=first.objectclass_id,
                lod=first.lod,
                polygons=_polygons_from_rows(group),
            )
        )
    return openings
