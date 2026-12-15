"""GeoJSON (RFC 7946) of a clip: one Feature per city object, longitude/latitude in EPSG:4326
with the height in metres as the third coordinate (as stored, orthometric).

- `object_class` is the CityGML class (Building, TINRelief, TrafficArea, ...); `class`, `function`
  and `usage` are the object's own CityGML attributes.
- Buildings: MultiPolygon Z of their wall, roof and ground surfaces (lowest LoD stored);
  windows and doors are features of their own (`object_class` Window / Door, `parent` = building).
- Relief components, traffic areas, water surfaces: MultiPolygon Z (cut at the polygon).
- Railways (network) and transit routes: MultiLineString Z.
- Trees, lamps, stops and other implicit objects: their prototype placed in the world, as
  MultiPolygon Z, plus `reference_point`.
- Roads, ReliefFeatures and WaterBodies hold no geometry of their own: their surfaces are
  child features (`parent`), and the parent is a feature with `geometry: null`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np
from shapely.geometry import LineString, Polygon
from sqlalchemy import Connection

from app.citydb.buildings import read_buildings, read_generic_attributes
from app.citydb.geometry import read_openings, read_surfaces
from app.clip.geometry import place_prototype
from app.clip.region import transformer
from app.clip.store import ClipObject, ClipResult
from app.exporters.geojson import json_value

_NAME_SEPARATOR = "--/\\--"
_BUILDING_FIELDS = ("class", "function", "usage", "year_of_construction", "roof_type", "measured_height",
                    "storeys_above_ground", "storeys_below_ground")


class _Projector:
    def __init__(self, srid: int):
        self._transform = transformer(srid, 4326).transform

    def points(self, coordinates: Any) -> list[list[float]]:
        array = np.asarray(coordinates, dtype=float)
        if array.ndim == 1:
            array = array[None, :]
        if len(array) == 1:  # pyproj wants scalars, not 1-element arrays
            lon, lat = (np.atleast_1d(value) for value in self._transform(float(array[0, 0]), float(array[0, 1])))
        else:
            lon, lat = self._transform(array[:, 0], array[:, 1])
        z = array[:, 2] if array.shape[1] > 2 else np.zeros(len(array))
        return [[round(float(a), 8), round(float(b), 8), round(float(c), 3)] for a, b, c in zip(lon, lat, z)]

    def polygon(self, polygon: Polygon) -> list[list[list[float]]]:
        return [self.points(polygon.exterior.coords), *[self.points(ring.coords) for ring in polygon.interiors]]

    def multi_polygon(self, polygons: Sequence[Polygon]) -> dict[str, Any] | None:
        if not polygons:
            return None
        return {"type": "MultiPolygon", "coordinates": [self.polygon(p) for p in polygons]}

    def multi_line(self, lines: Sequence[LineString]) -> dict[str, Any] | None:
        if not lines:
            return None
        return {"type": "MultiLineString", "coordinates": [self.points(line.coords) for line in lines]}


def _properties(item: ClipObject, objects: dict[int, ClipObject]) -> dict[str, Any]:
    properties: dict[str, Any] = {"id": item.gmlid, "object_class": item.cls, "layer": item.layer}
    if item.lineage:
        properties["lineage"] = item.lineage
    if item.name:
        properties["name"] = item.name.replace(_NAME_SEPARATOR, "; ")
    if item.description:
        properties["description"] = item.description
    if item.lod is not None:
        properties["lod"] = item.lod
    if item.parent is not None and item.parent in objects:
        properties["parent"] = objects[item.parent].gmlid
    if item.children:
        properties["children"] = [objects[c].gmlid for c in item.children if c in objects]
    if item.cut:
        properties["clipped"] = True
    for key, value in item.attributes.items():
        properties.setdefault(key, value)
    for attribute in item.generic:
        if attribute["value"] is not None:
            properties.setdefault(attribute["name"], json_value(attribute["value"]))
    return properties


def _object_feature(item: ClipObject, result: ClipResult, projector: _Projector) -> dict[str, Any]:
    properties = _properties(item, result.objects)
    parts: list[dict[str, Any]] = []
    surfaces = list(item.surfaces)
    if item.implicit is not None:
        prototype = result.prototypes.get(item.implicit.prototype)
        if prototype is not None:
            surfaces += place_prototype(prototype.polygons, item.implicit.matrix, item.implicit.reference)
            properties["prototype"] = prototype.gmlid
        properties["reference_point"] = projector.points(item.implicit.reference)[0]
    if (geometry := projector.multi_polygon(surfaces)) is not None:
        parts.append(geometry)
    if (geometry := projector.multi_line(item.lines)) is not None:
        parts.append(geometry)
    if item.points:
        parts.append({"type": "MultiPoint", "coordinates": [projector.points(p.coords)[0] for p in item.points]})
    geometry = parts[0] if len(parts) == 1 else ({"type": "GeometryCollection", "geometries": parts} if parts else None)
    return {"type": "Feature", "id": item.gmlid, "geometry": geometry, "properties": properties}


def _lowest_lod(items: Sequence[Any]) -> list[Any]:
    chosen: dict[int, Any] = {}
    for item in items:
        current = chosen.get(item.id)
        if current is None or item.lod < current.lod:
            chosen[item.id] = item
    return list(chosen.values())


def _building_features(conn: Connection, building_ids: Sequence[int], projector: _Projector) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for start in range(0, len(building_ids), 200):
        ids = list(building_ids[start : start + 200])
        buildings = read_buildings(conn, ids)
        surfaces: dict[int, list] = {}
        for surface in _lowest_lod(read_surfaces(conn, ids)):
            surfaces.setdefault(surface.building_id, []).append(surface)
        openings: dict[int, list] = {}
        for opening in _lowest_lod(read_openings(conn, ids)):
            openings.setdefault(opening.building_id, []).append(opening)
        generic = read_generic_attributes(conn, ids)
        for building in buildings:
            building_id = building["id"]
            properties: dict[str, Any] = {"id": building["gmlid"], "object_class": "Building", "layer": "buildings"}
            if building.get("name"):
                properties["name"] = building["name"]
            for field in _BUILDING_FIELDS:
                value = json_value(building.get(field))
                if value is not None:
                    properties[field] = value
            for attribute in generic.get(building_id, []):
                if attribute["value"] is not None:
                    properties.setdefault(attribute["name"], json_value(attribute["value"]))
            polygons = [part.polygon for surface in surfaces.get(building_id, []) for part in surface.polygons]
            features.append({"type": "Feature", "id": building["gmlid"],
                             "geometry": projector.multi_polygon(polygons), "properties": properties})
            for opening in openings.get(building_id, []):
                features.append({
                    "type": "Feature",
                    "id": opening.gmlid or f"opening_{opening.id}",
                    "geometry": projector.multi_polygon([part.polygon for part in opening.polygons]),
                    "properties": {"id": opening.gmlid, "object_class": opening.element, "layer": "buildings",
                                   "lod": opening.lod, "parent": building["gmlid"]},
                })
    return features


def build_geojson(conn: Connection, result: ClipResult, summary: dict[str, Any]) -> dict[str, Any]:
    projector = _Projector(result.region.srid)
    features = _building_features(conn, result.building_ids, projector)
    features += [_object_feature(item, result, projector) for item in result.objects.values()]
    return {"type": "FeatureCollection", "clip": summary, "features": features}
