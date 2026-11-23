"""Streamed CityGML 2.0 export of buildings from 3DCityDB 4.x, in the storage SRS.

Each building is written with its core attributes, generic attributes, LoD2/LoD3
boundary surfaces and LoD3/LoD4 openings, in the element order of the CityGML 2.0
building.xsd. Energy ADE content is added through an optional `AdeWriter` (see
app/exporters/citygml_ade.py).

gml:id rules, so the document stays XSD-valid:
- an id is written only if it is an NCName and not used before in the document;
- a polygon met again (3DCityDB xlink copies) becomes `surfaceMember xlink:href`;
- an opening shared by two walls is written once, then referenced by xlink;
- a building whose stored gml:id is not an NCName gets `bldg_<db id>`, and the
  original id is kept as the generic attribute `citydb_gmlid`.
Not exported yet: appearances, addresses, building installations.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Protocol

from lxml import etree
from shapely.geometry import Polygon
from sqlalchemy import Connection, Engine

from app.citydb.buildings import read_buildings, read_generic_attributes
from app.citydb.geometry import BoundarySurface, BuildingOpening, read_openings, read_surfaces

NS = {
    "core": "http://www.opengis.net/citygml/2.0",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "gen": "http://www.opengis.net/citygml/generics/2.0",
    "gml": "http://www.opengis.net/gml",
    "xlink": "http://www.w3.org/1999/xlink",
    "xAL": "urn:oasis:names:tc:ciq:xsdschema:xAL:2.0",
}
_NCNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]*$")
_NAME_SEPARATOR = "--/\\--"  # 3DCityDB joins several gml:name values with this


def q(prefix: str, local: str) -> str:
    return f"{{{NS[prefix]}}}{local}"


@dataclass(frozen=True)
class BuildingBatch:
    """Everything one batch of buildings needs, read from the database."""

    buildings: list[dict[str, Any]]
    surfaces: dict[int, list[BoundarySurface]]
    openings: dict[int, list[BuildingOpening]]
    generic_attributes: dict[int, list[dict[str, Any]]]
    ade: Any = None


class AdeWriter(Protocol):
    """Hook for an ADE: loads its rows per batch and returns elements to add. The core
    writer appends them and then calls `order` so they land at their XSD positions."""

    namespaces: dict[str, str]

    def load(
        self, conn: Connection, building_ids: Sequence[int], surface_ids: Sequence[int], opening_ids: Sequence[int]
    ) -> Any: ...

    def surface_tag(self, objectclass_id: int) -> str | None: ...

    def building_children(self, ade_batch: Any, building_id: int, ids: "IdRegistry") -> list[etree._Element]: ...

    def surface_children(self, ade_batch: Any, surface_id: int, ids: "IdRegistry") -> list[etree._Element]: ...

    def opening_children(self, ade_batch: Any, opening_id: int, ids: "IdRegistry") -> list[etree._Element]: ...

    def order(self, element: etree._Element) -> None: ...

    def extra_members(self, ade_batch: Any, ids: "IdRegistry") -> list[etree._Element]: ...


class IdRegistry:
    """gml:ids written in this document (one instance per export).

    Every id is unique document-wide, and remembers what kind of element carries it, so a
    polygon is only ever xlinked to a polygon even if another table reuses its gml:id.
    Openings are also tracked by database id, because one opening can sit in two walls."""

    def __init__(self) -> None:
        self._kind_of: dict[str, str] = {}
        self.opening_ids: dict[int, str] = {}

    def claim(self, candidate: str | None, kind: str = "feature") -> str | None:
        """Return `candidate` if it is a free NCName (and mark it used), else None."""
        if not candidate or not _NCNAME.match(candidate) or candidate in self._kind_of:
            return None
        self._kind_of[candidate] = kind
        return candidate

    def claim_or_fallback(self, candidate: str | None, fallback: str, kind: str = "feature") -> str:
        """`candidate` if free, else `fallback`, `fallback_1`, ... (deterministic per document)."""
        claimed = self.claim(candidate, kind)
        counter = 0
        while claimed is None:
            claimed = self.claim(fallback if counter == 0 else f"{fallback}_{counter}", kind)
            counter += 1
        return claimed

    def is_written(self, candidate: str | None, kind: str | None = None) -> bool:
        if not candidate or candidate not in self._kind_of:
            return False
        return kind is None or self._kind_of[candidate] == kind


def format_number(value: float) -> str:
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def _pos_list(coordinates: Sequence[Sequence[float]]) -> str:
    return " ".join(format_number(value) for point in coordinates for value in point[:3])


def _linear_ring(parent: etree._Element, coordinates: Sequence[Sequence[float]]) -> None:
    ring = etree.SubElement(parent, q("gml", "LinearRing"))
    pos_list = etree.SubElement(ring, q("gml", "posList"), srsDimension="3")
    pos_list.text = _pos_list(coordinates)


def polygon_element(polygon: Polygon, gml_id: str | None) -> etree._Element:
    element = etree.Element(q("gml", "Polygon"))
    if gml_id:
        element.set(q("gml", "id"), gml_id)
    _linear_ring(etree.SubElement(element, q("gml", "exterior")), polygon.exterior.coords)
    for interior in polygon.interiors:
        _linear_ring(etree.SubElement(element, q("gml", "interior")), interior.coords)
    return element


def multi_surface(parent: etree._Element, polygons: Sequence, srs_name: str, ids: IdRegistry) -> None:
    surface = etree.SubElement(parent, q("gml", "MultiSurface"), srsName=srs_name, srsDimension="3")
    for part in polygons:
        member = etree.SubElement(surface, q("gml", "surfaceMember"))
        if ids.is_written(part.gmlid, kind="polygon"):
            member.set(q("xlink", "href"), f"#{part.gmlid}")
            continue
        member.append(polygon_element(part.polygon, ids.claim(part.gmlid, kind="polygon")))


def envelope_element(bounds: Sequence[float], srs_name: str, nsmap: dict[str, str] | None = None) -> etree._Element:
    bounded_by = etree.Element(q("gml", "boundedBy"), nsmap=nsmap)
    envelope = etree.SubElement(bounded_by, q("gml", "Envelope"), srsName=srs_name, srsDimension="3")
    etree.SubElement(envelope, q("gml", "lowerCorner")).text = _pos_list([bounds[0:3]])
    etree.SubElement(envelope, q("gml", "upperCorner")).text = _pos_list([bounds[3:6]])
    return bounded_by


def _bounds_of(surfaces: Sequence[BoundarySurface]) -> tuple[float, ...] | None:
    minimum = [float("inf")] * 3
    maximum = [float("-inf")] * 3
    for surface in surfaces:
        for part in surface.polygons:
            for point in part.polygon.exterior.coords:
                for axis in range(3):
                    minimum[axis] = min(minimum[axis], point[axis])
                    maximum[axis] = max(maximum[axis], point[axis])
    if minimum[0] == float("inf"):
        return None
    return (*minimum, *maximum)


_GENERIC_ELEMENT = {
    "string": "stringAttribute",
    "integer": "intAttribute",
    "real": "doubleAttribute",
    "measure": "measureAttribute",
    "uri": "uriAttribute",
    "date": "dateAttribute",
}


def generic_attribute_elements(attributes: Sequence[dict[str, Any]]) -> list[etree._Element]:
    elements = []
    for attribute in attributes:
        local = _GENERIC_ELEMENT.get(attribute["type"])
        if local is None or attribute["value"] is None:
            continue
        element = etree.Element(q("gen", local), name=attribute["name"])
        value = etree.SubElement(element, q("gen", "value"))
        text_value = str(attribute["value"])
        value.text = text_value[:10] if local == "dateAttribute" else text_value  # xs:date
        if local == "measureAttribute":
            value.set("uom", attribute.get("unit") or "unknown")
        elements.append(element)
    return elements


def _text_child(parent: etree._Element, prefix: str, local: str, value: Any, **attributes: str) -> None:
    if value is None or value == "":
        return
    etree.SubElement(parent, q(prefix, local), **attributes).text = str(value)


def _append_ade(feature: etree._Element, children: list[etree._Element], ade: AdeWriter | None) -> None:
    if not children:
        return
    feature.extend(children)
    ade.order(feature)


def _opening_element(
    opening_lods: Sequence[BuildingOpening], srs_name: str, ids: IdRegistry, ade: AdeWriter | None, ade_batch: Any
) -> etree._Element:
    """One `bldg:opening`: the opening with all its LoDs the first time, an xlink after
    (an opening linked to two walls is written once)."""
    first = opening_lods[0]
    property_element = etree.Element(q("bldg", "opening"))
    written_id = ids.opening_ids.get(first.id)
    if written_id is not None:
        property_element.set(q("xlink", "href"), f"#{written_id}")
        return property_element
    feature = etree.SubElement(property_element, q("bldg", first.element))
    gml_id = ids.claim_or_fallback(first.gmlid, f"opening_{first.id}")
    ids.opening_ids[first.id] = gml_id
    feature.set(q("gml", "id"), gml_id)
    for opening in sorted(opening_lods, key=lambda item: item.lod):
        lod_property = etree.SubElement(feature, q("bldg", f"lod{opening.lod}MultiSurface"))
        multi_surface(lod_property, opening.polygons, srs_name, ids)
    if ade:
        _append_ade(feature, ade.opening_children(ade_batch, first.id, ids), ade)
    return property_element


def _surface_tag(surface: BoundarySurface, ade: AdeWriter | None) -> str:
    if ade and surface.objectclass_id >= 10000:
        return ade.surface_tag(surface.objectclass_id) or q("bldg", surface.element)
    return q("bldg", surface.element)


def _boundary_surface_element(
    surface_lods: Sequence[BoundarySurface],
    openings: Sequence[BuildingOpening],
    srs_name: str,
    ids: IdRegistry,
    ade: AdeWriter | None,
    ade_batch: Any,
) -> etree._Element:
    property_element = etree.Element(q("bldg", "boundedBy"))
    property_element.append(boundary_surface_feature(surface_lods, openings, srs_name, ids, ade, ade_batch))
    return property_element


def boundary_surface_feature(
    surface_lods: Sequence[BoundarySurface],
    openings: Sequence[BuildingOpening],
    srs_name: str,
    ids: IdRegistry,
    ade: AdeWriter | None,
    ade_batch: Any,
) -> etree._Element:
    """One boundary-surface feature (all its LoDs, openings and ADE properties), unwrapped."""
    first = surface_lods[0]
    feature = etree.Element(_surface_tag(first, ade))
    feature.set(q("gml", "id"), ids.claim_or_fallback(first.gmlid, f"surface_{first.id}"))
    for surface in sorted(surface_lods, key=lambda item: item.lod):
        if surface.polygons:
            lod_property = etree.SubElement(feature, q("bldg", f"lod{surface.lod}MultiSurface"))
            multi_surface(lod_property, surface.polygons, srs_name, ids)
    for opening_id, opening_lods in sorted(_lods_per_opening(openings).items()):
        feature.append(_opening_element(opening_lods, srs_name, ids, ade, ade_batch))
    if ade:
        _append_ade(feature, ade.surface_children(ade_batch, first.id, ids), ade)
    return feature


def _lods_per_opening(openings: Sequence[BuildingOpening]) -> dict[int, list[BuildingOpening]]:
    """Opening id -> its LoD variants, for the openings of one host surface."""
    by_opening: dict[int, list[BuildingOpening]] = defaultdict(list)
    for opening in openings:
        by_opening[opening.id].append(opening)
    return by_opening


def _group_openings_by_surface(openings: Sequence[BuildingOpening]) -> dict[int, list[BuildingOpening]]:
    """Host surface id -> openings. An opening linked to two walls appears under both."""
    by_surface: dict[int, list[BuildingOpening]] = defaultdict(list)
    for opening in openings:
        by_surface[opening.surface_id].append(opening)
    return by_surface


def _gyear(value: Any) -> str | None:
    return f"{value.year:04d}" if value else None


def _non_negative(value: Any) -> int | None:
    """xs:nonNegativeInteger; a negative count in the database is left out, not changed."""
    if value is None or int(value) < 0:
        return None
    return int(value)


def building_member(
    building: dict[str, Any],
    surfaces: Sequence[BoundarySurface],
    openings: Sequence[BuildingOpening],
    generic_attributes: Sequence[dict[str, Any]],
    srs_name: str,
    ids: IdRegistry,
    ade: AdeWriter | None = None,
    ade_batch: Any = None,
    nsmap: dict[str, str] | None = None,
) -> etree._Element:
    """One `core:cityObjectMember` holding a `bldg:Building`. `nsmap` gives the subtree the
    document's prefixes (xmlfile serialises each written subtree on its own)."""
    member = etree.Element(q("core", "cityObjectMember"), nsmap=nsmap or NS)
    feature = etree.SubElement(member, q("bldg", "Building"))

    stored_id = building["gmlid"]
    gml_id = ids.claim_or_fallback(stored_id, f"bldg_{building['id']}")
    feature.set(q("gml", "id"), gml_id)
    generic = list(generic_attributes)
    if gml_id != stored_id:
        generic.append({"name": "citydb_gmlid", "type": "string", "value": stored_id, "unit": None})

    _text_child(feature, "gml", "description", building.get("description"))
    for name in (building.get("name") or "").split(_NAME_SEPARATOR):
        _text_child(feature, "gml", "name", name or None)
    bounds = _bounds_of(surfaces)
    if bounds:
        feature.append(envelope_element(bounds, srs_name))
    creation = building.get("creation_date")
    _text_child(feature, "core", "creationDate", creation.date().isoformat() if creation else None)
    for element in generic_attribute_elements(generic):
        feature.append(element)

    _text_child(feature, "bldg", "class", building.get("class"))
    _text_child(feature, "bldg", "function", building.get("function"))
    _text_child(feature, "bldg", "usage", building.get("usage"))
    _text_child(feature, "bldg", "yearOfConstruction", _gyear(building.get("year_of_construction")))
    _text_child(feature, "bldg", "yearOfDemolition", _gyear(building.get("year_of_demolition")))
    _text_child(feature, "bldg", "roofType", building.get("roof_type"))
    height = building.get("measured_height")
    if height is not None:
        _text_child(feature, "bldg", "measuredHeight", format_number(height), uom=building.get("measured_height_unit") or "m")
    _text_child(feature, "bldg", "storeysAboveGround", _non_negative(building.get("storeys_above_ground")))
    _text_child(feature, "bldg", "storeysBelowGround", _non_negative(building.get("storeys_below_ground")))

    surfaces_by_id: dict[int, list[BoundarySurface]] = defaultdict(list)
    for surface in surfaces:
        surfaces_by_id[surface.id].append(surface)
    openings_by_surface = _group_openings_by_surface(openings)
    for surface_id in sorted(surfaces_by_id):
        feature.append(
            _boundary_surface_element(
                surfaces_by_id[surface_id], openings_by_surface.get(surface_id, []), srs_name, ids, ade, ade_batch
            )
        )

    if ade:
        _append_ade(feature, ade.building_children(ade_batch, building["id"], ids), ade)
    return member


