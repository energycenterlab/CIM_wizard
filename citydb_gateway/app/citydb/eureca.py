"""Rows the EuReCa contract is built from: thermal zones, their boundary surfaces, constructions.

Torino layout (measured 2026-12-01, port 65432): each building has 1+ `ng3_building_partition`
rows of class ThermalZone (11081), 56,282 for 52,003 buildings. A zone's thermal boundaries are
`thematic_surface` rows named `<surface>_<zone>_tz` (no building_id), linked through
`ng3_them_surf_to_thermal_zone`, with LoD2 polygons and `ng3_thematic_surface` values (total
area, WWR as open_to_surf_ratio, is_adiabatic for party walls). A surface's construction is
`ng3_cityobject.layered_construction_id`; Torino has 76 of them with a U-value and no layers,
and ground floors have none. `ng3_layer`, `ng3_material` and `ng3_device` are empty.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import shapely
from shapely.geometry import Polygon
from sqlalchemy import Connection, bindparam, text


@dataclass(frozen=True)
class ZoneSurface:
    id: int
    gmlid: str
    objectclass_id: int
    total_area: float | None
    open_ratio: float | None
    adiabatic: bool
    construction_id: int | None
    polygons: tuple[Polygon, ...]


@dataclass
class Zone:
    id: int
    gmlid: str
    building_id: int
    units: int | None
    solid_polygons: tuple[Polygon, ...] = ()
    surfaces: list[ZoneSurface] = field(default_factory=list)


@dataclass(frozen=True)
class ConstructionLayer:
    thickness: float | None
    thickness_uom: str | None
    material_gmlid: str | None
    class_id: int | None
    conductivity: float | None
    conductivity_uom: str | None
    density: float | None
    density_uom: str | None
    specific_heat: float | None
    specific_heat_uom: str | None
    r_value: float | None
    r_value_uom: str | None


@dataclass(frozen=True)
class Construction:
    id: int
    gmlid: str | None
    u_value: float | None
    u_value_uom: str | None
    layers: tuple[ConstructionLayer, ...] = ()


def _floats(value: Any) -> float | None:
    return None if value is None else float(value)


def read_building_weights(conn: Connection, building_ids: Sequence[int]) -> dict[int, str | None]:
    """`ng3_building.constr_weight` (the Energy ADE's `bdgConstructionWeight`) per building."""
    if not building_ids:
        return {}
    sql = text("SELECT id, constr_weight FROM ng3_building WHERE id IN :ids").bindparams(
        bindparam("ids", expanding=True)
    )
    return {row.id: row.constr_weight for row in conn.execute(sql, {"ids": list(building_ids)})}


def _polygons(rows: list) -> dict[int, list[Polygon]]:
    geometries = shapely.from_wkb([bytes(row.wkb) for row in rows])
    grouped: dict[int, list[Polygon]] = defaultdict(list)
    for row, geometry in zip(rows, geometries):
        if geometry.geom_type == "Polygon" and not geometry.is_empty:
            grouped[row.root_id].append(geometry)
    return grouped


def read_zones(conn: Connection, building_ids: Sequence[int]) -> dict[int, list[Zone]]:
    """Thermal zones with their boundary surfaces and solid, per building id, in storage SRS."""
    if not building_ids:
        return {}
    zone_sql = text(
        """
        SELECT bp.id, c.gmlid, bp.building_id, bp.num_of_building_units AS units,
               COALESCE(bp.lod2_solid_id, bp.lod3_solid_id, bp.lod1_solid_id) AS solid_id
        FROM ng3_building_partition bp
        JOIN cityobject c ON c.id = bp.id
        WHERE bp.objectclass_id = 11081 AND bp.building_id IN :ids
        ORDER BY bp.building_id, bp.id
        """
    ).bindparams(bindparam("ids", expanding=True))
    zone_rows = conn.execute(zone_sql, {"ids": list(building_ids)}).fetchall()
    if not zone_rows:
        return {}
    zones = {
        row.id: Zone(id=row.id, gmlid=row.gmlid, building_id=row.building_id, units=row.units)
        for row in zone_rows
    }

    zone_ids = list(zones)
    solid_ids = [row.solid_id for row in zone_rows if row.solid_id is not None]
    if solid_ids:
        solid_sql = text(
            "SELECT sg.root_id, ST_AsBinary(sg.geometry) AS wkb FROM surface_geometry sg "
            "WHERE sg.root_id IN :roots AND sg.geometry IS NOT NULL ORDER BY sg.id"
        ).bindparams(bindparam("roots", expanding=True))
        solids = _polygons(conn.execute(solid_sql, {"roots": solid_ids}).fetchall())
        for row in zone_rows:
            zones[row.id].solid_polygons = tuple(solids.get(row.solid_id, ()))

    surface_sql = text(
        """
        SELECT z.thermal_zone_id, ts.id, c.gmlid, ts.objectclass_id,
               ng.total_surf_area, ng.open_to_surf_ratio, ng.is_adiabatic,
               nco.layered_construction_id,
               COALESCE(ts.lod2_multi_surface_id, ts.lod3_multi_surface_id) AS root_id
        FROM ng3_them_surf_to_thermal_zone z
        JOIN thematic_surface ts ON ts.id = z.thematic_surface_id
        JOIN cityobject c ON c.id = ts.id
        LEFT JOIN ng3_thematic_surface ng ON ng.id = ts.id
        LEFT JOIN ng3_cityobject nco ON nco.id = ts.id
        WHERE z.thermal_zone_id IN :zones
        ORDER BY z.thermal_zone_id, ts.id
        """
    ).bindparams(bindparam("zones", expanding=True))
    surface_rows = conn.execute(surface_sql, {"zones": zone_ids}).fetchall()
    roots = [row.root_id for row in surface_rows if row.root_id is not None]
    polygons: dict[int, list[Polygon]] = {}
    if roots:
        polygon_sql = text(
            "SELECT sg.root_id, ST_AsBinary(sg.geometry) AS wkb FROM surface_geometry sg "
            "WHERE sg.root_id IN :roots AND sg.geometry IS NOT NULL ORDER BY sg.id"
        ).bindparams(bindparam("roots", expanding=True))
        polygons = _polygons(conn.execute(polygon_sql, {"roots": roots}).fetchall())
    for row in surface_rows:
        zones[row.thermal_zone_id].surfaces.append(
            ZoneSurface(
                id=row.id,
                gmlid=row.gmlid,
                objectclass_id=row.objectclass_id,
                total_area=_floats(row.total_surf_area),
                open_ratio=_floats(row.open_to_surf_ratio),
                adiabatic=bool(row.is_adiabatic),
                construction_id=row.layered_construction_id,
                polygons=tuple(polygons.get(row.root_id, ())),
            )
        )

    by_building: dict[int, list[Zone]] = defaultdict(list)
    for zone in zones.values():
        by_building[zone.building_id].append(zone)
    return dict(by_building)


def read_constructions(conn: Connection, construction_ids: Sequence[int]) -> dict[int, Construction]:
    """Layered constructions with their layers, in the order the database stores them (by layer id)."""
    ids = sorted(set(construction_ids))
    if not ids:
        return {}
    head_sql = text(
        """
        SELECT lc.id, c.gmlid, lc.u_value, lc.u_value_uom
        FROM ng3_layered_construction lc JOIN cityobject c ON c.id = lc.id
        WHERE lc.id IN :ids
        """
    ).bindparams(bindparam("ids", expanding=True))
    constructions = {
        row.id: Construction(
            id=row.id, gmlid=row.gmlid, u_value=_floats(row.u_value), u_value_uom=row.u_value_uom
        )
        for row in conn.execute(head_sql, {"ids": ids})
    }
    layer_sql = text(
        """
        SELECT l.layered_construction_id, l.thickness, l.thickness_uom,
               mc.gmlid AS material_gmlid, mc.objectclass_id AS class_id,
               m.thm_conductivity, m.thm_conductivity_uom, m.density, m.density_uom,
               m.spec_heat_capacity, m.spec_heat_capacity_uom, m.r_value, m.r_value_uom
        FROM ng3_layer l
        LEFT JOIN ng3_material m ON m.id = l.material_id
        LEFT JOIN cityobject mc ON mc.id = l.material_id
        WHERE l.layered_construction_id IN :ids
        ORDER BY l.layered_construction_id, l.id
        """
    ).bindparams(bindparam("ids", expanding=True))
    layers: dict[int, list[ConstructionLayer]] = defaultdict(list)
    for row in conn.execute(layer_sql, {"ids": ids}):
        layers[row.layered_construction_id].append(
            ConstructionLayer(
                thickness=_floats(row.thickness),
                thickness_uom=row.thickness_uom,
                material_gmlid=row.material_gmlid,
                class_id=row.class_id,
                conductivity=_floats(row.thm_conductivity),
                conductivity_uom=row.thm_conductivity_uom,
                density=_floats(row.density),
                density_uom=row.density_uom,
                specific_heat=_floats(row.spec_heat_capacity),
                specific_heat_uom=row.spec_heat_capacity_uom,
                r_value=_floats(row.r_value),
                r_value_uom=row.r_value_uom,
            )
        )
    for construction_id, construction in constructions.items():
        constructions[construction_id] = Construction(
            id=construction.id,
            gmlid=construction.gmlid,
            u_value=construction.u_value,
            u_value_uom=construction.u_value_uom,
            layers=tuple(layers.get(construction_id, ())),
        )
    return constructions
