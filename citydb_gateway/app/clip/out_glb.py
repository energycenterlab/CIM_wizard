"""GLB (binary glTF 2.0) of a clip, for 3D tools (Blender, three.js, Cesium as a model).

Coordinates are metres in a local frame: glTF is y-up, so x = east, y = up, z = south, measured
from `asset.extras.origin` (EPSG:32632 easting, northing, height). Add the origin back to get
storage coordinates. Every city object is one node named with its gml:id; `extras` hold the
CityGML class (`object_class`), layer, lineage and main attributes. Implicit objects (trees, lamps, stops) share one mesh
per prototype and are placed by the node matrix. Polygons are triangulated with earcut; curves
(rail network, transit routes) are LINES primitives. Materials are flat colours per class.
"""

from __future__ import annotations

import json
import struct
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np
from shapely.geometry import LineString, Polygon
from sqlalchemy import Connection

from app.citydb.buildings import read_buildings
from app.citydb.geometry import read_openings, read_surfaces
from app.clip.geometry import newell_normal, ring_array, triangulate
from app.clip.store import ClipObject, ClipResult
from app.exporters.geojson import json_value

# name: (rgba, )
MATERIALS: dict[str, tuple[float, float, float, float]] = {
    "RoofSurface": (0.72, 0.32, 0.26, 1.0),
    "WallSurface": (0.92, 0.89, 0.83, 1.0),
    "GroundSurface": (0.45, 0.45, 0.45, 1.0),
    "OuterCeilingSurface": (0.85, 0.82, 0.76, 1.0),
    "OuterFloorSurface": (0.72, 0.32, 0.26, 1.0),
    "FloorSurface": (0.70, 0.68, 0.64, 1.0),
    "Window": (0.45, 0.65, 0.85, 1.0),
    "Door": (0.45, 0.30, 0.20, 1.0),
    "TINRelief": (0.58, 0.66, 0.44, 1.0),
    "Road": (0.36, 0.36, 0.38, 1.0),
    "Railway": (0.48, 0.40, 0.33, 1.0),
    "WaterBody": (0.25, 0.50, 0.80, 1.0),
    "SolitaryVegetationObject": (0.27, 0.55, 0.22, 1.0),
    "CityFurniture": (0.26, 0.26, 0.30, 1.0),
    "GenericCityObject": (0.92, 0.55, 0.15, 1.0),
}
_LAYER_MATERIAL = {"roads": "Road", "railways": "Railway", "water": "WaterBody", "relief": "TINRelief"}
_FLOAT, _UINT = 5126, 5125
_ARRAY_BUFFER, _ELEMENT_ARRAY_BUFFER = 34962, 34963
_TRIANGLES, _LINES = 4, 1


def _to_local(points: np.ndarray, origin: np.ndarray) -> np.ndarray:
    """Storage (E, N, H) -> glTF (x = E, y = H, z = -N), relative to the origin."""
    shifted = points[:, :3] - origin
    return np.column_stack([shifted[:, 0], shifted[:, 2], -shifted[:, 1]])


_Z_UP_TO_Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)


class _Primitive:
    def __init__(self, mode: int = _TRIANGLES):
        self.mode = mode
        self.positions: list[np.ndarray] = []
        self.normals: list[np.ndarray] = []
        self.indices: list[np.ndarray] = []
        self.count = 0

    def add_polygon(self, polygon: Polygon, transform) -> None:  # noqa: ANN001 - points -> local
        vertices, triangles = triangulate(polygon)
        if not len(triangles):
            return
        local = transform(vertices)
        normal = newell_normal(local)
        length = np.linalg.norm(normal)
        normal = normal / length if length else np.array([0.0, 1.0, 0.0])
        self.positions.append(local)
        self.normals.append(np.tile(normal, (len(local), 1)))
        self.indices.append(triangles.astype(np.uint32) + self.count)
        self.count += len(local)

    def add_line(self, line: LineString, transform) -> None:  # noqa: ANN001
        local = transform(ring_array(line))
        if len(local) < 2:
            return
        self.positions.append(local)
        pairs = np.column_stack([np.arange(len(local) - 1), np.arange(1, len(local))]).astype(np.uint32)
        self.indices.append(pairs + self.count)
        self.count += len(local)

    @property
    def empty(self) -> bool:
        return self.count == 0


