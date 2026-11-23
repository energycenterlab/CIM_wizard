"""Generate schemas/cityjson/energy-ade3-gateway.ext.json from the Energy ADE schema mapping.

Starts from the project's extension (schemas/cityjson/energy-ade3-v2.0.source.ext.json,
copied from cim-database/citygmlenergyade-cityjson/) and adds, from the mapping:
- one `+Energy-<Type>` CityObject for every non-abstract ADE feature type;
- one Building attribute `+Energy-<property>` for every non-feature property injected
  into AbstractBuilding or AbstractCityObject;
- one extra semantic surface for every ADE boundary-surface type.
Run: python citydb_gateway/scripts/build_cityjson_extension.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from app.citydb.ade_mapping import AttributeDef, PropertyDef, parse_schema_mapping  # noqa: E402

MAPPING_FILE = (
    PROJECT_DIR.parent / "cim-database" / "ade-extensions" / "energy-ade-3-beta7-0.4" / "schema-mapping" / "schema-mapping.xml"
)
SOURCE_EXTENSION = PROJECT_DIR / "schemas" / "cityjson" / "energy-ade3-v2.0.source.ext.json"
TARGET_EXTENSION = PROJECT_DIR / "schemas" / "cityjson" / "energy-ade3-gateway.ext.json"
EXTENSION_VERSION = "0.2"
ANY_VALUE = {"type": ["object", "array", "string", "number", "boolean"]}


def city_object_schema(name: str) -> dict:
    return {
        "allOf": [
            {"$ref": "cityobjects.schema.json#/_AbstractCityObject"},
            {"properties": {"type": {"enum": [name]}, "attributes": {"type": "object"}}, "required": ["type"]},
        ]
    }


def attribute_schema(member) -> dict:
    """Complex, geometry and xlinked feature properties are arrays; a plain attribute may come
    out as a scalar or as {"value", "uom"/"codeSpace"} depending on the row, so it accepts both."""
    if isinstance(member, PropertyDef):
        return {"type": "array"}
    if isinstance(member, AttributeDef):
        return ANY_VALUE
    return ANY_VALUE


def semantic_surface_schema(name: str) -> dict:
    return {"type": "object", "properties": {"type": {"enum": [name]}}, "required": ["type"]}


def build_extension() -> dict:
    mapping = parse_schema_mapping(MAPPING_FILE.read_text(encoding="utf-8"))
    extension = json.loads(SOURCE_EXTENSION.read_text(encoding="utf-8"))
    extension["version"] = EXTENSION_VERSION
    extension["uri"] = "energy-ade3-gateway.ext.json"
    extension["description"] = (
        extension.get("description", "")
        + " Gateway edition: generated from the 3DCityDB Energy ADE 3.0 beta 7 schema mapping by "
        "citydb_gateway/scripts/build_cityjson_extension.py."
    )

    for type_def in mapping.types.values():
        if type_def.abstract or not mapping.is_feature(type_def.id):
            continue
        name = f"+Energy-{type_def.element}"
        if type_def.table == "thematic_surface":
            extension.setdefault("extraSemanticSurfaces", {})[name] = semantic_surface_schema(name)
            continue
        extension["extraCityObjects"].setdefault(name, city_object_schema(name))

    building_attributes = extension["extraAttributes"].setdefault("Building", {})
    for table in (f"{mapping.db_prefix}_building", f"{mapping.db_prefix}_cityobject"):
        for member in mapping.injection(table).members:
            building_attributes[f"+Energy-{member.element}"] = attribute_schema(member)
    return extension


if __name__ == "__main__":
    extension = build_extension()
    TARGET_EXTENSION.write_text(json.dumps(extension, indent=1), encoding="utf-8")
    print(
        f"wrote {TARGET_EXTENSION}: {len(extension['extraCityObjects'])} CityObjects, "
        f"{len(extension['extraAttributes']['Building'])} Building attributes, "
        f"{len(extension.get('extraSemanticSurfaces', {}))} semantic surfaces"
    )