def load_batch(conn: Connection, building_ids: Sequence[int], ade: AdeWriter | None) -> BuildingBatch:
    surface_list = read_surfaces(conn, building_ids)
    opening_list = read_openings(conn, building_ids)
    surfaces: dict[int, list[BoundarySurface]] = defaultdict(list)
    for surface in surface_list:
        surfaces[surface.building_id].append(surface)
    openings: dict[int, list[BuildingOpening]] = defaultdict(list)
    for opening in opening_list:
        openings[opening.building_id].append(opening)
    ade_batch = None
    if ade:
        surface_ids = sorted({surface.id for surface in surface_list})
        opening_ids = sorted({opening.id for opening in opening_list})
        ade_batch = ade.load(conn, building_ids, surface_ids, opening_ids)
    return BuildingBatch(
        buildings=read_buildings(conn, building_ids),
        surfaces=surfaces,
        openings=openings,
        generic_attributes=read_generic_attributes(conn, building_ids),
        ade=ade_batch,
    )


def _drain(buffer: BytesIO) -> bytes:
    data = buffer.getvalue()
    buffer.seek(0)
    buffer.truncate()
    return data


def iter_citygml(
    engine: Engine,
    building_ids: Sequence[int],
    srs_name: str,
    envelope: Sequence[float] | None,
    ade: AdeWriter | None = None,
    batch_size: int = 200,
) -> Iterator[bytes]:
    """Yield the CityGML document in chunks, one database batch at a time.

    The connection is opened inside the generator, so it lives exactly as long as the stream.
    """
    namespaces = dict(NS)
    if ade:
        namespaces.update(ade.namespaces)
    ids = IdRegistry()
    buffer = BytesIO()
    with engine.connect() as conn, etree.xmlfile(buffer, encoding="utf-8") as document:
        document.write_declaration()
        with document.element(q("core", "CityModel"), nsmap=namespaces):
            if envelope:
                document.write(envelope_element(envelope, srs_name, namespaces))
            document.flush()
            yield _drain(buffer)
            for start in range(0, len(building_ids), batch_size):
                batch = load_batch(conn, building_ids[start : start + batch_size], ade)
                for building in batch.buildings:
                    building_id = building["id"]
                    document.write(
                        building_member(
                            building,
                            batch.surfaces.get(building_id, []),
                            batch.openings.get(building_id, []),
                            batch.generic_attributes.get(building_id, []),
                            srs_name,
                            ids,
                            ade,
                            batch.ade,
                            namespaces,
                        )
                    )
                if ade:
                    for library_member in ade.extra_members(batch.ade, ids):
                        document.write(library_member)
                document.flush()
                yield _drain(buffer)
    yield _drain(buffer)