class _GltfBuilder:
    def __init__(self, origin: np.ndarray):
        self.origin = origin
        self.binary = bytearray()
        self.gltf: dict[str, Any] = {
            "asset": {"version": "2.0", "generator": "citydb_gateway clip"},
            "scene": 0, "scenes": [{"name": "clip", "nodes": []}], "nodes": [], "meshes": [],
            "materials": [], "accessors": [], "bufferViews": [], "buffers": [],
        }
        self._material_index: dict[str, int] = {}

    def local(self, points: np.ndarray) -> np.ndarray:
        return _to_local(points, self.origin)

    def material(self, name: str) -> int:
        if name not in self._material_index:
            self._material_index[name] = len(self.gltf["materials"])
            self.gltf["materials"].append({
                "name": name,
                "pbrMetallicRoughness": {"baseColorFactor": list(MATERIALS.get(name, (0.8, 0.8, 0.8, 1.0))),
                                         "metallicFactor": 0.0, "roughnessFactor": 0.9},
                "doubleSided": True,
            })
        return self._material_index[name]

    def _view(self, data: bytes, target: int) -> int:
        while len(self.binary) % 4:
            self.binary.append(0)
        self.gltf["bufferViews"].append({"buffer": 0, "byteOffset": len(self.binary), "byteLength": len(data), "target": target})
        self.binary.extend(data)
        return len(self.gltf["bufferViews"]) - 1

    def _accessor(self, array: np.ndarray, component: int, kind: str, target: int, bounds: bool = False) -> int:
        data = array.astype(np.float32 if component == _FLOAT else np.uint32)
        accessor: dict[str, Any] = {"bufferView": self._view(data.tobytes(), target), "componentType": component,
                                    "count": int(len(data) if kind != "SCALAR" else data.size), "type": kind}
        if bounds:
            accessor["min"] = [float(v) for v in data.min(axis=0)]
            accessor["max"] = [float(v) for v in data.max(axis=0)]
        self.gltf["accessors"].append(accessor)
        return len(self.gltf["accessors"]) - 1

    def mesh(self, name: str, primitives: dict[str, _Primitive]) -> int | None:
        entries = []
        for material, primitive in primitives.items():
            if primitive.empty:
                continue
            attributes = {"POSITION": self._accessor(np.vstack(primitive.positions), _FLOAT, "VEC3", _ARRAY_BUFFER, True)}
            if primitive.normals:
                attributes["NORMAL"] = self._accessor(np.vstack(primitive.normals), _FLOAT, "VEC3", _ARRAY_BUFFER)
            indices = self._accessor(np.concatenate([i.ravel() for i in primitive.indices]), _UINT, "SCALAR", _ELEMENT_ARRAY_BUFFER)
            entries.append({"attributes": attributes, "indices": indices, "material": self.material(material.split("|")[0]), "mode": primitive.mode})
        if not entries:
            return None
        self.gltf["meshes"].append({"name": name, "primitives": entries})
        return len(self.gltf["meshes"]) - 1

    def node(self, name: str, mesh: int | None, extras: dict[str, Any], matrix: np.ndarray | None = None) -> None:
        node: dict[str, Any] = {"name": name, "extras": extras}
        if mesh is not None:
            node["mesh"] = mesh
        if matrix is not None:
            node["matrix"] = [float(v) for v in matrix.T.ravel()]  # glTF is column-major
        self.gltf["scenes"][0]["nodes"].append(len(self.gltf["nodes"]))
        self.gltf["nodes"].append(node)

    def to_bytes(self) -> bytes:
        while len(self.binary) % 4:
            self.binary.append(0)
        self.gltf["buffers"] = [{"byteLength": len(self.binary)}]
        for key in ("meshes", "materials", "accessors", "bufferViews"):
            if not self.gltf[key]:
                del self.gltf[key]
        if not self.binary:
            del self.gltf["buffers"]
        document = json.dumps(self.gltf, separators=(",", ":")).encode("utf-8")
        document += b" " * (-len(document) % 4)
        chunks = struct.pack("<I4s", len(document), b"JSON") + document
        if self.binary:
            chunks += struct.pack("<I4s", len(self.binary), b"BIN\x00") + bytes(self.binary)
        return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


