"""CityJSON 2.0 of a clip, in the storage CRS, vertices quantised to millimetres.

- Buildings: the export writer (app/exporters/cityjson.py), with the optional Energy ADE extension.
- Relief: one `TINRelief` per relief component (CompositeSurface of triangles). CityJSON has no
  ReliefFeature; its gml:id is kept in the attribute `reliefFeature`.
- Roads and railways: `Road` / `Railway` with a MultiSurface whose semantic surfaces are the
  traffic areas (`TrafficArea` / `AuxiliaryTrafficArea`, with their id, function and
  surfaceMaterial), plus the LoD0 network as a MultiLineString.
- Water: `WaterBody` with WaterSurface / WaterGroundSurface / WaterClosureSurface semantics.
- Trees, city furniture, generic objects: `GeometryInstance` of a template in
  `geometry-templates` (the prototype), or their own MultiSurface / MultiLineString.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shapely.geometry import LineString, Polygon
from sqlalchemy import Engine

from app.clip.store import ClipObject, ClipResult
from app.exporters.citygml import AdeWriter, IdRegistry, load_batch
from app.exporters.cityjson import (
    CITYJSON_VERSION,
    EXTENSION_NAME,
    EXTENSION_VERSION,
    SCALE,
    VertexPool,
    add_building_batch,
    polygon_boundary,
    uses_extension,
)

_NAME_SEPARATOR = "--/\\--"
_TRAFFIC = ("TrafficArea", "AuxiliaryTrafficArea")
_ATTRIBUTE_NAMES = {
    "class": "class", "function": "function", "usage": "usage", "species": "species",
    "height": "height", "trunk_diameter": "trunkDiameter", "crown_diameter": "crownDiameter",
    "surface_material": "surfaceMaterial", "water_level": "waterLevel",
}


def _attributes(item: ClipObject) -> dict[str, Any]:
    attributes: dict[str, Any] = {}
    if item.name:
        attributes["name"] = item.name.replace(_NAME_SEPARATOR, "; ")
    if item.description:
        attributes["description"] = item.description
    for key, value in item.attributes.items():
        if key in _ATTRIBUTE_NAMES and value is not None:
            attributes[_ATTRIBUTE_NAMES[key]] = value
    if item.lineage:
        attributes["citydb_lineage"] = item.lineage
    if item.cut:
        attributes["clipped"] = True
    for attribute in item.generic:
        if attribute["value"] is not None and attribute["name"] not in attributes:
            attributes[attribute["name"]] = attribute["value"]
    return attributes


def _line(line: LineString, pool: VertexPool) -> list[int] | None:
    indices: list[int] = []
    for point in line.coords:
        index = pool.add(point)
        if not indices or indices[-1] != index:
            indices.append(index)
    return indices if len(indices) >= 2 else None


def _surfaces(polygons: Sequence[Polygon], pool: VertexPool) -> list[list[list[int]]]:
    return [boundary for polygon in polygons if (boundary := polygon_boundary(polygon, pool))]


class _Builder:
    def __init__(self, result: ClipResult, pool: VertexPool, ids: IdRegistry):
        self.result = result
        self.pool = pool
        self.ids = ids
        self.city_objects: dict[str, Any] = {}
        self.templates: list[dict[str, Any]] = []
        self.template_vertices: list[list[float]] = []
        self._template_index: dict[int, int] = {}

    def _template(self, prototype_id: int) -> int | None:
        if prototype_id in self._template_index:
            return self._template_index[prototype_id]
        prototype = self.result.prototypes.get(prototype_id)
        if prototype is None or not prototype.polygons:
            return None
        index_of: dict[tuple[float, float, float], int] = {}
        boundaries = []
        for polygon in prototype.polygons:
            rings = []
            for ring in [polygon.exterior, *polygon.interiors]:
                indices = []
                for point in list(ring.coords)[:-1]:
                    key = tuple(round(float(value), 4) for value in (*point[:2], point[2] if len(point) > 2 else 0.0))
                    if key not in index_of:
                        index_of[key] = len(self.template_vertices)
                        self.template_vertices.append(list(key))
                    if not indices or indices[-1] != index_of[key]:
                        indices.append(index_of[key])
                if len(indices) >= 3 and len(set(indices)) == len(indices):
                    rings.append(indices)
            if rings:
                boundaries.append(rings)
        self._template_index[prototype_id] = len(self.templates)
        self.templates.append({"type": "MultiSurface", "lod": "2", "boundaries": boundaries})
        return self._template_index[prototype_id]

    def _own_geometry(self, item: ClipObject) -> list[dict[str, Any]]:
        lod = str(item.lod if item.lod is not None else 2)
        geometry: list[dict[str, Any]] = []
        if item.surfaces:
            boundaries = _surfaces(item.surfaces, self.pool)
            if boundaries:
                kind = "CompositeSurface" if item.cls == "TINRelief" else "MultiSurface"
                geometry.append({"type": kind, "lod": lod, "boundaries": boundaries})
        lines = [indices for line in item.lines if (indices := _line(line, self.pool))]
        if lines:
            geometry.append({"type": "MultiLineString", "lod": "0" if item.cls in ("Railway", "Road") else lod, "boundaries": lines})
        if item.points:
            geometry.append({"type": "MultiPoint", "lod": lod, "boundaries": [self.pool.add(p.coords[0]) for p in item.points]})
        if item.implicit is not None:
            template = self._template(item.implicit.prototype)
            if template is not None:
                geometry.append({
                    "type": "GeometryInstance",
                    "template": template,
                    "boundaries": [self.pool.add(item.implicit.reference)],
                    "transformationMatrix": [float(value) for value in item.implicit.matrix.ravel()],
                })
        return geometry

    def _semantic_children(self, item: ClipObject, kinds: Sequence[str]) -> dict[str, Any] | None:
        """One MultiSurface of the children (traffic areas, water boundaries) with their semantics."""
        boundaries, surfaces, values = [], [], []
        lods = set()
        for child_id in item.children:
            child = self.result.objects.get(child_id)
            if child is None or child.cls not in kinds:
                continue
            child_boundaries = _surfaces(child.surfaces, self.pool)
            if not child_boundaries:
                continue
            semantic = {"type": child.cls, "id": child.gmlid}
            for key in ("function", "usage", "class", "surface_material", "water_level"):
                if child.attributes.get(key) is not None:
                    semantic[_ATTRIBUTE_NAMES[key]] = child.attributes[key]
            if child.cut:
                semantic["clipped"] = True
            values.extend([len(surfaces)] * len(child_boundaries))
            surfaces.append(semantic)
            boundaries.extend(child_boundaries)
            lods.add(child.lod or 2)
        if not boundaries:
            return None
        return {"type": "MultiSurface", "lod": str(max(lods)), "boundaries": boundaries,
                "semantics": {"surfaces": surfaces, "values": values}}

    def add(self, item: ClipObject, extra_attributes: dict[str, Any] | None = None) -> None:
        if item.cls == "ReliefFeature":
            for child_id in item.children:
                child = self.result.objects.get(child_id)
                if child is not None:
                    self.add(child, {"reliefFeature": item.gmlid})
            return
        key = self.ids.claim_or_fallback(item.gmlid, f"{item.cls.lower()}_{item.id}")
        city_object: dict[str, Any] = {"type": item.cls}
        attributes = _attributes(item) | (extra_attributes or {})
        if attributes:
            city_object["attributes"] = attributes
        geometry = self._own_geometry(item)
        children_kinds = {"Road": _TRAFFIC, "Railway": _TRAFFIC, "Track": _TRAFFIC, "Square": _TRAFFIC,
                          "WaterBody": ("WaterSurface", "WaterGroundSurface", "WaterClosureSurface")}.get(item.cls)
        if children_kinds:
            semantic = self._semantic_children(item, children_kinds)
            if semantic:
                geometry.append(semantic)
        if item.cls == "Square":
            city_object["type"] = "TransportSquare"
        if geometry:
            city_object["geometry"] = geometry
        self.city_objects[key] = city_object


def build_cityjson(
    engine: Engine,
    result: ClipResult,
    srid: int,
    envelope: Sequence[float] | None,
    ade: AdeWriter | None = None,
    extension_url: str = "",
    batch_size: int = 200,
) -> dict[str, Any]:
    pool = VertexPool(envelope[:3] if envelope else (0.0, 0.0, 0.0))
    ids = IdRegistry()
    builder = _Builder(result, pool, ids)
    libraries: dict[str, Any] = {}
    with engine.connect() as conn:
        for start in range(0, len(result.building_ids), batch_size):
            batch = load_batch(conn, result.building_ids[start : start + batch_size], ade)
            add_building_batch(batch, pool, builder.city_objects, libraries, ids, ade)
    for item in result.roots():
        builder.add(item)
    document: dict[str, Any] = {
        "type": "CityJSON",
        "version": CITYJSON_VERSION,
        "transform": {"scale": [SCALE, SCALE, SCALE], "translate": pool.translate},
        "metadata": {"referenceSystem": f"https://www.opengis.net/def/crs/EPSG/0/{srid}"},
        "CityObjects": builder.city_objects,
        "vertices": pool.vertices,
    }
    if envelope:
        document["metadata"]["geographicalExtent"] = [float(value) for value in envelope]
    if builder.templates:
        document["geometry-templates"] = {"templates": builder.templates, "vertices-templates": builder.template_vertices}
    if libraries:
        document["+Energy-libraries"] = libraries
    if uses_extension(document):
        document["extensions"] = {EXTENSION_NAME: {"url": extension_url, "version": EXTENSION_VERSION}}
    return document
