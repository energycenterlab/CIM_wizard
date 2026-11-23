"""CityJSON 2.0 validation in Python: a subset of what cjval checks, offline.

1. The official CityJSON 2.0 JSON schema (schemas/cityjson/2.0/cityjson.min.schema.json).
2. Extensions: every `+` CityObject type, Building attribute, semantic surface and root
   property must be declared in a local extension file, and its value must match the
   extension's schema. Extension files are looked up by file name in schemas/cityjson/
   only; nothing is fetched from the network.
3. References: vertex indices in range, parents/children present and symmetric.

Measured 2026-11-18: cjval is not installed here and `cjio validate` (0.10.1) fails with
"Can't extract `str` to `Vec`" in its cjvalpy binding, hence this module.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft7Validator

from app.settings import get_settings

try:  # Rust validator: the pure-Python one needed 387 s for a 2000-building document
    import jsonschema_rs
except ImportError:  # pragma: no cover - optional speed-up
    jsonschema_rs = None


@dataclass(frozen=True)
class CityJsonIssue:
    path: str
    message: str


@dataclass(frozen=True)
class CityJsonReport:
    valid: bool
    errors: tuple[CityJsonIssue, ...]
    truncated: bool


def schema_dir() -> Path:
    return get_settings().SCHEMA_DIR / "cityjson"


@lru_cache(maxsize=1)
def _core_schema() -> dict[str, Any]:
    return json.loads((schema_dir() / "2.0" / "cityjson.min.schema.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def core_validator():
    """jsonschema-rs when installed (fast), else jsonschema. Both expose iter_errors."""
    if jsonschema_rs is not None:
        return jsonschema_rs.Draft7Validator(_core_schema())
    return Draft7Validator(_core_schema())


def _core_errors(document: Any):
    for error in core_validator().iter_errors(document):
        path = getattr(error, "instance_path", None)
        if path is None:
            path = error.absolute_path
        yield _json_path(path), error.message


def load_extension(url: Any) -> dict[str, Any] | None:
    if not isinstance(url, str) or not url:
        return None
    return _load_extension_file(Path(url).name)


@lru_cache(maxsize=8)
def _load_extension_file(file_name: str) -> dict[str, Any] | None:
    candidate = (schema_dir() / file_name).resolve()
    if not candidate.is_relative_to(schema_dir().resolve()) or not candidate.is_file():
        return None
    return json.loads(candidate.read_text(encoding="utf-8"))


def _json_path(parts) -> str:
    return "/" + "/".join(str(part) for part in parts)


class _Collector:
    def __init__(self, max_errors: int):
        self.max_errors = max_errors
        self.errors: list[CityJsonIssue] = []
        self.truncated = False

    def add(self, path: str, message: str) -> None:
        if len(self.errors) >= self.max_errors:
            self.truncated = True
            return
        self.errors.append(CityJsonIssue(path, message))


def _check_value(schema: dict[str, Any], value: Any, path: str, out: _Collector) -> None:
    for error in Draft7Validator(schema).iter_errors(value):
        out.add(path + _json_path(error.absolute_path), error.message)


def _attributes_schema(object_schema: dict[str, Any]) -> dict[str, Any]:
    for part in object_schema.get("allOf", []):
        attributes = part.get("properties", {}).get("attributes")
        if attributes:
            return attributes
    return {"type": "object"}


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _check_extensions(document: dict[str, Any], out: _Collector) -> None:
    declared = _dict(document.get("extensions"))
    extensions = []
    for name, entry in declared.items():
        extension = load_extension(_dict(entry).get("url"))
        if extension is None:
            out.add(f"/extensions/{name}", "extension file not found locally (only files in schemas/cityjson/ are used)")
        else:
            extensions.append(extension)

    def lookup(section: str, key: str, sub: str | None = None) -> dict[str, Any] | None:
        for extension in extensions:
            block = _dict(extension.get(section))
            block = _dict(block.get(sub)) if sub else block
            if key in block:
                return block[key]
        return None

    for key, value in document.items():
        if key.startswith("+"):
            schema = lookup("extraRootProperties", key)
            if schema is None:
                out.add(f"/{key}", "root property is not declared in any extension")
            else:
                _check_value(schema, value, f"/{key}", out)

    for object_id, city_object in _dict(document.get("CityObjects")).items():
        if not isinstance(city_object, dict):
            continue
        base = f"/CityObjects/{object_id}"
        object_type = city_object.get("type") if isinstance(city_object.get("type"), str) else ""
        attributes = _dict(city_object.get("attributes"))
        if object_type.startswith("+"):
            schema = lookup("extraCityObjects", object_type)
            if schema is None:
                out.add(f"{base}/type", f"{object_type} is not declared in any extension")
            else:
                _check_value(_attributes_schema(schema), attributes, f"{base}/attributes", out)
        for name, value in attributes.items():
            if not name.startswith("+") or object_type.startswith("+"):
                continue
            schema = lookup("extraAttributes", name, object_type)
            if schema is None:
                out.add(f"{base}/attributes/{name}", f"{name} is not declared for {object_type} in any extension")
            else:
                _check_value(schema, value, f"{base}/attributes/{name}", out)
        for index, geometry in enumerate(_list(city_object.get("geometry"))):
            for surface in _list(_dict(_dict(geometry).get("semantics")).get("surfaces")):
                surface_type = _dict(surface).get("type")
                if isinstance(surface_type, str) and surface_type.startswith("+") and lookup("extraSemanticSurfaces", surface_type) is None:
                    out.add(f"{base}/geometry/{index}/semantics", f"{surface_type} is not declared in any extension")


def _walk_indices(boundaries: Any):
    if isinstance(boundaries, int):
        yield boundaries
    elif isinstance(boundaries, list):
        for item in boundaries:
            yield from _walk_indices(item)


def _rings(boundaries: Any, depth: int):
    """Rings of a boundary array; `depth` is how many list levels sit above a ring."""
    if depth == 0:
        if isinstance(boundaries, list):
            yield boundaries
        return
    for item in _list(boundaries):
        yield from _rings(item, depth - 1)


_RING_DEPTH = {"MultiSurface": 2, "CompositeSurface": 2, "Solid": 3, "MultiSolid": 4, "CompositeSolid": 4}
_SURFACE_DEPTH = {"MultiSurface": 1, "CompositeSurface": 1}


def _check_geometry(base: str, geometry: dict[str, Any], vertex_count: int, out: _Collector) -> None:
    boundaries = geometry.get("boundaries")
    bad = [value for value in _walk_indices(boundaries) if not isinstance(value, int) or value >= vertex_count or value < 0]
    if bad:
        out.add(f"{base}/boundaries", f"{len(bad)} vertex indices out of range (0..{vertex_count - 1})")
    depth = _RING_DEPTH.get(geometry.get("type"))
    if depth is not None:
        repeated = sum(1 for ring in _rings(boundaries, depth) if len(ring) != len(set(ring)))
        if repeated:
            out.add(f"{base}/boundaries", f"{repeated} rings repeat a vertex")
    semantics = _dict(geometry.get("semantics"))
    values = semantics.get("values")
    surfaces = _list(semantics.get("surfaces"))
    if values is not None and geometry.get("type") in _SURFACE_DEPTH:
        if len(_list(values)) != len(_list(boundaries)):
            out.add(f"{base}/semantics/values", "values must have one entry per surface of the boundaries")
        out_of_range = [value for value in _list(values) if value is not None and (not isinstance(value, int) or value >= len(surfaces))]
        if out_of_range:
            out.add(f"{base}/semantics/values", f"{len(out_of_range)} values point past semantics.surfaces")


def _check_references(document: dict[str, Any], out: _Collector) -> None:
    vertex_count = len(_list(document.get("vertices")))
    city_objects = _dict(document.get("CityObjects"))
    for object_id, city_object in city_objects.items():
        if not isinstance(city_object, dict):
            continue
        base = f"/CityObjects/{object_id}"
        for index, geometry in enumerate(_list(city_object.get("geometry"))):
            if isinstance(geometry, dict):
                _check_geometry(f"{base}/geometry/{index}", geometry, vertex_count, out)
        for child in _list(city_object.get("children")):
            if child not in city_objects:
                out.add(f"{base}/children", f"child {child!r} does not exist")
            elif object_id not in _list(_dict(city_objects[child]).get("parents")):
                out.add(f"{base}/children", f"child {child!r} does not list {object_id!r} as parent")
        for parent in _list(city_object.get("parents")):
            if parent not in city_objects:
                out.add(f"{base}/parents", f"parent {parent!r} does not exist")
            elif object_id not in _list(_dict(city_objects[parent]).get("children")):
                out.add(f"{base}/parents", f"parent {parent!r} does not list {object_id!r} as child")


def validate_cityjson(document: Any, max_errors: int = 100) -> CityJsonReport:
    out = _Collector(max_errors)
    for path, message in _core_errors(document):
        out.add(path, message[:500])
        if out.truncated:
            break
    if isinstance(document, dict):
        _check_extensions(document, out)
        _check_references(document, out)
    return CityJsonReport(valid=not out.errors, errors=tuple(out.errors), truncated=out.truncated)
