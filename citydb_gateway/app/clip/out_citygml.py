"""CityGML 2.0 of a clip: buildings (the export writer, with optional Energy ADE), relief,
transportation, vegetation, city furniture, generic objects and water bodies, in the storage CRS.

Element order follows the CityGML 2.0 XSDs (checked with the bundle in schemas/xsd). Implicit
geometries keep their prototype: the first object that uses one writes it in
`core:relativeGMLGeometry`, the others point to it with xlink:href.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from io import BytesIO
from typing import Any

from lxml import etree
from shapely.geometry import LineString, Polygon
from sqlalchemy import Engine

from app.clip.store import ClipObject, ClipResult, Prototype
from app.exporters.citygml import (
    NS,
    AdeWriter,
    IdRegistry,
    building_member,
    envelope_element,
    format_number,
    generic_attribute_elements,
    load_batch,
)

CLIP_NS = NS | {
    "dem": "http://www.opengis.net/citygml/relief/2.0",
    "tran": "http://www.opengis.net/citygml/transportation/2.0",
    "veg": "http://www.opengis.net/citygml/vegetation/2.0",
    "frn": "http://www.opengis.net/citygml/cityfurniture/2.0",
    "wtr": "http://www.opengis.net/citygml/waterbody/2.0",
}
_NAME_SEPARATOR = "--/\\--"
_PREFIX = {
    "ReliefFeature": "dem", "TINRelief": "dem",
    "Road": "tran", "Railway": "tran", "Track": "tran", "Square": "tran",
    "TrafficArea": "tran", "AuxiliaryTrafficArea": "tran",
    "SolitaryVegetationObject": "veg", "CityFurniture": "frn", "GenericCityObject": "gen",
    "WaterBody": "wtr", "WaterSurface": "wtr", "WaterGroundSurface": "wtr", "WaterClosureSurface": "wtr",
}


def q(prefix: str, local: str) -> str:
    return f"{{{CLIP_NS[prefix]}}}{local}"


def _pos_list(coordinates: Sequence[Sequence[float]]) -> str:
    return " ".join(format_number(round(float(value), 4)) for point in coordinates for value in point[:3])


def _ring(parent: etree._Element, coordinates: Sequence[Sequence[float]]) -> None:
    ring = etree.SubElement(parent, q("gml", "LinearRing"))
    etree.SubElement(ring, q("gml", "posList"), srsDimension="3").text = _pos_list(coordinates)


def _polygon(polygon: Polygon) -> etree._Element:
    element = etree.Element(q("gml", "Polygon"))
    _ring(etree.SubElement(element, q("gml", "exterior")), polygon.exterior.coords)
    for interior in polygon.interiors:
        _ring(etree.SubElement(element, q("gml", "interior")), interior.coords)
    return element


def _multi_surface(polygons: Sequence[Polygon], srs_name: str | None, gml_id: str | None = None) -> etree._Element:
    surface = etree.Element(q("gml", "MultiSurface"))
    if gml_id:
        surface.set(q("gml", "id"), gml_id)
    if srs_name:
        surface.set("srsName", srs_name)
        surface.set("srsDimension", "3")
    for polygon in polygons:
        etree.SubElement(surface, q("gml", "surfaceMember")).append(_polygon(polygon))
    return surface


def _composite_surface(polygons: Sequence[Polygon], srs_name: str) -> etree._Element:
    surface = etree.Element(q("gml", "CompositeSurface"), srsName=srs_name, srsDimension="3")
    for polygon in polygons:
        etree.SubElement(surface, q("gml", "surfaceMember")).append(_polygon(polygon))
    return surface


def _line_string(line: LineString) -> etree._Element:
    element = etree.Element(q("gml", "LineString"))
    etree.SubElement(element, q("gml", "posList"), srsDimension="3").text = _pos_list(line.coords)
    return element


def _multi_curve(lines: Sequence[LineString], srs_name: str) -> etree._Element:
    curve = etree.Element(q("gml", "MultiCurve"), srsName=srs_name, srsDimension="3")
    for line in lines:
        etree.SubElement(curve, q("gml", "curveMember")).append(_line_string(line))
    return curve


def _text(parent: etree._Element, prefix: str, local: str, value: Any, **attributes: str) -> None:
    if value is None or value == "":
        return
    etree.SubElement(parent, q(prefix, local), **attributes).text = str(value)


def _codes(parent: etree._Element, prefix: str, local: str, value: Any) -> None:
    """function/usage: 3DCityDB joins several values with its separator."""
    for part in str(value).split(_NAME_SEPARATOR) if value not in (None, "") else []:
        _text(parent, prefix, local, part)


class _Writer:
    def __init__(self, result: ClipResult, srs_name: str, ids: IdRegistry):
        self.result = result
        self.srs_name = srs_name
        self.ids = ids
        self.prototype_ids: dict[int, str] = {}

    def _feature(self, item: ClipObject, local: str | None = None) -> etree._Element:
        feature = etree.Element(q(_PREFIX[item.cls], local or item.cls))
        feature.set(q("gml", "id"), self.ids.claim_or_fallback(item.gmlid, f"{item.cls.lower()}_{item.id}"))
        _text(feature, "gml", "description", item.description)
        for name in (item.name or "").split(_NAME_SEPARATOR):
            _text(feature, "gml", "name", name or None)
        generic = list(item.generic)
        if item.lineage:
            generic.append({"name": "citydb_lineage", "type": "string", "value": item.lineage, "unit": None})
        if item.cut:
            generic.append({"name": "clipped", "type": "string", "value": "true", "unit": None})
        feature.extend(generic_attribute_elements(generic))
        return feature

    def _class_function_usage(self, feature: etree._Element, item: ClipObject, prefix: str) -> None:
        _text(feature, prefix, "class", item.attributes.get("class"))
        _codes(feature, prefix, "function", item.attributes.get("function"))
        _codes(feature, prefix, "usage", item.attributes.get("usage"))

    def _implicit(self, item: ClipObject) -> etree._Element:
        implicit = item.implicit
        prototype: Prototype | None = self.result.prototypes.get(implicit.prototype)
        element = etree.Element(q("core", "ImplicitGeometry"))
        if implicit.matrix_text:
            _text(element, "core", "transformationMatrix", " ".join(format_number(v) for v in implicit.matrix.ravel()))
        relative = etree.SubElement(element, q("core", "relativeGMLGeometry"))
        written = self.prototype_ids.get(implicit.prototype)
        if written:
            relative.set(q("xlink", "href"), f"#{written}")
        else:
            gml_id = self.ids.claim_or_fallback(prototype.gmlid if prototype else None, f"prototype_{implicit.prototype}", kind="prototype")
            self.prototype_ids[implicit.prototype] = gml_id
            relative.append(_multi_surface(prototype.polygons if prototype else [], None, gml_id))
        reference = etree.SubElement(element, q("core", "referencePoint"))
        point = etree.SubElement(reference, q("gml", "Point"), srsName=self.srs_name, srsDimension="3")
        _text(point, "gml", "pos", _pos_list([implicit.reference]))
        return element

    def _geometry_property(self, item: ClipObject) -> etree._Element | None:
        """The gml geometry of a vegetation/furniture/generic object's lodXGeometry."""
        if item.surfaces:
            return _multi_surface(item.surfaces, self.srs_name)
        if item.lines:
            return _multi_curve(item.lines, self.srs_name)
        return None

    # -- one writer per class --------------------------------------------------------------

    def relief(self, item: ClipObject) -> etree._Element:
        feature = self._feature(item)
        if item.cls == "ReliefFeature":
            _text(feature, "dem", "lod", item.lod if item.lod is not None else 2)
            for child_id in item.children:
                child = self.result.objects.get(child_id)
                if child is not None:
                    etree.SubElement(feature, q("dem", "reliefComponent")).append(self.relief(child))
            return feature
        _text(feature, "dem", "lod", item.lod if item.lod is not None else 2)
        tin = etree.SubElement(feature, q("dem", "tin"))
        surface = etree.SubElement(tin, q("gml", "TriangulatedSurface"), srsName=self.srs_name, srsDimension="3")
        patches = etree.SubElement(surface, q("gml", "trianglePatches"))
        for triangle in item.surfaces:
            patch = etree.SubElement(patches, q("gml", "Triangle"))
            _ring(etree.SubElement(patch, q("gml", "exterior")), triangle.exterior.coords)
        return feature

    def transportation(self, item: ClipObject) -> etree._Element:
        feature = self._feature(item)
        self._class_function_usage(feature, item, "tran")
        if item.cls in ("TrafficArea", "AuxiliaryTrafficArea"):
            _text(feature, "tran", "surfaceMaterial", item.attributes.get("surface_material"))
            etree.SubElement(feature, q("tran", f"lod{item.lod or 2}MultiSurface")).append(_multi_surface(item.surfaces, self.srs_name))
            return feature
        children = [self.result.objects[c] for c in item.children if c in self.result.objects]
        for kind in ("TrafficArea", "AuxiliaryTrafficArea"):
            for child in [c for c in children if c.cls == kind]:
                local = "trafficArea" if kind == "TrafficArea" else "auxiliaryTrafficArea"
                etree.SubElement(feature, q("tran", local)).append(self.transportation(child))
        for line in item.lines:
            network = etree.SubElement(feature, q("tran", "lod0Network"))
            composite = etree.SubElement(network, q("gml", "CompositeCurve"), srsName=self.srs_name, srsDimension="3")
            etree.SubElement(composite, q("gml", "curveMember")).append(_line_string(line))
        if item.surfaces:
            etree.SubElement(feature, q("tran", f"lod{item.lod or 2}MultiSurface")).append(_multi_surface(item.surfaces, self.srs_name))
        return feature

    def vegetation(self, item: ClipObject) -> etree._Element:
        feature = self._feature(item)
        self._class_function_usage(feature, item, "veg")
        attributes = item.attributes
        _text(feature, "veg", "species", attributes.get("species"))
        for key, local in (("height", "height"), ("trunk_diameter", "trunkDiameter"), ("crown_diameter", "crownDiameter")):
            if attributes.get(key) is not None:
                _text(feature, "veg", local, format_number(attributes[key]), uom=attributes.get(f"{key}_unit") or "m")
        self._lod_geometries(feature, item, "veg", terrain=False)
        return feature

    def furniture_or_generic(self, item: ClipObject) -> etree._Element:
        prefix = _PREFIX[item.cls]
        feature = self._feature(item)
        self._class_function_usage(feature, item, prefix)
        self._lod_geometries(feature, item, prefix, terrain=True)
        return feature

    def _lod_geometries(self, feature: etree._Element, item: ClipObject, prefix: str, terrain: bool) -> None:
        lod = item.lod if item.lod is not None else 2
        if prefix != "gen" and lod == 0:
            lod = 1
        geometry = self._geometry_property(item)
        if geometry is not None:
            etree.SubElement(feature, q(prefix, f"lod{lod}Geometry")).append(geometry)
        if item.implicit is not None:
            etree.SubElement(feature, q(prefix, f"lod{lod}ImplicitRepresentation")).append(self._implicit(item))

    def water(self, item: ClipObject) -> etree._Element:
        feature = self._feature(item)
        if item.cls == "WaterBody":
            self._class_function_usage(feature, item, "wtr")
            if item.surfaces:
                local = "lod1MultiSurface" if item.lod == 1 else "lod0MultiSurface"
                etree.SubElement(feature, q("wtr", local)).append(_multi_surface(item.surfaces, self.srs_name))
            for child_id in item.children:
                child = self.result.objects.get(child_id)
                if child is not None:
                    etree.SubElement(feature, q("wtr", "boundedBy")).append(self.water(child))
            return feature
        surface = etree.SubElement(feature, q("wtr", f"lod{item.lod or 2}Surface"))
        surface.append(_composite_surface(item.surfaces, self.srs_name))
        if item.cls == "WaterSurface":
            _text(feature, "wtr", "waterLevel", item.attributes.get("water_level"))
        return feature

    def member(self, item: ClipObject) -> etree._Element | None:
        layer_writer = {
            "relief": self.relief, "roads": self.transportation, "railways": self.transportation,
            "vegetation": self.vegetation, "furniture": self.furniture_or_generic,
            "generic": self.furniture_or_generic, "water": self.water,
        }.get(item.layer)
        if layer_writer is None:
            return None
        member = etree.Element(q("core", "cityObjectMember"), nsmap=CLIP_NS)
        member.append(layer_writer(item))
        return member


