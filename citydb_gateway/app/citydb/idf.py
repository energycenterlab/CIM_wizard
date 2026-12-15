"""Rows the EnergyPlus IDF contract (the converter's middle layer) is built from.

Read in a few batched queries per page of buildings, in the storage CRS (EPSG:32632, metres):
buildings, their ThermalZones (`ng3_building_partition`, class 11081), each zone's thermal
boundaries (`ng3_them_surf_to_thermal_zone`), the building shell (`thematic_surface.building_id`,
read for a zone that coincides with the LoD2/LoD3 hull), polygons (`surface_geometry`), the Energy
ADE surface values (`ng3_thematic_surface`), `adjacentTo` relations (`ng3_ctyobj_relation`),
LoD3 windows (`opening_to_them_surface`) and constructions with their layers, materials, base
(ReverseLayeredConstruction) and transmittances.

Torino layout (measured 2026-12-02, port 65432): 56,282 zones for 52,003 buildings (47,763 with
one zone, 4,239 with two stacked zones, one with 41); every zone but the 41 of that building has
thermal boundaries with LoD2 polygons; no zone states an infiltration rate or a hull flag; the
76 constructions hold only a U-value (W/(K*m^2)); there are no layers, materials, relations or
optical properties. The slab between two stacked zones is a `FloorSurface` (class 32) stored once
per zone, both copies wound upward.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import shapely
from sqlalchemy import Connection, bindparam, text

THERMAL_ZONE_CLASS = 11081
REVERSE_CONSTRUCTION_CLASS = 11052
GAS_CLASS = 11056
TRANSMITTANCE_CLASS = 11004
WINDOW_CLASS = 38


@dataclass(frozen=True)
class StoredPolygon:
    gmlid: str | None
    is_xlink: bool
    ring: tuple[tuple[float, float, float], ...]  # exterior ring as stored, closing point included


@dataclass(frozen=True)
class StoredWindow:
    id: int
    gmlid: str
    construction_id: int | None
    polygons: tuple[StoredPolygon, ...]  # its lod3MultiSurface


@dataclass
class StoredSurface:
    id: int
    gmlid: str
    objectclass_id: int
    lod_roots: dict[int, int]  # LoD (2, 3) -> surface_geometry root of its lodNMultiSurface
    polygons: dict[int, tuple[StoredPolygon, ...]] = field(default_factory=dict)
    is_adiabatic: bool | None = None
    opening_ratio: float | None = None
    opening_ratio_uom: str | None = None
    total_area: float | None = None
    total_area_uom: str | None = None
    opaque_area: float | None = None
    opaque_area_uom: str | None = None
    construction_id: int | None = None
    adjacent_gmlids: tuple[str, ...] = ()
    windows: tuple[StoredWindow, ...] = ()


@dataclass
class StoredZone:
    id: int
    gmlid: str
    coincides_lod2: bool
    coincides_lod3: bool
    infiltration_rate: float | None
    infiltration_uom: str | None
    construction_id: int | None
    lod1_root: int | None
    lod1_polygons: tuple[StoredPolygon, ...] = ()
    boundary_ids: list[int] = field(default_factory=list)


@dataclass
class StoredBuilding:
    id: int
    gmlid: str
    construction_id: int | None
    lod1_root: int | None  # lod1Solid, else lod1MultiSurface
    lod1_root_gmlid: str | None = None
    lod1_polygons: tuple[StoredPolygon, ...] = ()
    zones: list[StoredZone] = field(default_factory=list)
    shell_ids: list[int] = field(default_factory=list)  # bldg:boundedBy surfaces
    surfaces: dict[int, StoredSurface] = field(default_factory=dict)


@dataclass(frozen=True)
class StoredMaterial:
    id: int
    gmlid: str | None
    objectclass_id: int | None
    conductivity: float | None
    conductivity_uom: str | None
    density: float | None
    density_uom: str | None
    specific_heat: float | None
    specific_heat_uom: str | None
    r_value: float | None
    r_value_uom: str | None
    is_ventilated: bool | None


@dataclass(frozen=True)
class StoredLayer:
    id: int
    gmlid: str | None
    thickness: float | None
    thickness_uom: str | None
    material: StoredMaterial | None


@dataclass(frozen=True)
class StoredConstruction:
    id: int
    gmlid: str
    objectclass_id: int
    u_value: float | None
    u_value_uom: str | None
    g_value: float | None
    g_value_uom: str | None
    base_id: int | None  # the baseLayeredConstruction of a ReverseLayeredConstruction
    layers: tuple[StoredLayer, ...] = ()
    transmittances: tuple[tuple[str, float | None, str | None], ...] = ()  # (wavelengthRange, fraction, uom)


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


def _bool(value: Any) -> bool | None:
    return None if value is None else bool(value)


def _expanding(sql: str, *names: str):
    statement = text(sql)
    return statement.bindparams(*(bindparam(name, expanding=True) for name in names))


def _rows(conn: Connection, sql: str, ids: Iterable[int], name: str = "ids") -> list:
    values = sorted(set(ids))
    if not values:
        return []
    return conn.execute(_expanding(sql, name), {name: values}).fetchall()


def read_polygons(conn: Connection, roots: Iterable[int]) -> dict[int, tuple[StoredPolygon, ...]]:
    """Every polygon under each surface_geometry root, in storage order (exterior rings only:
    the converter reads no hole)."""
    rows = _rows(
        conn,
        "SELECT root_id, gmlid, is_xlink, ST_AsBinary(geometry) AS wkb FROM surface_geometry "
        "WHERE root_id IN :ids AND geometry IS NOT NULL ORDER BY id",
        roots,
    )
    if not rows:
        return {}
    geometries = shapely.from_wkb([bytes(row.wkb) for row in rows])
    grouped: dict[int, list[StoredPolygon]] = defaultdict(list)
    for row, geometry in zip(rows, geometries):
        if geometry is None or geometry.is_empty or geometry.geom_type != "Polygon":
            continue
        ring = tuple(
            (float(point[0]), float(point[1]), float(point[2]) if len(point) > 2 else 0.0)
            for point in geometry.exterior.coords
        )
        grouped[row.root_id].append(StoredPolygon(gmlid=row.gmlid, is_xlink=bool(row.is_xlink), ring=ring))
    return {root: tuple(polygons) for root, polygons in grouped.items()}


def _root_gmlids(conn: Connection, roots: Iterable[int]) -> dict[int, str | None]:
    rows = _rows(conn, "SELECT id, gmlid FROM surface_geometry WHERE id IN :ids", roots)
    return {row.id: row.gmlid for row in rows}


def read_buildings(conn: Connection, building_ids: Sequence[int]) -> dict[int, StoredBuilding]:
    """Everything the contract needs about each building, in the order of `building_ids`."""
    if not building_ids:
        return {}
    building_rows = _rows(
        conn,
        """
        SELECT c.id, c.gmlid, COALESCE(b.lod1_solid_id, b.lod1_multi_surface_id) AS lod1_root,
               nco.layered_construction_id
        FROM cityobject c JOIN building b ON b.id = c.id
        LEFT JOIN ng3_cityobject nco ON nco.id = c.id
        WHERE c.id IN :ids
        """,
        building_ids,
    )
    by_id = {
        row.id: StoredBuilding(
            id=row.id, gmlid=row.gmlid, construction_id=row.layered_construction_id, lod1_root=row.lod1_root
        )
        for row in building_rows
    }
    buildings = {building_id: by_id[building_id] for building_id in building_ids if building_id in by_id}
    if not buildings:
        return {}

    zone_rows = _rows(
        conn,
        f"""
        SELECT p.id, c.gmlid, p.building_id, p.coincides_with_lod2_hull, p.coincides_with_lod3_hull,
               p.infiltration_rate, p.infiltration_rate_uom, p.lod1_solid_id, nco.layered_construction_id
        FROM ng3_building_partition p JOIN cityobject c ON c.id = p.id
        LEFT JOIN ng3_cityobject nco ON nco.id = p.id
        WHERE p.objectclass_id = {THERMAL_ZONE_CLASS} AND p.building_id IN :ids
        ORDER BY p.building_id, p.id
        """,
        buildings,
    )
    zones: dict[int, StoredZone] = {}
    for row in zone_rows:
        zone = StoredZone(
            id=row.id, gmlid=row.gmlid,
            coincides_lod2=bool(row.coincides_with_lod2_hull), coincides_lod3=bool(row.coincides_with_lod3_hull),
            infiltration_rate=_float(row.infiltration_rate), infiltration_uom=row.infiltration_rate_uom,
            construction_id=row.layered_construction_id, lod1_root=row.lod1_solid_id,
        )
        zones[zone.id] = zone
        buildings[row.building_id].zones.append(zone)

    for row in _rows(
        conn,
        "SELECT thermal_zone_id, thematic_surface_id FROM ng3_them_surf_to_thermal_zone "
        "WHERE thermal_zone_id IN :ids ORDER BY thermal_zone_id, thematic_surface_id",
        zones,
    ):
        zones[row.thermal_zone_id].boundary_ids.append(row.thematic_surface_id)

    hull_buildings = [b.id for b in buildings.values() if any(z.coincides_lod2 or z.coincides_lod3 for z in b.zones)]
    for row in _rows(
        conn, "SELECT id, building_id FROM thematic_surface WHERE building_id IN :ids ORDER BY building_id, id",
        hull_buildings,
    ):
        buildings[row.building_id].shell_ids.append(row.id)

    owner_of: dict[int, StoredBuilding] = {}
    for building in buildings.values():
        for zone in building.zones:
            for surface_id in zone.boundary_ids:
                owner_of[surface_id] = building
        for surface_id in building.shell_ids:
            owner_of[surface_id] = building
    surfaces = _read_surfaces(conn, owner_of)
    for surface_id, surface in surfaces.items():
        owner_of[surface_id].surfaces[surface_id] = surface

    lod1_roots = [b.lod1_root for b in buildings.values() if b.lod1_root] + [z.lod1_root for z in zones.values() if z.lod1_root]
    if lod1_roots:
        polygons = read_polygons(conn, lod1_roots)
        root_ids = _root_gmlids(conn, [b.lod1_root for b in buildings.values() if b.lod1_root])
        for building in buildings.values():
            if building.lod1_root:
                building.lod1_polygons = polygons.get(building.lod1_root, ())
                building.lod1_root_gmlid = root_ids.get(building.lod1_root)
        for zone in zones.values():
            if zone.lod1_root:
                zone.lod1_polygons = polygons.get(zone.lod1_root, ())
    return buildings


def _read_surfaces(conn: Connection, surface_ids: Iterable[int]) -> dict[int, StoredSurface]:
    rows = _rows(
        conn,
        """
        SELECT ts.id, c.gmlid, ts.objectclass_id, ts.lod2_multi_surface_id, ts.lod3_multi_surface_id,
               ng.is_adiabatic, ng.open_to_surf_ratio, ng.open_to_surf_ratio_uom,
               ng.total_surf_area, ng.total_surf_area_uom, ng.opaque_surf_area, ng.opaque_surf_area_uom,
               nco.layered_construction_id
        FROM thematic_surface ts JOIN cityobject c ON c.id = ts.id
        LEFT JOIN ng3_thematic_surface ng ON ng.id = ts.id
        LEFT JOIN ng3_cityobject nco ON nco.id = ts.id
        WHERE ts.id IN :ids
        """,
        surface_ids,
    )
    surfaces: dict[int, StoredSurface] = {}
    for row in rows:
        roots = {lod: root for lod, root in ((2, row.lod2_multi_surface_id), (3, row.lod3_multi_surface_id)) if root}
        surfaces[row.id] = StoredSurface(
            id=row.id, gmlid=row.gmlid, objectclass_id=row.objectclass_id, lod_roots=roots,
            is_adiabatic=_bool(row.is_adiabatic),
            opening_ratio=_float(row.open_to_surf_ratio), opening_ratio_uom=row.open_to_surf_ratio_uom,
            total_area=_float(row.total_surf_area), total_area_uom=row.total_surf_area_uom,
            opaque_area=_float(row.opaque_surf_area), opaque_area_uom=row.opaque_surf_area_uom,
            construction_id=row.layered_construction_id,
        )
    if not surfaces:
        return {}

    polygons = read_polygons(conn, [root for s in surfaces.values() for root in s.lod_roots.values()])
    for surface in surfaces.values():
        surface.polygons = {lod: polygons.get(root, ()) for lod, root in surface.lod_roots.items()}

    adjacent: dict[int, list[str]] = defaultdict(list)
    for row in _rows(
        conn,
        "SELECT r.ng3_cityobject_id AS source_id, c.gmlid FROM ng3_ctyobj_relation r "
        "JOIN cityobject c ON c.id = r.cityobject_id "
        "WHERE r.ng3_cityobject_id IN :ids AND r.relation_type = 'adjacentTo' ORDER BY r.id",
        surfaces,
    ):
        if row.gmlid:
            adjacent[row.source_id].append(row.gmlid)
    for surface_id, targets in adjacent.items():
        surfaces[surface_id].adjacent_gmlids = tuple(targets)

    # LoD3 windows: only a surface with LoD3 geometry can be read in LoD3.
    lod3_ids = [s.id for s in surfaces.values() if 3 in s.lod_roots]
    window_rows = _rows(
        conn,
        f"""
        SELECT ots.thematic_surface_id, o.id, c.gmlid, o.lod3_multi_surface_id, nco.layered_construction_id
        FROM opening_to_them_surface ots JOIN opening o ON o.id = ots.opening_id
        JOIN cityobject c ON c.id = o.id
        LEFT JOIN ng3_cityobject nco ON nco.id = o.id
        WHERE ots.thematic_surface_id IN :ids AND o.objectclass_id = {WINDOW_CLASS}
        ORDER BY ots.thematic_surface_id, o.id
        """,
        lod3_ids,
    )
    window_polygons = read_polygons(conn, [row.lod3_multi_surface_id for row in window_rows if row.lod3_multi_surface_id])
    windows: dict[int, list[StoredWindow]] = defaultdict(list)
    for row in window_rows:
        windows[row.thematic_surface_id].append(
            StoredWindow(
                id=row.id, gmlid=row.gmlid, construction_id=row.layered_construction_id,
                polygons=window_polygons.get(row.lod3_multi_surface_id, ()),
            )
        )
    for surface_id, found in windows.items():
        surfaces[surface_id].windows = tuple(found)
    return surfaces


def construction_ids(buildings: Iterable[StoredBuilding]) -> set[int]:
    """Every construction a building, zone, surface or LoD3 window points at."""
    found: set[int] = set()
    for building in buildings:
        found.add(building.construction_id)
        found.update(zone.construction_id for zone in building.zones)
        for surface in building.surfaces.values():
            found.add(surface.construction_id)
            found.update(window.construction_id for window in surface.windows)
    found.discard(None)
    return found  # type: ignore[return-value]


def read_constructions(conn: Connection, ids: Iterable[int]) -> dict[int, StoredConstruction]:
    """Constructions with their layers (storage order: inside to outside), materials and
    transmittances; the base of every ReverseLayeredConstruction is read too."""
    heads: dict[int, Any] = {}
    wanted = set(ids)
    while wanted:
        rows = _rows(
            conn,
            "SELECT lc.id, c.gmlid, lc.objectclass_id, lc.u_value, lc.u_value_uom, lc.g_value, lc.g_value_uom, "
            "lc.layered_construction_id AS base_id "
            "FROM ng3_layered_construction lc JOIN cityobject c ON c.id = lc.id WHERE lc.id IN :ids",
            wanted,
        )
        for row in rows:
            heads[row.id] = row
        wanted = {row.base_id for row in rows if row.base_id and row.base_id not in heads}
    if not heads:
        return {}

    layers: dict[int, list[StoredLayer]] = defaultdict(list)
    for row in _rows(
        conn,
        """
        SELECT l.id, l.layered_construction_id, lc_obj.gmlid AS layer_gmlid, l.thickness, l.thickness_uom,
               m.id AS material_id, mc.gmlid AS material_gmlid, m.objectclass_id AS material_class,
               m.thm_conductivity, m.thm_conductivity_uom, m.density, m.density_uom,
               m.spec_heat_capacity, m.spec_heat_capacity_uom, m.r_value, m.r_value_uom, m.is_ventilated
        FROM ng3_layer l
        LEFT JOIN cityobject lc_obj ON lc_obj.id = l.id
        LEFT JOIN ng3_material m ON m.id = l.material_id
        LEFT JOIN cityobject mc ON mc.id = l.material_id
        WHERE l.layered_construction_id IN :ids
        ORDER BY l.layered_construction_id, l.id
        """,
        heads,
    ):
        material = None
        if row.material_id is not None:
            material = StoredMaterial(
                id=row.material_id, gmlid=row.material_gmlid, objectclass_id=row.material_class,
                conductivity=_float(row.thm_conductivity), conductivity_uom=row.thm_conductivity_uom,
                density=_float(row.density), density_uom=row.density_uom,
                specific_heat=_float(row.spec_heat_capacity), specific_heat_uom=row.spec_heat_capacity_uom,
                r_value=_float(row.r_value), r_value_uom=row.r_value_uom, is_ventilated=_bool(row.is_ventilated),
            )
        layers[row.layered_construction_id].append(
            StoredLayer(id=row.id, gmlid=row.layer_gmlid, thickness=_float(row.thickness),
                        thickness_uom=row.thickness_uom, material=material)
        )

    transmittances: dict[int, list[tuple[str, float | None, str | None]]] = defaultdict(list)
    for row in _rows(
        conn,
        f"SELECT layered_construction_id, wavelength_range, fraction, fraction_uom FROM ng3_optical_property "
        f"WHERE objectclass_id = {TRANSMITTANCE_CLASS} AND layered_construction_id IN :ids "
        f"ORDER BY layered_construction_id, id",
        heads,
    ):
        transmittances[row.layered_construction_id].append(
            ((row.wavelength_range or "").strip().lower(), _float(row.fraction), row.fraction_uom)
        )

    return {
        row.id: StoredConstruction(
            id=row.id, gmlid=row.gmlid or f"construction_{row.id}", objectclass_id=row.objectclass_id,
            u_value=_float(row.u_value), u_value_uom=row.u_value_uom,
            g_value=_float(row.g_value), g_value_uom=row.g_value_uom, base_id=row.base_id,
            layers=tuple(layers.get(row.id, ())), transmittances=tuple(transmittances.get(row.id, ())),
        )
        for row in heads.values()
    }


def neighbour_building_ids(
    conn: Connection, building_ids: Sequence[int], distance: float, citymodel: str | None = None
) -> list[int]:
    """Buildings whose envelope lies within `distance` metres of a listed building's envelope
    (edge to edge, in plan), the listed ones left out; only of `citymodel` when it is given.
    A superset of the converter's footprint-box test, which the contract builder applies next."""
    if not building_ids:
        return []
    sql = _expanding(
        """
        SELECT DISTINCT c2.id
        FROM cityobject c1
        JOIN cityobject c2 ON c2.envelope && ST_Expand(c1.envelope, :distance)
             AND ST_DWithin(c1.envelope, c2.envelope, :distance)
        WHERE c1.id IN :ids AND c2.objectclass_id IN (25, 26) AND c2.id NOT IN :ids
          AND (CAST(:citymodel AS text) IS NULL OR EXISTS (
                SELECT 1 FROM cityobject_member m JOIN citymodel cm ON cm.id = m.citymodel_id
                WHERE m.cityobject_id = c2.id AND cm.gmlid = :citymodel))
        ORDER BY c2.id
        """,
        "ids",
    )
    params = {"ids": list(building_ids), "distance": float(distance), "citymodel": citymodel}
    return [row.id for row in conn.execute(sql, params)]