def _extras(item: ClipObject, objects: dict[int, ClipObject]) -> dict[str, Any]:
    extras: dict[str, Any] = {"id": item.gmlid, "object_class": item.cls, "layer": item.layer}
    if item.lineage:
        extras["lineage"] = item.lineage
    if item.parent in objects:
        extras["parent"] = objects[item.parent].gmlid
    if item.cut:
        extras["clipped"] = True
    for key, value in item.attributes.items():
        extras.setdefault(key, value)
    for attribute in item.generic:
        if attribute["value"] is not None:
            extras.setdefault(attribute["name"], json_value(attribute["value"]))
    return extras


def _buildings(builder: _GltfBuilder, conn: Connection, building_ids: Sequence[int]) -> None:
    for start in range(0, len(building_ids), 200):
        ids = list(building_ids[start : start + 200])
        surfaces: dict[int, dict[int, Any]] = defaultdict(dict)
        for surface in read_surfaces(conn, ids):
            current = surfaces[surface.building_id].get(surface.id)
            if current is None or surface.lod < current.lod:
                surfaces[surface.building_id][surface.id] = surface
        openings: dict[int, dict[int, Any]] = defaultdict(dict)
        for opening in read_openings(conn, ids):
            current = openings[opening.building_id].get(opening.id)
            if current is None or opening.lod < current.lod:
                openings[opening.building_id][opening.id] = opening
        for building in read_buildings(conn, ids):
            primitives: dict[str, _Primitive] = defaultdict(_Primitive)
            for item in [*surfaces[building["id"]].values(), *openings[building["id"]].values()]:
                for part in item.polygons:
                    primitives[item.element].add_polygon(part.polygon, builder.local)
            extras = {"id": building["gmlid"], "object_class": "Building", "layer": "buildings"}
            for key in ("class", "function", "year_of_construction", "measured_height", "storeys_above_ground"):
                value = json_value(building.get(key))
                if value is not None:
                    extras[key] = value
            builder.node(building["gmlid"], builder.mesh(building["gmlid"], primitives), extras)


def build_glb(conn: Connection, result: ClipResult, origin: Sequence[float], extras: dict[str, Any] | None = None) -> bytes:
    """One GLB of everything in `result`, in the local frame of `origin` ([E, N, H], storage CRS).
    The clip endpoints build one GLB per layer, all with the clip's origin, so they line up."""
    origin = np.asarray(origin, dtype=float)
    builder = _GltfBuilder(origin)
    builder.gltf["asset"]["extras"] = {
        "crs": f"EPSG:{result.region.srid}",
        "origin": [float(v) for v in origin],
        "axes": "metres from origin: x = east, y = up, z = south",
        **(extras or {}),
    }
    _buildings(builder, conn, result.building_ids)
    prototype_meshes: dict[int, int | None] = {}
    for item in result.objects.values():
        material = _LAYER_MATERIAL.get(item.layer, item.cls)
        primitives: dict[str, _Primitive] = defaultdict(_Primitive)
        for polygon in item.surfaces:
            primitives[material].add_polygon(polygon, builder.local)
        if item.lines:
            lines = primitives.setdefault(f"{material}|lines", _Primitive(_LINES))
            for line in item.lines:
                lines.add_line(line, builder.local)
        mesh = builder.mesh(item.gmlid, primitives) if primitives else None
        if item.implicit is None:
            builder.node(item.gmlid, mesh, _extras(item, result.objects))
            continue
        prototype_id = item.implicit.prototype
        if prototype_id not in prototype_meshes:
            prototype = result.prototypes.get(prototype_id)
            proto_primitives: dict[str, _Primitive] = defaultdict(_Primitive)
            for polygon in prototype.polygons if prototype else []:
                proto_primitives[item.cls].add_polygon(polygon, lambda points: points[:, :3])
            prototype_meshes[prototype_id] = builder.mesh(prototype.gmlid if prototype else str(prototype_id), proto_primitives)
        translation = np.eye(4)
        translation[:3, 3] = np.asarray(item.implicit.reference) - origin
        matrix = _Z_UP_TO_Y_UP @ translation @ item.implicit.matrix
        builder.node(item.gmlid, prototype_meshes[prototype_id], _extras(item, result.objects), matrix)
    return builder.to_bytes()


def clip_origin(result: ClipResult, envelope: Sequence[float] | None) -> list[float]:
    """Shared GLB origin of a clip: the polygon centre, at the lowest height in the clip (whole metres)."""
    centre = result.region.storage.centroid
    height = float(np.floor(envelope[2])) if envelope else 0.0
    return [round(centre.x, 3), round(centre.y, 3), height]
