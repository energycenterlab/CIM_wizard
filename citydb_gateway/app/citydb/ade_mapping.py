"""Parse a 3DCityDB 4.x ADE schema mapping (the XML stored in `citydb.ade.xml_schemamapping`).

The mapping names, for every ADE type, its table, base type, attributes (column ->
XML element, plus uom/codespace columns), nested properties with their joins, and
the property injections that hang ADE properties on core CityGML classes. The
Energy ADE writer walks this structure instead of hard-coding ~60 classes, and uses
the mapping of the connected database, so it follows whatever ADE version is installed.

Measured on 2026-11-18 (Energy ADE 3.0 beta 7 mapping, 1,408 lines): 10 complex types,
63 feature types, 4 injections; every join condition is `objectclass_id =
${target.objectclass_id}`. Known defects of that mapping, worked around downstream:
- column `open_to_surf_ration` (the table column is `open_to_surf_ratio`);
- measures mapped without their `<column>_uom` although the XSD requires `uom`;
- time-series element `values` (the beta-7 XSD names it `valuesList`);
- QualifiedAttribute column `source` mapped to element `description` (fixed here);
- solar thermal / PVT collector `type` mapped to element `collectorType` (fixed here);
- resource `costsMoney` given the `co2_equivalent_uom` column as uom (fixed here);
- `uom` (gml:UnitOfMeasureType, an empty element with a uom attribute) mapped as text.
Not handled yet (no data in the test databases reaches them): RegularTimeSeries
`temporalExtent` (an inline gml:TimePeriod) and `timestamp` columns mapped to xs:time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lxml import etree

MAPPING_NS = "http://www.3dcitydb.org/database/schema/1.0"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")

CORE_CITYOBJECT_BASES = {"AbstractCityObjectType"}
CORE_FEATURE_BASES = {"AbstractFeatureType", "AbstractCityObjectType"}


@dataclass(frozen=True)
class Join:
    table: str
    from_column: str
    to_column: str
    to_role: str  # "child": target.to_column = source.from_column; "parent": target.to_column = source.from_column
    by_objectclass: bool


@dataclass(frozen=True)
class JoinTable:
    table: str
    join: Join  # link row -> source row
    inverse: Join  # link row -> target row


@dataclass(frozen=True)
class AttributeDef:
    element: str
    value_column: str | None
    value_type: str
    uom_column: str | None = None
    codespace_column: str | None = None
    # other XML attributes of the element, e.g. ("unit", "time_interval_unit")
    xml_attributes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PropertyDef:
    kind: str  # "complex" | "feature" | "geometry"
    element: str
    target_type: str | None = None
    join: Join | None = None
    join_table: JoinTable | None = None
    relation: str = ""
    geometry_column: str | None = None
    geometry_inline: bool = False
    geometry_type: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.element}:{self.target_type}:{self.geometry_column}"


Member = AttributeDef | PropertyDef


@dataclass(frozen=True)
class TypeDef:
    id: str
    element: str
    table: str
    objectclass_id: int | None
    abstract: bool
    top_level: bool
    base: str | None
    members: tuple[Member, ...]


@dataclass(frozen=True)
class Injection:
    table: str
    default_base: str
    members: tuple[Member, ...]


@dataclass(frozen=True)
class AdeMapping:
    namespace: str
    db_prefix: str
    types: dict[str, TypeDef]
    injections: tuple[Injection, ...]
    by_objectclass: dict[int, TypeDef] = field(default_factory=dict)

    def chain(self, type_id: str) -> list[TypeDef]:
        """The type and its ADE ancestors, base first."""
        chain: list[TypeDef] = []
        current = self.types.get(type_id)
        while current is not None:
            chain.insert(0, current)
            current = self.types.get(current.base or "")
        return chain

    def core_base(self, type_id: str) -> str | None:
        chain = self.chain(type_id)
        return chain[0].base if chain else None

    def is_cityobject(self, type_id: str) -> bool:
        return self.core_base(type_id) in CORE_CITYOBJECT_BASES or self.core_base(type_id) == "AbstractBoundarySurfaceType"

    def is_feature(self, type_id: str) -> bool:
        return self.core_base(type_id) in CORE_FEATURE_BASES or self.is_cityobject(type_id)

    def members_of(self, type_id: str) -> list[Member]:
        return [member for type_def in self.chain(type_id) for member in type_def.members]

    def members_with_tables(self, type_id: str) -> list[tuple[str, Member]]:
        """Each member with the table of the type that declares it. A subtype may keep its
        columns in its own table joined by id (e.g. ng3_solar_collector under ng3_device),
        and both tables can share column names, so members must read their own table."""
        return [(type_def.table, member) for type_def in self.chain(type_id) for member in type_def.members]

    def tables_of(self, type_id: str) -> list[str]:
        return list(dict.fromkeys(type_def.table for type_def in self.chain(type_id)))

    def is_subtype(self, type_id: str, ancestor_id: str) -> bool:
        return any(type_def.id == ancestor_id for type_def in self.chain(type_id))

    def concrete_type(self, objectclass_id: int | None, wanted_type: str) -> TypeDef | None:
        """The concrete type of a row, if it is `wanted_type` or one of its subtypes."""
        if objectclass_id is not None and objectclass_id in self.by_objectclass:
            candidate = self.by_objectclass[objectclass_id]
            return candidate if self.is_subtype(candidate.id, wanted_type) and not candidate.abstract else None
        wanted = self.types.get(wanted_type)
        return wanted if wanted is not None and not wanted.abstract else None

    def injection(self, table: str) -> Injection | None:
        return next((injection for injection in self.injections if injection.table == table), None)

    def cityobject_tables(self) -> set[str]:
        """Tables whose `id` is a cityobject id. Complex-type tables (qualified attributes,
        optical properties, relations, suitabilities) have their own id sequences."""
        tables = {type_def.table for type_def in self.types.values() if self.is_feature(type_def.id)}
        tables.update(injection.table for injection in self.injections)
        tables.update({"cityobject", "building", "thematic_surface", "opening"})
        return tables


def _identifier(value: str | None) -> str | None:
    if value is None:
        return None
    if not _IDENTIFIER.match(value):
        raise ValueError(f"unsafe identifier {value!r} in the ADE schema mapping")
    return value


def _local(element: etree._Element) -> str:
    return etree.QName(element).localname


def _parse_join(element: etree._Element) -> Join:
    conditions = element.findall(f"{{{MAPPING_NS}}}condition")
    return Join(
        table=_identifier(element.get("table")),
        from_column=_identifier(element.get("fromColumn")),
        to_column=_identifier(element.get("toColumn")),
        to_role=element.get("toRole", "child"),
        by_objectclass=any("${target.objectclass_id}" in (condition.get("value") or "") for condition in conditions),
    )


def _parse_join_spec(element: etree._Element) -> tuple[Join | None, JoinTable | None]:
    join_element = element.find(f"{{{MAPPING_NS}}}join")
    if join_element is not None:
        return _parse_join(join_element), None
    table_element = element.find(f"{{{MAPPING_NS}}}joinTable")
    if table_element is None:
        return None, None
    join_table = JoinTable(
        table=_identifier(table_element.get("table")),
        join=_parse_join(table_element.find(f"{{{MAPPING_NS}}}join")),
        inverse=_parse_join(table_element.find(f"{{{MAPPING_NS}}}inverseJoin")),
    )
    return None, join_table


def _parse_complex_attribute(element: etree._Element) -> AttributeDef:
    value_column, value_type, uom_column, codespace_column = None, "string", None, None
    extra: list[tuple[str, str]] = []
    for attribute in element.findall(f"{{{MAPPING_NS}}}attribute"):
        path = attribute.get("path")
        column = _identifier(attribute.get("column"))
        if path == ".":
            value_column, value_type = column, attribute.get("type", "string")
        elif path == "@uom":
            uom_column = column
        elif path == "@codespace":
            codespace_column = column
        elif path and path.startswith("@"):
            extra.append((path[1:], column))
    return AttributeDef(element.get("path"), value_column, value_type, uom_column, codespace_column, tuple(extra))


def _parse_members(container: etree._Element) -> tuple[Member, ...]:
    members: list[Member] = []
    for child in container:
        if not isinstance(child.tag, str):
            continue
        kind = _local(child)
        if kind == "attribute":
            members.append(AttributeDef(child.get("path"), _identifier(child.get("column")), child.get("type", "string")))
        elif kind == "complexAttribute":
            members.append(_parse_complex_attribute(child))
        elif kind in ("complexProperty", "featureProperty"):
            join, join_table = _parse_join_spec(child)
            members.append(
                PropertyDef(
                    kind="complex" if kind == "complexProperty" else "feature",
                    element=child.get("path"),
                    target_type=child.get("refType") or child.get("target"),
                    join=join,
                    join_table=join_table,
                    relation=child.get("relationType", "composition" if kind == "complexProperty" else ""),
                )
            )
        elif kind == "geometryProperty":
            inline = child.get("inlineColumn")
            members.append(
                PropertyDef(
                    kind="geometry",
                    element=child.get("path"),
                    geometry_column=_identifier(inline or child.get("refColumn")),
                    geometry_inline=inline is not None,
                    geometry_type=child.get("type"),
                )
            )
    return tuple(members)


# (type id, column) -> correct element name, for attributes the mapping puts on the wrong path.
ELEMENT_FIXES = {
    ("ng3_AbstractQualifiedAttributeType", "source"): "source",
    ("ng3_SolarThermalCollectorType", "type"): "type",
    ("ng3_PhotovoltaicThermalCollectorType", "type"): "type",
}


# (type id, element) -> correct uom column, for measures the mapping gives another column's uom.
UOM_FIXES = {("ng3_AbstractResourceType", "costsMoney"): "costs_money_uom"}


def _fix_members(type_id: str, members: tuple[Member, ...]) -> tuple[Member, ...]:
    fixed = []
    for member in members:
        if isinstance(member, AttributeDef):
            element = ELEMENT_FIXES.get((type_id, member.value_column), member.element)
            uom_column = UOM_FIXES.get((type_id, member.element), member.uom_column)
            member = AttributeDef(element, member.value_column, member.value_type, uom_column,
                                  member.codespace_column, member.xml_attributes)
        fixed.append(member)
    return tuple(fixed)


def parse_schema_mapping(xml_text: str) -> AdeMapping:
    root = etree.fromstring(xml_text.encode("utf-8"), etree.XMLParser(resolve_entities=False, no_network=True))
    ns = {"m": MAPPING_NS}
    schema = root.find("m:applicationSchemas/m:schema", ns)
    namespace = schema.find("m:namespace", ns).text.strip()
    db_prefix = _identifier(root.findtext("m:metadata/m:dbPrefix", namespaces=ns).strip())

    types: dict[str, TypeDef] = {}
    for element in root.findall("m:complexTypes/m:complexType", ns) + root.findall("m:featureTypes/m:featureType", ns):
        extension = element.find("m:extension", ns)
        objectclass = element.get("objectClassId")
        types[element.get("id")] = TypeDef(
            id=element.get("id"),
            element=element.get("path"),
            table=_identifier(element.get("table")),
            objectclass_id=int(objectclass) if objectclass else None,
            abstract=element.get("abstract") == "true",
            top_level=element.get("topLevel") == "true",
            base=extension.get("base") if extension is not None else None,
            members=_fix_members(element.get("id"), _parse_members(element)),
        )

    injections = tuple(
        Injection(
            table=_identifier(element.get("table")),
            default_base=element.get("defaultBase"),
            members=_parse_members(element),
        )
        for element in root.findall("m:propertyInjections/m:propertyInjection", ns)
    )
    by_objectclass = {type_def.objectclass_id: type_def for type_def in types.values() if type_def.objectclass_id}
    return AdeMapping(namespace, db_prefix, types, injections, by_objectclass)