def _drain(buffer: BytesIO) -> bytes:
    data = buffer.getvalue()
    buffer.seek(0)
    buffer.truncate()
    return data


def iter_citygml(
    engine: Engine,
    result: ClipResult,
    srs_name: str,
    envelope: Sequence[float] | None,
    ade: AdeWriter | None = None,
    batch_size: int = 200,
) -> Iterator[bytes]:
    """The clip as one CityGML 2.0 document, streamed in chunks."""
    namespaces = dict(CLIP_NS)
    if ade:
        namespaces.update(ade.namespaces)
    ids = IdRegistry()
    writer = _Writer(result, srs_name, ids)
    buffer = BytesIO()
    with engine.connect() as conn, etree.xmlfile(buffer, encoding="utf-8") as document:
        document.write_declaration()
        with document.element(q("core", "CityModel"), nsmap=namespaces):
            if envelope:
                document.write(envelope_element(envelope, srs_name, namespaces))
            building_ids = result.building_ids
            for start in range(0, len(building_ids), batch_size):
                batch = load_batch(conn, building_ids[start : start + batch_size], ade)
                for building in batch.buildings:
                    building_id = building["id"]
                    document.write(
                        building_member(
                            building, batch.surfaces.get(building_id, []), batch.openings.get(building_id, []),
                            batch.generic_attributes.get(building_id, []), srs_name, ids, ade, batch.ade, namespaces,
                        )
                    )
                if ade:
                    for library_member in ade.extra_members(batch.ade, ids):
                        document.write(library_member)
                document.flush()
                yield _drain(buffer)
            for item in result.roots():
                member = writer.member(item)
                if member is not None:
                    document.write(member)
            document.flush()
            yield _drain(buffer)
    yield _drain(buffer)
