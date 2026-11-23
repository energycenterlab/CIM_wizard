"""Energy ADE 3.0 (beta 7) content for the CityGML 2.0 export, driven by the schema mapping.

The writer turns the rows loaded by app.citydb.ade_ng3 into `nrg3:*` elements:
- injected properties go onto the core Building, boundary surfaces and openings;
- complex properties are written inline (`<nrg3:area><nrg3:QualifiedArea>…`);
- composition/aggregation features are written inline the first time and by xlink after;
- associations become `xlink:href`, and the libraries holding their targets are added
  as top-level `core:cityObjectMember`s at the end of the document.
Children are put in XSD order by app.exporters.xsd_order.

Value rules: booleans stored as 0/1 become true/false; a measure without a mapped uom
column takes the `<column>_uom` column next to it (the beta-7 mapping omits several);
nothing is invented when the database holds no value.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any

import shapely
from lxml import etree
from sqlalchemy import Connection, text

from app.citydb.ade_mapping import AdeMapping, AttributeDef, PropertyDef, parse_schema_mapping
from app.citydb.ade_ng3 import AdeData, RowKey, column_value, load_ade_rows, member_sources, resolve_column
from app.citydb.geometry import BoundarySurface, GmlPolygon
from app.citydb.meta import read_srs
from app.exporters.citygml import NS, IdRegistry, boundary_surface_feature, format_number, polygon_element, q
from app.exporters.xsd_order import sort_children

ENERGY_ADE_NS = "http://www.citygml.org/ade/energy/3.0"
ENERGY_ADE_PREFIX = "nrg3"
# Element names the beta-7 mapping gets wrong, keyed by the name it uses.
ELEMENT_ALIASES = {"values": "valuesList"}
# Core tables whose objects the core writer exports, and the id prefix it falls back to
# when a stored gml:id is not an NCName (see app.exporters.citygml).
CORE_FALLBACK_PREFIX = {"thematic_surface": "surface", "building": "bldg", "opening": "opening", "cityobject": "cityobject"}
_NCNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]*$")


def read_mapping(conn: Connection, namespace: str = ENERGY_ADE_NS) -> AdeMapping | None:
    """The schema mapping of the registered ADE whose namespace is `namespace`, or None."""
    rows = conn.execute(text("SELECT xml_schemamapping_file FROM ade WHERE xml_schemamapping_file IS NOT NULL")).all()
    for row in rows:
        mapping = parse_schema_mapping(row.xml_schemamapping_file)
        if mapping.namespace == namespace:
            return mapping
    return None


def format_value(value: Any, value_type: str) -> str:
    if value_type == "boolean":
        return "true" if bool(value) else "false"
    if value_type == "double":
        return format_number(float(value))
    if value_type == "integer":
        return str(int(value))
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


class EnergyAdeWriter:
    """Implements app.exporters.citygml.AdeWriter for the Energy ADE."""

    def __init__(self, exported_building_ids: Sequence[int] | None = None) -> None:
        """`exported_building_ids`: every building of the export (all batches), so thermal
        boundaries owned by buildings outside it are written inline, not left dangling."""
        self.namespaces = {ENERGY_ADE_PREFIX: ENERGY_ADE_NS}
        self.nsmap = dict(NS) | self.namespaces
        self.exported_building_ids = frozenset(exported_building_ids) if exported_building_ids is not None else None
        self._mapping: AdeMapping | None = None
        self._mapping_read = False
        self._srs_name = ""

    # -- loading ---------------------------------------------------------------------

    def load(
        self,
        conn: Connection,
        building_ids: Sequence[int],
        surface_ids: Sequence[int],
        opening_ids: Sequence[int],
    ) -> AdeData | None:
        if not self._mapping_read:
            self._mapping = read_mapping(conn)
            self._srs_name = read_srs(conn)["gml_srs_name"]
            self._mapping_read = True
        if self._mapping is None:
            return None
        prefix = self._mapping.db_prefix
        core_ids = {
            f"{prefix}_building": list(building_ids),
            f"{prefix}_thematic_surface": list(surface_ids),
            f"{prefix}_opening": list(opening_ids),
            f"{prefix}_cityobject": [*building_ids, *surface_ids, *opening_ids],
        }
        return load_ade_rows(conn, self._mapping, core_ids, exported_building_ids=self.exported_building_ids)

    # -- hooks used by the core writer -----------------------------------------------

    def surface_tag(self, objectclass_id: int) -> str | None:
        """Element name of an ADE boundary-surface class (e.g. nrg3:PartyWallSurface)."""
        if self._mapping is None:
            return None
        type_def = self._mapping.by_objectclass.get(objectclass_id)
        return self._tag(type_def.element) if type_def else None

    def building_children(self, data: AdeData | None, building_id: int, ids: IdRegistry) -> list[etree._Element]:
        return self._core_children(data, "building", building_id, ids)

    def surface_children(self, data: AdeData | None, surface_id: int, ids: IdRegistry) -> list[etree._Element]:
        return self._core_children(data, "thematic_surface", surface_id, ids)

    def opening_children(self, data: AdeData | None, opening_id: int, ids: IdRegistry) -> list[etree._Element]:
        return self._core_children(data, "opening", opening_id, ids)

    def order(self, element: etree._Element) -> None:
        sort_children(element)

    def extra_members(self, data: AdeData | None, ids: IdRegistry) -> list[etree._Element]:
        if data is None:
            return []
        members = []
        for type_id, object_id in data.libraries:
            if ids.is_written(self._gml_id(data.any_row(type_id, object_id))):
                continue
            member = etree.Element(q("core", "cityObjectMember"), nsmap=self.nsmap)
            member.append(self._object_element(data, type_id, object_id, ids))
            members.append(member)
        return members

    # -- element building ------------------------------------------------------------

    def _tag(self, local: str) -> str:
        return f"{{{ENERGY_ADE_NS}}}{local}"

    def _gml_id(self, row: dict[str, Any]) -> str:
        stored = row.get("__gmlid")
        if stored and _NCNAME.match(stored):
            return stored
        return f"{self._mapping.db_prefix}_{row['id']}"

    @staticmethod
    def _core_gml_id(table: str, row: dict[str, Any]) -> str:
        """The id the core writer gives this object (stored NCName, else its fallback)."""
        stored = row.get("__gmlid") or row.get("gmlid")
        if stored and _NCNAME.match(stored):
            return stored
        return f"{CORE_FALLBACK_PREFIX.get(table, 'cityobject')}_{row['id']}"

    def _core_children(self, data: AdeData | None, suffix: str, cityobject_id: int, ids: IdRegistry) -> list[etree._Element]:
        if data is None or data.is_empty():
            return []
        prefix = self._mapping.db_prefix
        children = self._injected(data, f"{prefix}_{suffix}", cityobject_id, ids)
        children.extend(self._injected(data, f"{prefix}_cityobject", cityobject_id, ids))
        return children

    def _injected(self, data: AdeData, table: str, cityobject_id: int, ids: IdRegistry) -> list[etree._Element]:
        if cityobject_id not in data.injected.get(table, set()) or self._mapping.injection(table) is None:
            return []
        elements: list[etree._Element] = []
        for member, source_key in member_sources(self._mapping, f"inject:{table}", cityobject_id):
            elements.extend(self._member_elements(data, member, source_key, ids))
        return elements

    def _object_element(self, data: AdeData, type_id: str, object_id: int, ids: IdRegistry) -> etree._Element:
        mapping = self._mapping
        type_def = mapping.types[type_id]
        row = data.any_row(type_id, object_id)
        element = etree.Element(self._tag(type_def.element))
        if mapping.is_feature(type_id):
            gml_id = ids.claim(self._gml_id(row))
            if gml_id:
                element.set(q("gml", "id"), gml_id)
            if row.get("__description"):
                etree.SubElement(element, q("gml", "description")).text = row["__description"]
            if row.get("__name"):
                etree.SubElement(element, q("gml", "name")).text = row["__name"]
            if mapping.is_cityobject(type_id):
                element.extend(self._injected(data, f"{mapping.db_prefix}_cityobject", object_id, ids))
        for member, source_key in member_sources(mapping, type_id, object_id):
            element.extend(self._member_elements(data, member, source_key, ids))
        sort_children(element)
        return element

    def _member_elements(self, data: AdeData, member, key: RowKey, ids: IdRegistry) -> list[etree._Element]:
        row = data.rows.get(key, {})
        if isinstance(member, AttributeDef):
            element = self._attribute_element(member, row)
            return [element] if element is not None else []
        if member.kind == "geometry":
            element = self._geometry_property(data, member, row)
            return [element] if element is not None else []
        elements = []
        for type_id, object_id in data.links.get((member.key, key), []):
            property_element = etree.Element(self._tag(member.element))
            if type_id.startswith("core:"):
                table, core_row = data.core_rows[object_id]
                if table not in CORE_FALLBACK_PREFIX:
                    continue  # e.g. BuildingUnit.address: addresses are not exported, so no link
                target_id = self._core_gml_id(table, core_row)
                loose = data.loose_surfaces.get(object_id)
                if loose is not None and not ids.is_written(target_id):
                    property_element.append(self._loose_surface(data, loose, ids))
                else:
                    property_element.set(q("xlink", "href"), f"#{target_id}")
            elif member.kind == "complex":
                property_element.append(self._object_element(data, type_id, object_id, ids))
            else:
                target_row = data.any_row(type_id, object_id)
                target_id = self._gml_id(target_row)
                written_elsewhere = target_row.get("library_id") is not None or (type_id, object_id) in data.composed
                if (member.relation == "association" and written_elsewhere) or ids.is_written(target_id):
                    property_element.set(q("xlink", "href"), f"#{target_id}")
                else:
                    property_element.append(self._object_element(data, type_id, object_id, ids))
            elements.append(property_element)
        return elements

    def _attribute_element(self, member: AttributeDef, row: dict[str, Any]) -> etree._Element | None:
        value = column_value(row, member.value_column)
        if value is None or member.element is None:
            return None
        element = etree.Element(self._tag(ELEMENT_ALIASES.get(member.element, member.element)))
        if member.element == "uom":
            element.set("uom", str(value))  # gml:UnitOfMeasureType: empty, the unit is the attribute
            return element
        element.text = format_value(value, member.value_type)
        uom = column_value(row, member.uom_column) if member.uom_column else self._sibling_uom(row, member.value_column)
        if uom:
            element.set("uom", str(uom))
        codespace = column_value(row, member.codespace_column)
        if codespace:
            element.set("codeSpace", str(codespace))
        for attribute_name, column in member.xml_attributes:
            attribute_value = column_value(row, column)
            if attribute_value is not None:
                element.set(attribute_name, str(attribute_value))
        return element

    @staticmethod
    def _sibling_uom(row: dict[str, Any], value_column: str | None) -> Any:
        if value_column is None:
            return None
        return row.get(f"{resolve_column(row, value_column)}_uom")

    def _geometry_property(self, data: AdeData, member: PropertyDef, row: dict[str, Any]) -> etree._Element | None:
        value = column_value(row, member.geometry_column)
        if value is None:
            return None
        if member.geometry_inline:
            point = shapely.from_wkb(value)
            return self._wrap(member, self._point(point))
        polygons = data.geometries.get(value, [])
        if not polygons:
            return None
        if member.geometry_type == "AbstractSolid":
            return self._wrap(member, self._solid(polygons))
        return self._wrap(member, self._multi_surface(polygons))

    def _loose_surface(self, data: AdeData, row: dict[str, Any], ids: IdRegistry) -> etree._Element:
        """A boundary surface no building owns, written with the core surface writer."""
        surface_lods = []
        for lod in (2, 3, 4):
            root = row.get(f"lod{lod}_multi_surface_id")
            polygons = tuple(
                GmlPolygon(id=0, gmlid=gmlid, polygon=shapely.from_wkb(wkb)) for gmlid, wkb in data.geometries.get(root, [])
            )
            if polygons:
                surface_lods.append(
                    BoundarySurface(id=row["id"], gmlid=self._gml_id(row), building_id=0,
                                    objectclass_id=row["objectclass_id"], lod=lod, polygons=polygons)
                )
        if not surface_lods:
            surface_lods.append(BoundarySurface(row["id"], self._gml_id(row), 0, row["objectclass_id"], 2, ()))
        return boundary_surface_feature(surface_lods, [], self._srs_name, ids, self, data)

    def _wrap(self, member: PropertyDef, geometry: etree._Element) -> etree._Element:
        wrapper = etree.Element(self._tag(member.element))
        wrapper.append(geometry)
        return wrapper

    def _point(self, point) -> etree._Element:
        element = etree.Element(q("gml", "Point"), srsName=self._srs_name, srsDimension="3")
        coordinates = list(point.coords[0]) + [0.0] * (3 - len(point.coords[0]))
        etree.SubElement(element, q("gml", "pos")).text = " ".join(format_number(value) for value in coordinates[:3])
        return element

    def _surface_members(self, parent: etree._Element, polygons: list[tuple[str | None, bytes]]) -> None:
        for _, wkb in polygons:
            member = etree.SubElement(parent, q("gml", "surfaceMember"))
            member.append(polygon_element(shapely.from_wkb(wkb), None))

    def _multi_surface(self, polygons: list[tuple[str | None, bytes]]) -> etree._Element:
        element = etree.Element(q("gml", "MultiSurface"), srsName=self._srs_name, srsDimension="3")
        self._surface_members(element, polygons)
        return element

    def _solid(self, polygons: list[tuple[str | None, bytes]]) -> etree._Element:
        solid = etree.Element(q("gml", "Solid"), srsName=self._srs_name, srsDimension="3")
        composite = etree.SubElement(etree.SubElement(solid, q("gml", "exterior")), q("gml", "CompositeSurface"))
        self._surface_members(composite, polygons)
        return solid
