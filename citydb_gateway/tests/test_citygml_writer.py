"""Core CityGML writer, offline, with hand-made rows."""

from datetime import date

from lxml import etree
from shapely.geometry import Polygon

from app.citydb.geometry import BoundarySurface, BuildingOpening, GmlPolygon
from app.exporters.citygml import IdRegistry, building_member, q
from app.validation.xsd import validate_citygml

SRS = "urn:ogc:def:crs:EPSG::32632"
WALL_A = Polygon([(0, 0, 0), (10, 0, 0), (10, 0, 3), (0, 0, 3)])
WALL_B = Polygon([(10, 0, 0), (10, 10, 0), (10, 10, 3), (10, 0, 3)])
WINDOW = Polygon([(2, 0, 1), (4, 0, 1), (4, 0, 2), (2, 0, 2)])


def _building(**overrides):
    building = {
        "id": 1, "gmlid": "b_1", "name": "building 1", "description": None, "creation_date": None,
        "class": None, "function": "residential building", "usage": None,
        "year_of_construction": None, "year_of_demolition": None, "roof_type": None,
        "measured_height": 3.0, "measured_height_unit": "m",
        "storeys_above_ground": 1, "storeys_below_ground": None,
    }
    return building | overrides


def _wall(surface_id: int, polygon: Polygon, polygon_gmlid: str) -> BoundarySurface:
    return BoundarySurface(
        id=surface_id, gmlid=f"wall_{surface_id}", building_id=1, objectclass_id=34, lod=2,
        polygons=(GmlPolygon(id=surface_id * 10, gmlid=polygon_gmlid, polygon=polygon),),
    )


def _window(surface_id: int) -> BuildingOpening:
    return BuildingOpening(
        id=99, gmlid=None, building_id=1, surface_id=surface_id, objectclass_id=38, lod=3,
        polygons=(GmlPolygon(id=990, gmlid="win_poly", polygon=WINDOW),),
    )


def _document(member: etree._Element) -> bytes:
    model = etree.Element(q("core", "CityModel"), nsmap=member.nsmap)
    model.append(member)
    return etree.tostring(model, xml_declaration=True, encoding="utf-8")


def test_opening_shared_by_two_walls_is_written_once_then_referenced():
    surfaces = [_wall(1, WALL_A, "p1"), _wall(2, WALL_B, "p2")]
    member = building_member(_building(), surfaces, [_window(1), _window(2)], [], SRS, IdRegistry())
    openings = member.findall(f".//{q('bldg', 'opening')}")
    assert len(openings) == 2
    window_id = openings[0].find(q("bldg", "Window")).get(q("gml", "id"))
    assert window_id == "opening_99"
    assert openings[1].get(q("xlink", "href")) == f"#{window_id}"
    assert validate_citygml(_document(member)).valid


def test_polygon_id_equal_to_a_building_id_is_not_turned_into_an_xlink():
    member = building_member(_building(gmlid="dup"), [_wall(1, WALL_A, "dup")], [], [], SRS, IdRegistry())
    member_polygons = member.findall(f".//{q('gml', 'Polygon')}")
    assert len(member_polygons) == 1
    assert member_polygons[0].get(q("gml", "id")) is None


def test_year_is_a_four_digit_gyear_and_negative_storeys_are_left_out():
    building = _building(year_of_construction=date(985, 1, 1), storeys_above_ground=-1)
    member = building_member(building, [_wall(1, WALL_A, "p1")], [], [], SRS, IdRegistry())
    assert member.findtext(f".//{q('bldg', 'yearOfConstruction')}") == "0985"
    assert member.find(f".//{q('bldg', 'storeysAboveGround')}") is None
    assert validate_citygml(_document(member)).valid


def test_building_id_fallback_never_collides():
    ids = IdRegistry()
    ids.claim("bldg_1")
    member = building_member(_building(gmlid="1 not an NCName"), [_wall(1, WALL_A, "p1")], [], [], SRS, ids)
    feature = member.find(q("bldg", "Building"))
    assert feature.get(q("gml", "id")) == "bldg_1_1"
    stored = [element for element in feature.iter(q("gen", "stringAttribute")) if element.get("name") == "citydb_gmlid"]
    assert stored and stored[0].findtext(q("gen", "value")) == "1 not an NCName"


def test_first_chunk_carries_the_header_before_any_building():
    from unittest.mock import MagicMock

    from app.exporters.citygml import iter_citygml

    engine = MagicMock()
    chunks = iter_citygml(engine, [], SRS, (0, 0, 0, 1, 1, 1))
    first = next(chunks)
    assert b"<core:CityModel" in first and b"lowerCorner" in first
