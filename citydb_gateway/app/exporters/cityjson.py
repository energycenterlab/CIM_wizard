"""CityJSON 2.0 export of buildings, in the storage SRS, with the Energy ADE as an extension.

Core model (valid against the official CityJSON 2.0 schema):
- one `Building` per building; attributes from the building row plus generic attributes;
- a LoD2 MultiSurface (and LoD3/LoD4 where stored) with one semantic object per
  thematic surface (RoofSurface, WallSurface, GroundSurface, ...; ADE classes such as
  a PartyWallSurface become `+Energy-PartyWallSurface`);
- openings in a separate MultiSurface of their own LoD with `Window`/`Door` semantics;
- vertices quantised to millimetres (`transform.scale` 0.001) and deduplicated.

Energy ADE (when `ade=True` and the database holds ng3 rows): the nrg3 elements that
app.exporters.citygml_ade writes for CityGML are turned into JSON. Building-level
properties become `+Energy-*` Building attributes; zones, units, devices, certificates
and other ADE features become `+Energy-<Type>` CityObjects with the building as parent;
libraries go into the `+Energy-libraries` root property. The extension file is
schemas/cityjson/energy-ade3-gateway.ext.json. Boundary-surface ADE properties are
CityGML-only for now.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from lxml import etree
from shapely.geometry import Polygon
from sqlalchemy import Engine

from app.citydb.geometry import BoundarySurface, BuildingOpening
from app.exporters.citygml import AdeWriter, IdRegistry, load_batch

CITYJSON_VERSION = "2.0"
SCALE = 0.001
EXTENSION_NAME = "EnergyADE3"
EXTENSION_FILE = "energy-ade3-gateway.ext.json"
EXTENSION_VERSION = "0.2"
GML_NS = "http://www.opengis.net/gml"
GML_ID = f"{{{GML_NS}}}id"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_KEPT_GML = {"name", "description"}


class VertexPool:
    """Quantised, deduplicated vertex list shared by every object of one document."""

    def __init__(self, translate: Sequence[float]):
        self.translate = [float(value) for value in translate]
        self._index: dict[tuple[int, int, int], int] = {}
        self.vertices: list[list[int]] = []

    def add(self, point: Sequence[float]) -> int:
        key = tuple(round((float(point[axis]) - self.translate[axis]) / SCALE) for axis in range(3))
        index = self._index.get(key)
        if index is None:
            index = len(self.vertices)
            self._index[key] = index
            self.vertices.append(list(key))
        return index


def _ring(coordinates: Sequence[Sequence[float]], pool: VertexPool) -> list[int]:
    """Vertex indices of a ring, without the closing point, repeats created by quantising,
    or spikes (A, B, A) that quantising can produce."""
    indices: list[int] = []
    for point in list(coordinates)[:-1]:
        index = pool.add(point)
        if not indices or indices[-1] != index:
            indices.append(index)
    if len(indices) > 1 and indices[0] == indices[-1]:
        indices.pop()
    changed = True
    while changed and len(indices) >= 3:
        changed = False
        for position in range(len(indices)):
            before = indices[position - 1]
            after = indices[(position + 1) % len(indices)]
            if before == after:
                del indices[position]
                del indices[position % len(indices)]
                changed = True
                break
    return indices


def _usable(ring: list[int]) -> bool:
    return len(ring) >= 3 and len(ring) == len(set(ring))


def polygon_boundary(polygon: Polygon, pool: VertexPool) -> list[list[int]] | None:
    """[[exterior], [hole], ...] or None when the exterior collapses or self-touches after
    millimetre quantisation (CityJSON forbids repeated vertices in a ring)."""
    exterior = _ring(polygon.exterior.coords, pool)
    if not _usable(exterior):
        return None
    holes = [_ring(interior.coords, pool) for interior in polygon.interiors]
    return [exterior, *[hole for hole in holes if _usable(hole)]]


def _semantic_type(element: str, objectclass_id: int, ade_surface_name: str | None) -> str:
    if objectclass_id >= 10000 and ade_surface_name:
        return f"+Energy-{ade_surface_name}"
    return element


def _multi_surface(
    lod: int, items: Sequence[BoundarySurface | BuildingOpening], pool: VertexPool, ade_names: dict[int, str]
) -> dict[str, Any] | None:
    boundaries: list[list[list[int]]] = []
    semantic_surfaces: list[dict[str, Any]] = []
    values: list[int] = []
    for item in items:
        item_boundaries = [boundary for part in item.polygons if (boundary := polygon_boundary(part.polygon, pool))]
        if not item_boundaries:
            continue
        semantic_index = len(semantic_surfaces)
        semantic_surfaces.append({"type": _semantic_type(item.element, item.objectclass_id, ade_names.get(item.objectclass_id))})
        boundaries.extend(item_boundaries)
        values.extend([semantic_index] * len(item_boundaries))
    if not boundaries:
        return None
    return {
        "type": "MultiSurface",
        "lod": str(lod),
        "boundaries": boundaries,
        "semantics": {"surfaces": semantic_surfaces, "values": values},
    }


def _year(value: Any) -> int | None:
    return value.year if value else None


def building_attributes(building: dict[str, Any], generic_attributes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    core = {
        "name": building.get("name"),
        "class": building.get("class"),
        "function": building.get("function"),
        "usage": building.get("usage"),
        "yearOfConstruction": _year(building.get("year_of_construction")),
        "yearOfDemolition": _year(building.get("year_of_demolition")),
        "roofType": building.get("roof_type"),
        "measuredHeight": float(building["measured_height"]) if building.get("measured_height") is not None else None,
        "storeysAboveGround": int(building["storeys_above_ground"]) if building.get("storeys_above_ground") is not None else None,
        "storeysBelowGround": int(building["storeys_below_ground"]) if building.get("storeys_below_ground") is not None else None,
    }
    attributes = {key: value for key, value in core.items() if value is not None}
    for attribute in generic_attributes:
        if attribute["value"] is not None and attribute["name"] not in attributes:
            attributes[attribute["name"]] = attribute["value"]
    return attributes


def building_geometry(
    surfaces: Sequence[BoundarySurface], openings: Sequence[BuildingOpening], pool: VertexPool, ade_names: dict[int, str]
) -> list[dict[str, Any]]:
    by_lod: dict[int, list] = defaultdict(list)
    for surface in surfaces:
        by_lod[surface.lod].append(surface)
    opening_lods: dict[int, dict[int, BuildingOpening]] = defaultdict(dict)
    for opening in openings:
        opening_lods[opening.lod].setdefault(opening.id, opening)
    geometry = []
    for lod in sorted(by_lod):
        multi_surface = _multi_surface(lod, by_lod[lod], pool, ade_names)
        if multi_surface:
            geometry.append(multi_surface)
    for lod in sorted(opening_lods):
        multi_surface = _multi_surface(lod, list(opening_lods[lod].values()), pool, ade_names)
        if multi_surface:
            geometry.append(multi_surface)
    return geometry


# -- Energy ADE: nrg3 elements -> JSON -----------------------------------------------------


def _coerce(text: str | None) -> Any:
    if text is None:
        return None
    value = text.strip()
    if value in ("true", "false"):
        return value == "true"
    try:
        number = float(value)
    except ValueError:
        return value
    return int(number) if number.is_integer() and "." not in value and "e" not in value.lower() else number


def element_to_json(element: etree._Element) -> Any:
    """Generic, lossless-enough JSON for an nrg3 subtree. GML geometry is dropped (only
    gml:name/description kept); xlinks become {"href": "#id"}; uom/codeSpace/unit are kept."""
    namespace = etree.QName(element).namespace
    if namespace == GML_NS and etree.QName(element).localname not in _KEPT_GML:
        return None
    if element.get(XLINK_HREF):
        return {"href": element.get(XLINK_HREF)}
    attributes = {key: element.get(key) for key in ("uom", "codeSpace", "unit") if element.get(key)}
    if element.get(GML_ID):
        attributes["id"] = element.get(GML_ID)
    children = [child for child in element if isinstance(child.tag, str)]
    if not children:
        value = _coerce(element.text)
        return {"value": value, **attributes} if attributes else value
    if len(children) == 1 and not attributes and etree.QName(children[0]).localname[:1].isupper():
        converted = element_to_json(children[0])
        if isinstance(converted, dict):
            return {"type": etree.QName(children[0]).localname, **converted}
    grouped: dict[str, list[Any]] = defaultdict(list)
    for child in children:
        converted = element_to_json(child)
        if converted is not None:
            grouped[etree.QName(child).localname].append(converted)
    result: dict[str, Any] = dict(attributes)
    for key, values in grouped.items():
        result[key] = values[0] if len(values) == 1 else values
    return result


def _point_from(element: etree._Element) -> list[float] | None:
    position = element.find(f".//{{{GML_NS}}}pos")
    if position is None or not position.text:
        return None
    return [float(value) for value in position.text.split()]


def add_ade_content(
    building_key: str,
    building_object: dict[str, Any],
    ade_children: Sequence[etree._Element],
    city_objects: dict[str, Any],
) -> None:
    """Turn the nrg3 properties of one Building into attributes and child CityObjects."""
    attributes = building_object.setdefault("attributes", {})
    for child in ade_children:
        name = etree.QName(child).localname
        feature = next((item for item in child if isinstance(item.tag, str) and item.get(GML_ID)), None)
        linked = (child.get(XLINK_HREF) or "").lstrip("#")
        if feature is None and linked in city_objects:
            # a feature already written for another building: share it as a child
            _link(building_key, linked, building_object, city_objects)
            continue
        if feature is not None:
            child_id = feature.get(GML_ID)
            converted = element_to_json(feature) or {}
            converted.pop("id", None)
            city_objects[child_id] = {
                "type": f"+Energy-{etree.QName(feature).localname}",
                "attributes": converted,
                "parents": [building_key],
            }
            building_object.setdefault("children", []).append(child_id)
            continue
        if feature is None and linked:
            attributes.setdefault(f"+Energy-{name}", []).append({"href": f"#{linked}"})
            continue
        if name == "referencePoint":
            point = _point_from(child)
            if point:
                attributes["+Energy-referencePoint"] = point
            continue
        converted = element_to_json(child)
        key = f"+Energy-{name}"
        if converted is None:
            continue
        if name in _ARRAY_ATTRIBUTES:
            attributes.setdefault(key, []).append(converted)
        else:
            attributes[key] = converted


_ARRAY_ATTRIBUTES = {"bdgArea", "bdgHeight", "bdgVolume", "relatedTo", "suitability"}


def _link(parent_key: str, child_key: str, parent: dict[str, Any], city_objects: dict[str, Any]) -> None:
    children = parent.setdefault("children", [])
    if child_key not in children:
        children.append(child_key)
    parents = city_objects[child_key].setdefault("parents", [])
    if parent_key not in parents:
        parents.append(parent_key)


def add_building_batch(
    batch: Any,
    pool: VertexPool,
    city_objects: dict[str, Any],
    libraries: dict[str, Any],
    ids: IdRegistry,
    ade: AdeWriter | None,
) -> None:
    """Add one database batch of buildings (app.exporters.citygml.load_batch) to a document."""
    ade_names = _ade_surface_names(ade)
    for building in batch.buildings:
        building_id = building["id"]
        key = ids.claim_or_fallback(building["gmlid"], f"bldg_{building_id}")
        building_object: dict[str, Any] = {"type": "Building"}
        attributes = building_attributes(building, batch.generic_attributes.get(building_id, []))
        if attributes:
            building_object["attributes"] = attributes
        geometry = building_geometry(
            batch.surfaces.get(building_id, []), batch.openings.get(building_id, []), pool, ade_names
        )
        if geometry:
            building_object["geometry"] = geometry
        city_objects[key] = building_object
        if ade and batch.ade is not None:
            ade_children = ade.building_children(batch.ade, building_id, ids)
            add_ade_content(key, building_object, ade_children, city_objects)
    if ade:
        for member in ade.extra_members(batch.ade, ids):
            library = member[0]
            libraries[library.get(GML_ID)] = element_to_json(library)


def build_cityjson(
    engine: Engine,
    building_ids: Sequence[int],
    srid: int,
    envelope: Sequence[float] | None,
    ade: AdeWriter | None = None,
    batch_size: int = 200,
    extension_url: str = EXTENSION_FILE,
) -> dict[str, Any]:
    pool = VertexPool(envelope[:3] if envelope else (0.0, 0.0, 0.0))
    city_objects: dict[str, Any] = {}
    libraries: dict[str, Any] = {}
    ids = IdRegistry()
    with engine.connect() as conn:
        for start in range(0, len(building_ids), batch_size):
            batch = load_batch(conn, building_ids[start : start + batch_size], ade)
            add_building_batch(batch, pool, city_objects, libraries, ids, ade)

    document: dict[str, Any] = {
        "type": "CityJSON",
        "version": CITYJSON_VERSION,
        "transform": {"scale": [SCALE, SCALE, SCALE], "translate": pool.translate},
        "metadata": {"referenceSystem": f"https://www.opengis.net/def/crs/EPSG/0/{srid}"},
        "CityObjects": city_objects,
        "vertices": pool.vertices,
    }
    if envelope:
        document["metadata"]["geographicalExtent"] = [float(value) for value in envelope]
    if libraries:
        document["+Energy-libraries"] = libraries
    if uses_extension(document):
        document["extensions"] = {EXTENSION_NAME: {"url": extension_url, "version": EXTENSION_VERSION}}
    return document


def uses_extension(document: dict[str, Any]) -> bool:
    """True if any CityObject type, attribute, semantic surface or root property is a `+` extra."""
    if any(key.startswith("+") for key in document):
        return True
    for city_object in document.get("CityObjects", {}).values():
        if city_object["type"].startswith("+"):
            return True
        if any(key.startswith("+") for key in city_object.get("attributes", {})):
            return True
        for geometry in city_object.get("geometry", []):
            surfaces = geometry.get("semantics", {}).get("surfaces", [])
            if any(surface["type"].startswith("+") for surface in surfaces):
                return True
    return False


def _ade_surface_names(ade: AdeWriter | None) -> dict[int, str]:
    """objectclass id -> ADE surface element name (e.g. 11085 -> PartyWallSurface)."""
    mapping = getattr(ade, "_mapping", None)
    if mapping is None:
        return {}
    return {
        type_def.objectclass_id: type_def.element
        for type_def in mapping.types.values()
        if type_def.table == "thematic_surface" and type_def.objectclass_id
    }
