"""Read every city object inside a region, cut where it should be cut.

What is selected, per layer (Torino content measured 2026-12-02 on port 65432):

| layer      | classes                                   | rule |
|------------|-------------------------------------------|------|
| buildings  | Building (52,003)                         | whole, when the centre of its envelope is inside |
| relief     | ReliefFeature -> TINRelief (648k triangles)| triangles cut at the polygon, re-triangulated |
| roads      | Road -> TrafficArea (torino_v2_roads)     | traffic-area surfaces cut |
| railways   | Railway (tram, metro) -> TrafficArea      | network curves and surfaces cut |
| vegetation | SolitaryVegetationObject (105k trees)     | whole, when the reference point is inside |
| furniture  | CityFurniture (lamps, stops, metro exits) | whole, when the reference point is inside |
| water      | WaterBody -> WaterSurface                 | surfaces cut |
| generic    | GenericCityObject (transit routes, metro halls) | curves cut; implicit objects whole by reference point |

With `cut=False` nothing is cut: every object that touches the polygon is returned whole
(buildings and point-like objects keep their centre rule). Implicit geometries (trees, lamps,
stops) stay implicit: one prototype, placed by a reference point and a 4x4 matrix.
CityObjectGroups, Dynamizers, appearances and the Energy ADE libraries are not part of a clip.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import numpy as np
import shapely
from fastapi import HTTPException
from shapely.geometry import LineString, Point, Polygon
from sqlalchemy import Connection, bindparam, text

from app.citydb.buildings import read_envelope_3d, read_generic_attributes
from app.clip.geometry import clip_line, clip_polygon, implicit_matrix, place_prototype, ring_array, triangles_as_polygons
from app.clip.region import Region
from app.settings import get_settings

LAYERS = ("buildings", "relief", "roads", "railways", "vegetation", "furniture", "water", "generic")
CHUNK = 5000


@dataclass
class Implicit:
    prototype: int  # implicit_geometry.id
    reference: tuple[float, float, float]
    matrix: np.ndarray  # 4x4, row-major as stored
    matrix_text: str


@dataclass
class Prototype:
    id: int
    gmlid: str | None
    polygons: list[Polygon]  # prototype coordinates


@dataclass
class ClipObject:
    id: int
    gmlid: str
    cls: str  # CityGML class name, e.g. TINRelief, TrafficArea, SolitaryVegetationObject
    layer: str
    lineage: str | None = None
    name: str | None = None
    description: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    generic: list[dict[str, Any]] = field(default_factory=list)
    lod: int | None = None
    surfaces: list[Polygon] = field(default_factory=list)
    lines: list[LineString] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)
    implicit: Implicit | None = None
    parent: int | None = None
    children: list[int] = field(default_factory=list)
    cut: bool = False  # some geometry was cut at the polygon

    @property
    def has_geometry(self) -> bool:
        return bool(self.surfaces or self.lines or self.points or self.implicit)


@dataclass
class ClipResult:
    region: Region
    building_ids: list[int]
    objects: dict[int, ClipObject]  # parents before their children
    prototypes: dict[int, Prototype]

    @property
    def object_count(self) -> int:
        return len(self.building_ids) + len(self.objects)

    def roots(self) -> list[ClipObject]:
        return [item for item in self.objects.values() if item.parent is None or item.parent not in self.objects]


_REGION = "(SELECT ST_GeomFromText(:region_wkt, :srid) AS g) AS r"


def _params(region: Region, **extra: Any) -> dict[str, Any]:
    return {"region_wkt": region.wkt, "srid": region.srid, **extra}


def _chunks(values: Sequence[int]) -> Iterable[list[int]]:
    for start in range(0, len(values), CHUNK):
        yield list(values[start : start + CHUNK])


def _clean(value: Any) -> Any:
    if isinstance(value, Decimal):
        number = float(value)
        return int(number) if number.is_integer() else number
    return value


def _attributes(row: Any, names: Sequence[str]) -> dict[str, Any]:
    mapping = row._mapping
    return {name: _clean(mapping[name]) for name in names if mapping.get(name) not in (None, "")}


def _geometries(wkbs: Sequence[bytes | None]) -> list[Any]:
    return list(shapely.from_wkb([bytes(item) if item is not None else None for item in wkbs]))


def read_polygons(
    conn: Connection, roots: Sequence[int], region: Region | None, column: str = "geometry"
) -> dict[int, list[Polygon]]:
    """Polygons under each surface_geometry root; only those whose box touches `region` if given."""
    found: dict[int, list[Polygon]] = defaultdict(list)
    roots = sorted({root for root in roots if root is not None})
    if column not in ("geometry", "implicit_geometry"):
        raise ValueError(column)
    for chunk in _chunks(roots):
        touching = f"AND sg.{column} && r.g" if region is not None else ""
        sql = text(
            f"SELECT sg.root_id, ST_AsBinary(sg.{column}) AS wkb FROM surface_geometry sg, {_REGION} "
            f"WHERE sg.root_id IN :roots AND sg.{column} IS NOT NULL {touching} ORDER BY sg.id"
        ).bindparams(bindparam("roots", expanding=True))
        params = {"roots": chunk, "region_wkt": region.wkt if region else "POLYGON EMPTY",
                  "srid": region.srid if region else 0}
        rows = conn.execute(sql, params).fetchall()
        for row, geometry in zip(rows, _geometries([row.wkb for row in rows])):
            if geometry is not None and geometry.geom_type == "Polygon" and not geometry.is_empty:
                found[row.root_id].append(geometry)
    return found


def _cut_surfaces(polygons: Sequence[Polygon], prepared: Any, cut: bool) -> tuple[list[Polygon], bool]:
    """(kept polygons, whether anything was cut)."""
    if not cut:
        touches = any(prepared.intersects(Polygon(np.asarray(p.exterior.coords)[:, :2])) for p in polygons)
        return (list(polygons) if touches else []), False
    kept: list[Polygon] = []
    changed = False
    for polygon in polygons:
        pieces = clip_polygon(polygon, prepared)
        if len(pieces) != 1 or pieces[0] is not polygon:
            changed = True
        kept.extend(pieces)
    return kept, changed


def _cut_lines(geometry: Any, prepared: Any, cut: bool) -> tuple[list[LineString], bool]:
    if geometry is None or geometry.is_empty:
        return [], False
    lines = [geometry] if geometry.geom_type == "LineString" else [g for g in getattr(geometry, "geoms", []) if g.geom_type == "LineString"]
    if not cut:
        touches = any(prepared.intersects(LineString(np.asarray(line.coords)[:, :2])) for line in lines)
        return (lines if touches else []), False
    kept: list[LineString] = []
    changed = False
    for line in lines:
        pieces = clip_line(line, prepared)
        if len(pieces) != 1 or pieces[0] is not line:
            changed = True
        kept.extend(pieces)
    return kept, changed


def _object(row: Any, cls: str, layer: str, attribute_names: Sequence[str] = ()) -> ClipObject:
    return ClipObject(
        id=row.id, gmlid=row.gmlid, cls=cls, layer=layer, lineage=row.lineage, name=row.name,
        description=row.description, attributes=_attributes(row, attribute_names),
    )


_CORE = "c.id, c.gmlid, c.name, c.description, c.lineage"


# -- buildings ---------------------------------------------------------------------------------


def select_buildings(conn: Connection, region: Region) -> list[int]:
    sql = text(
        f"SELECT c.id FROM cityobject c, {_REGION} WHERE c.objectclass_id = 26 AND c.envelope && r.g "
        "AND ST_Covers(r.g, ST_Centroid(ST_Force2D(c.envelope))) ORDER BY c.id"
    )
    return [row.id for row in conn.execute(sql, _params(region))]


# -- relief ------------------------------------------------------------------------------------


def _relief(conn: Connection, region: Region, prepared: Any, cut: bool, out: dict[int, ClipObject]) -> None:
    sql = text(
        f"""
        SELECT {_CORE}, rc.lod, t.surface_geometry_id AS root, rf.id AS feature_id
        FROM cityobject c JOIN tin_relief t ON t.id = c.id JOIN relief_component rc ON rc.id = t.id
        LEFT JOIN relief_feat_to_rel_comp l ON l.relief_component_id = t.id
        LEFT JOIN relief_feature rf ON rf.id = l.relief_feature_id, {_REGION}
        WHERE c.envelope && r.g ORDER BY c.id
        """
    )
    rows = conn.execute(sql, _params(region)).fetchall()
    if not rows:
        return
    polygons = read_polygons(conn, [row.root for row in rows], region if cut else None)
    components: list[ClipObject] = []
    for row in rows:
        kept, changed = _cut_surfaces(polygons.get(row.root, []), prepared, cut)
        if not kept:
            continue
        triangles = [t for piece in kept for t in (
            [piece] if len(piece.exterior.coords) == 4 and not piece.interiors else triangles_as_polygons(piece))]
        component = _object(row, "TINRelief", "relief")
        component.lod = int(row.lod) if row.lod is not None else 2
        component.surfaces, component.cut, component.parent = triangles, changed, row.feature_id
        components.append(component)
    feature_ids = sorted({item.parent for item in components if item.parent is not None})
    if feature_ids:
        feature_sql = text(
            f"SELECT {_CORE}, rf.lod FROM cityobject c JOIN relief_feature rf ON rf.id = c.id WHERE c.id IN :ids"
        ).bindparams(bindparam("ids", expanding=True))
        for row in conn.execute(feature_sql, {"ids": feature_ids}):
            feature = _object(row, "ReliefFeature", "relief")
            feature.lod = int(row.lod) if row.lod is not None else 2
            out[feature.id] = feature
    for component in components:
        out[component.id] = component
        if component.parent in out:
            out[component.parent].children.append(component.id)


# -- transportation ----------------------------------------------------------------------------

_TRANSPORT_CLASS = {44: ("Railway", "railways"), 45: ("Road", "roads"), 43: ("Track", "roads"), 46: ("Square", "roads")}
_TRAFFIC_CLASS = {47: "TrafficArea", 48: "AuxiliaryTrafficArea"}
_TRANSPORT_ATTRIBUTES = ("class", "function", "usage")


def _transportation(
    conn: Connection, region: Region, prepared: Any, cut: bool, layers: set[str], out: dict[int, ClipObject]
) -> None:
    wanted = [code for code, (_, layer) in _TRANSPORT_CLASS.items() if layer in layers]
    if not wanted:
        return
    area_sql = text(
        f"""
        SELECT {_CORE}, ta.objectclass_id, ta.class, ta.function, ta.usage, ta.surface_material,
               ta.transportation_complex_id AS parent,
               COALESCE(ta.lod2_multi_surface_id, ta.lod3_multi_surface_id, ta.lod4_multi_surface_id) AS root,
               CASE WHEN ta.lod2_multi_surface_id IS NOT NULL THEN 2
                    WHEN ta.lod3_multi_surface_id IS NOT NULL THEN 3 ELSE 4 END AS lod
        FROM traffic_area ta JOIN cityobject c ON c.id = ta.id
        JOIN transportation_complex tc ON tc.id = ta.transportation_complex_id, {_REGION}
        WHERE c.envelope && r.g AND tc.objectclass_id IN :classes ORDER BY c.id
        """
    ).bindparams(bindparam("classes", expanding=True))
    area_rows = conn.execute(area_sql, _params(region, classes=wanted)).fetchall()
    polygons = read_polygons(conn, [row.root for row in area_rows], region if cut else None)
    areas: list[ClipObject] = []
    for row in area_rows:
        kept, changed = _cut_surfaces(polygons.get(row.root, []), prepared, cut)
        if not kept:
            continue
        area = _object(row, _TRAFFIC_CLASS.get(row.objectclass_id, "TrafficArea"), "",
                       ("class", "function", "usage", "surface_material"))
        area.lod, area.surfaces, area.cut, area.parent = row.lod, kept, changed, row.parent
        areas.append(area)

    complex_sql = text(
        f"""
        SELECT {_CORE}, tc.objectclass_id, tc.class, tc.function, tc.usage,
               ST_AsBinary(tc.lod0_network) AS network
        FROM transportation_complex tc JOIN cityobject c ON c.id = tc.id, {_REGION}
        WHERE tc.objectclass_id IN :classes
          AND (c.id IN :parents OR (tc.lod0_network && r.g AND ST_Intersects(tc.lod0_network, r.g)))
        ORDER BY c.id
        """
    ).bindparams(bindparam("classes", expanding=True), bindparam("parents", expanding=True))
    parents = sorted({area.parent for area in areas}) or [-1]
    complex_rows = conn.execute(complex_sql, _params(region, classes=wanted, parents=parents)).fetchall()
    networks = _geometries([row.network for row in complex_rows])
    for row, network in zip(complex_rows, networks):
        cls, layer = _TRANSPORT_CLASS[row.objectclass_id]
        complex_object = _object(row, cls, layer, _TRANSPORT_ATTRIBUTES)
        complex_object.lines, complex_object.cut = _cut_lines(network, prepared, cut)
        if complex_object.lines:
            complex_object.lod = 0
        out[complex_object.id] = complex_object
    for area in areas:
        parent = out.get(area.parent)
        if parent is None:
            continue
        area.layer = parent.layer
        out[area.id] = area
        parent.children.append(area.id)
    for key in [key for key, item in out.items() if item.cls in ("Railway", "Road", "Track", "Square")
                and not item.has_geometry and not item.children]:
        del out[key]


# -- vegetation, furniture, generic objects: implicit, brep or other geometry ------------------

_FEATURE_TABLES = {
    # objectclass: (table, CityGML class, layer, LoDs, extra attribute columns)
    7: ("solitary_vegetat_object", "SolitaryVegetationObject", "vegetation", (1, 2, 3, 4),
        ("class", "function", "usage", "species", "height", "height_unit", "trunk_diameter",
         "trunk_diameter_unit", "crown_diameter", "crown_diameter_unit")),
    21: ("city_furniture", "CityFurniture", "furniture", (1, 2, 3, 4), ("class", "function", "usage")),
    5: ("generic_cityobject", "GenericCityObject", "generic", (0, 1, 2, 3, 4), ("class", "function", "usage")),
}
_LOD_PREFERENCE = (2, 3, 1, 4, 0)


def _feature_objects(
    conn: Connection, region: Region, prepared: Any, cut: bool, objectclass: int,
    out: dict[int, ClipObject], implicit_ids: set[int],
) -> None:
    table, cls, layer, lods, extra = _FEATURE_TABLES[objectclass]
    columns = [f"f.{name}" for name in extra]
    refs, others = [], []
    for lod in lods:
        columns += [
            f"f.lod{lod}_brep_id", f"ST_AsBinary(f.lod{lod}_other_geom) AS lod{lod}_other",
            f"f.lod{lod}_implicit_rep_id", f"ST_AsBinary(f.lod{lod}_implicit_ref_point) AS lod{lod}_ref",
            f"f.lod{lod}_implicit_transformation",
        ]
        refs.append(f"f.lod{lod}_implicit_ref_point")
        others.append(f"f.lod{lod}_other_geom")
    ref, other = f"COALESCE({', '.join(refs)})", f"COALESCE({', '.join(others)})"
    sql = text(
        f"""
        SELECT {_CORE}, {', '.join(columns)}
        FROM {table} f JOIN cityobject c ON c.id = f.id, {_REGION}
        WHERE c.objectclass_id = :objectclass AND c.envelope && r.g AND (
              ({ref} IS NOT NULL AND ST_Covers(r.g, ST_Force2D({ref})))
           OR ({ref} IS NULL AND {other} IS NOT NULL AND ST_Intersects(r.g, ST_Force2D({other})))
           OR ({ref} IS NULL AND {other} IS NULL AND ST_Covers(r.g, ST_Centroid(ST_Force2D(c.envelope)))))
        ORDER BY c.id
        """
    )
    rows = conn.execute(sql, _params(region, objectclass=objectclass)).fetchall()
    brep_roots: dict[int, int] = {}
    for row in rows:
        mapping = row._mapping
        item = _object(row, cls, layer, extra)
        for lod in [lod for lod in _LOD_PREFERENCE if lod in lods]:
            if mapping[f"lod{lod}_implicit_rep_id"] is not None and mapping[f"lod{lod}_ref"] is not None:
                point = shapely.from_wkb(bytes(mapping[f"lod{lod}_ref"]))
                coordinates = (point.x, point.y, point.z if point.has_z else 0.0)
                matrix_text = mapping[f"lod{lod}_implicit_transformation"] or ""
                item.implicit = Implicit(mapping[f"lod{lod}_implicit_rep_id"], coordinates,
                                         implicit_matrix(matrix_text), matrix_text)
                implicit_ids.add(item.implicit.prototype)
            elif mapping[f"lod{lod}_other"] is not None:
                geometry = shapely.from_wkb(bytes(mapping[f"lod{lod}_other"]))
                item.lines, line_cut = _cut_lines(geometry, prepared, cut)
                surfaces = [g for g in getattr(geometry, "geoms", [geometry]) if g.geom_type == "Polygon"]
                item.surfaces, surface_cut = _cut_surfaces(surfaces, prepared, cut) if surfaces else ([], False)
                item.points = [g for g in getattr(geometry, "geoms", [geometry]) if g.geom_type == "Point"]
                item.cut = line_cut or surface_cut
            elif mapping[f"lod{lod}_brep_id"] is not None:
                brep_roots[item.id] = mapping[f"lod{lod}_brep_id"]
            else:
                continue
            item.lod = lod
            break
        out[item.id] = item
    if brep_roots:
        polygons = read_polygons(conn, list(brep_roots.values()), None)
        for object_id, root in brep_roots.items():
            out[object_id].surfaces = polygons.get(root, [])
    for key in [key for key, item in out.items() if item.cls == cls and not item.has_geometry]:
        del out[key]


# -- water -------------------------------------------------------------------------------------

_WATER_SURFACE = {11: "WaterSurface", 12: "WaterGroundSurface", 13: "WaterClosureSurface"}


def _water(conn: Connection, region: Region, prepared: Any, cut: bool, out: dict[int, ClipObject]) -> None:
    body_sql = text(
        f"""
        SELECT {_CORE}, w.class, w.function, w.usage,
               COALESCE(w.lod1_multi_surface_id, w.lod0_multi_surface_id) AS root,
               CASE WHEN w.lod1_multi_surface_id IS NOT NULL THEN 1 ELSE 0 END AS lod
        FROM waterbody w JOIN cityobject c ON c.id = w.id, {_REGION}
        WHERE c.envelope && r.g ORDER BY c.id
        """
    )
    bodies = conn.execute(body_sql, _params(region)).fetchall()
    if not bodies:
        return
    surface_sql = text(
        f"""
        SELECT {_CORE}, ws.objectclass_id, ws.water_level, l.waterbody_id AS parent,
               COALESCE(ws.lod2_surface_id, ws.lod3_surface_id, ws.lod4_surface_id) AS root,
               CASE WHEN ws.lod2_surface_id IS NOT NULL THEN 2
                    WHEN ws.lod3_surface_id IS NOT NULL THEN 3 ELSE 4 END AS lod
        FROM waterbod_to_waterbnd_srf l JOIN waterboundary_surface ws ON ws.id = l.waterboundary_surface_id
        JOIN cityobject c ON c.id = ws.id
        WHERE l.waterbody_id IN :ids ORDER BY c.id
        """
    ).bindparams(bindparam("ids", expanding=True))
    surfaces = conn.execute(surface_sql, {"ids": [row.id for row in bodies]}).fetchall()
    roots = [row.root for row in bodies] + [row.root for row in surfaces]
    polygons = read_polygons(conn, roots, region if cut else None)
    kept_bodies: dict[int, ClipObject] = {}
    for row in bodies:
        body = _object(row, "WaterBody", "water", ("class", "function", "usage"))
        if row.root is not None:
            body.surfaces, body.cut = _cut_surfaces(polygons.get(row.root, []), prepared, cut)
            body.lod = row.lod if body.surfaces else None
        kept_bodies[body.id] = body
    children: list[ClipObject] = []
    for row in surfaces:
        kept, changed = _cut_surfaces(polygons.get(row.root, []), prepared, cut)
        if not kept:
            continue
        surface = _object(row, _WATER_SURFACE.get(row.objectclass_id, "WaterSurface"), "water", ("water_level",))
        surface.lod, surface.surfaces, surface.cut, surface.parent = row.lod, kept, changed, row.parent
        children.append(surface)
    for body in kept_bodies.values():
        body.children = [child.id for child in children if child.parent == body.id]
        if body.surfaces or body.children:
            out[body.id] = body
    for child in children:
        if child.parent in out:
            out[child.id] = child


# -- prototypes and generic attributes ---------------------------------------------------------


def read_prototypes(conn: Connection, prototype_ids: Iterable[int]) -> dict[int, Prototype]:
    ids = sorted(set(prototype_ids))
    if not ids:
        return {}
    sql = text(
        "SELECT i.id, COALESCE(i.gmlid, sg.gmlid) AS gmlid, i.relative_brep_id FROM implicit_geometry i "
        "LEFT JOIN surface_geometry sg ON sg.id = i.relative_brep_id WHERE i.id IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    rows = conn.execute(sql, {"ids": ids}).fetchall()
    polygons = read_polygons(conn, [row.relative_brep_id for row in rows], None, column="implicit_geometry")
    return {row.id: Prototype(row.id, row.gmlid, polygons.get(row.relative_brep_id, [])) for row in rows}


def _add_generic_attributes(conn: Connection, objects: dict[int, ClipObject]) -> None:
    for chunk in _chunks(list(objects)):
        for object_id, attributes in read_generic_attributes(conn, chunk).items():
            objects[object_id].generic = attributes


def parse_layers(raw: str | None) -> set[str]:
    if raw is None or not raw.strip():
        return set(LAYERS)
    layers = {part.strip().lower() for part in raw.split(",") if part.strip()}
    unknown = layers - set(LAYERS)
    if unknown:
        raise HTTPException(400, detail=f"Unknown layers {sorted(unknown)}; choose from {', '.join(LAYERS)}")
    return layers


def clip(conn: Connection, region: Region, layers: set[str], cut: bool = True) -> ClipResult:
    """Everything of `layers` inside `region` (see the module docstring for the rules)."""
    prepared = region.storage
    shapely.prepare(prepared)
    building_ids: list[int] = []
    if "buildings" in layers:
        building_ids = select_buildings(conn, region)
        cap = get_settings().EXPORT_MAX_BUILDINGS
        if len(building_ids) > cap:
            raise HTTPException(413, detail=f"The polygon holds {len(building_ids)} buildings; the cap is {cap}. Use a smaller polygon.")
    objects: dict[int, ClipObject] = {}
    implicit_ids: set[int] = set()
    if "relief" in layers:
        _relief(conn, region, prepared, cut, objects)
    if layers & {"roads", "railways"}:
        _transportation(conn, region, prepared, cut, layers, objects)
    if "water" in layers:
        _water(conn, region, prepared, cut, objects)
    for objectclass, (_, _, layer, _, _) in _FEATURE_TABLES.items():
        if layer in layers:
            _feature_objects(conn, region, prepared, cut, objectclass, objects, implicit_ids)
    _add_generic_attributes(conn, objects)
    return ClipResult(region, building_ids, objects, read_prototypes(conn, implicit_ids))


def clip_envelope(conn: Connection, result: ClipResult) -> tuple[float, ...] | None:
    """(minx, miny, minz, maxx, maxy, maxz) of everything in the clip, storage CRS."""
    blocks: list[np.ndarray] = []
    building_box = read_envelope_3d(conn, result.building_ids)
    if building_box:
        blocks.append(np.asarray([building_box[:3], building_box[3:]]))
    for item in result.objects.values():
        polygons = list(item.surfaces)
        if item.implicit is not None and item.implicit.prototype in result.prototypes:
            polygons += place_prototype(result.prototypes[item.implicit.prototype].polygons,
                                        item.implicit.matrix, item.implicit.reference)
        blocks.extend(ring_array(polygon.exterior) for polygon in polygons)
        blocks.extend(ring_array(line) for line in item.lines)
        blocks.extend(ring_array(point) for point in item.points)
    if not blocks:
        return None
    points = np.vstack([block[:, :3] for block in blocks])
    return (*[float(v) for v in points.min(axis=0)], *[float(v) for v in points.max(axis=0)])


def top_level_gmlids(conn: Connection, result: ClipResult) -> dict[str, list[str]]:
    """gml:ids of the clip's top-level objects per layer (buildings, ReliefFeatures, Roads,
    Railways, WaterBodies, trees, ...): the names the Importer/Exporter VIS tiles use."""
    gmlids: dict[str, list[str]] = defaultdict(list)
    for chunk in _chunks(result.building_ids):
        sql = text("SELECT gmlid FROM cityobject WHERE id IN :ids ORDER BY id").bindparams(bindparam("ids", expanding=True))
        gmlids["buildings"].extend(row.gmlid for row in conn.execute(sql, {"ids": chunk}))
    for item in result.roots():
        gmlids[item.layer].append(item.gmlid)
    return {layer: sorted(set(values)) for layer, values in gmlids.items()}
