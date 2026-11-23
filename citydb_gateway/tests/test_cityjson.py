"""CityJSON 2.0 exporter pieces and the offline validator."""

from lxml import etree
from shapely.geometry import Polygon

from app.citydb.geometry import BoundarySurface, BuildingOpening, GmlPolygon
from app.exporters.cityjson import (
    VertexPool,
    add_ade_content,
    building_geometry,
    element_to_json,
    polygon_boundary,
    uses_extension,
)
from app.validation.cityjson import validate_cityjson

NRG3 = "http://www.citygml.org/ade/energy/3.0"
GML = "http://www.opengis.net/gml"
WALL = Polygon([(100, 200, 10), (110, 200, 10), (110, 200, 13), (100, 200, 13)])
WINDOW = Polygon([(102, 200, 11), (104, 200, 11), (104, 200, 12), (102, 200, 12)])


def _document(city_objects, vertices, **extra):
    return {
        "type": "CityJSON",
        "version": "2.0",
        "transform": {"scale": [0.001, 0.001, 0.001], "translate": [100.0, 200.0, 10.0]},
        "CityObjects": city_objects,
        "vertices": vertices,
        **extra,
    }


def test_vertices_are_quantised_to_millimetres_and_deduplicated():
    pool = VertexPool((100.0, 200.0, 10.0))
    first = pool.add((100.0004, 200.0, 10.0))
    second = pool.add((100.0001, 200.0, 10.0))
    assert first == second
    assert pool.vertices == [[0, 0, 0]]


def test_ring_drops_closing_point_and_collapsed_polygon_is_skipped():
    pool = VertexPool((100.0, 200.0, 10.0))
    boundary = polygon_boundary(WALL, pool)
    assert boundary == [[0, 1, 2, 3]]
    sliver = Polygon([(100, 200, 10), (100.0001, 200, 10), (100.0002, 200, 10.0001), (100, 200, 10)])
    assert polygon_boundary(sliver, pool) is None


def test_building_geometry_has_semantics_and_windows_in_their_own_lod():
    pool = VertexPool((100.0, 200.0, 10.0))
    wall = BoundarySurface(1, "w1", 1, 34, 2, (GmlPolygon(1, "p1", WALL),))
    window = BuildingOpening(9, "o9", 1, 1, 38, 3, (GmlPolygon(2, "p2", WINDOW),))
    geometry = building_geometry([wall], [window], pool, {})
    assert [item["lod"] for item in geometry] == ["2", "3"]
    assert geometry[0]["semantics"]["surfaces"] == [{"type": "WallSurface"}]
    assert geometry[1]["semantics"]["surfaces"] == [{"type": "Window"}]
    document = _document({"b1": {"type": "Building", "geometry": geometry}}, pool.vertices)
    assert validate_cityjson(document).valid


def test_ade_party_wall_becomes_an_extension_semantic_surface():
    pool = VertexPool((100.0, 200.0, 10.0))
    party_wall = BoundarySurface(1, "pw", 1, 11085, 2, (GmlPolygon(1, None, WALL),))
    geometry = building_geometry([party_wall], [], pool, {11085: "PartyWallSurface"})
    assert geometry[0]["semantics"]["surfaces"] == [{"type": "+Energy-PartyWallSurface"}]


def test_measure_element_keeps_its_uom():
    element = etree.Element(f"{{{NRG3}}}heatCapacity", uom="J/K")
    element.text = "1200.5"
    assert element_to_json(element) == {"value": 1200.5, "uom": "J/K"}


def test_ade_zone_becomes_a_child_city_object():
    zone_property = etree.Element(f"{{{NRG3}}}thermalZone")
    zone = etree.SubElement(zone_property, f"{{{NRG3}}}ThermalZone", {f"{{{GML}}}id": "tz1"})
    etree.SubElement(zone, f"{{{NRG3}}}isHeated").text = "true"
    building_type = etree.Element(f"{{{NRG3}}}bdgType")
    building_type.text = "residential"
    city_objects = {"b1": {"type": "Building"}}
    add_ade_content("b1", city_objects["b1"], [zone_property, building_type], city_objects)
    assert city_objects["tz1"] == {"type": "+Energy-ThermalZone", "attributes": {"isHeated": True}, "parents": ["b1"]}
    assert city_objects["b1"]["children"] == ["tz1"]
    assert city_objects["b1"]["attributes"]["+Energy-bdgType"] == "residential"
    assert uses_extension({"CityObjects": city_objects})


def test_extension_objects_validate_against_the_gateway_extension():
    city_objects = {
        "b1": {"type": "Building", "children": ["tz1"], "attributes": {"+Energy-bdgIsProtected": False}},
        "tz1": {"type": "+Energy-ThermalZone", "parents": ["b1"], "attributes": {"isHeated": True}},
    }
    extensions = {"EnergyADE3": {"url": "https://host/api/v1/schemas/cityjson/energy-ade3-gateway.ext.json", "version": "0.2"}}
    assert validate_cityjson(_document(city_objects, [], extensions=extensions)).valid


def test_undeclared_extension_type_is_reported():
    report = validate_cityjson(_document({"x": {"type": "+Energy-Unknown"}}, []))
    assert not report.valid
    assert any("not declared" in issue.message for issue in report.errors)


def test_vertex_index_out_of_range_is_reported():
    geometry = [{"type": "MultiSurface", "lod": "2", "boundaries": [[[0, 1, 5]]]}]
    report = validate_cityjson(_document({"b1": {"type": "Building", "geometry": geometry}}, [[0, 0, 0], [1, 0, 0]]))
    assert any("out of range" in issue.message for issue in report.errors)


def test_child_that_does_not_list_its_parent_is_reported():
    city_objects = {"b1": {"type": "Building", "children": ["b2"]}, "b2": {"type": "BuildingPart"}}
    report = validate_cityjson(_document(city_objects, []))
    assert any("does not list" in issue.message for issue in report.errors)


def test_malformed_uploads_are_reported_not_raised():
    for document in ({"extensions": None}, {"CityObjects": {"a": None}}, {"vertices": 1},
                     {"extensions": {"E": {"url": []}}}, [1, 2]):
        report = validate_cityjson(document)
        assert not report.valid


def test_quantisation_spike_is_removed_from_a_ring():
    pool = VertexPool((0.0, 0.0, 0.0))
    # B is a spike: A -> B -> A' where A' quantises onto A
    spiky = Polygon([(0, 0, 0), (5, 5, 0), (0.0001, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)])
    boundary = polygon_boundary(spiky, pool)
    assert boundary is not None
    assert len(boundary[0]) == len(set(boundary[0]))


def test_semantics_values_must_match_the_boundaries():
    geometry = [{"type": "MultiSurface", "lod": "2", "boundaries": [[[0, 1, 2]], [[0, 2, 3]]],
                 "semantics": {"surfaces": [{"type": "WallSurface"}], "values": [0]}}]
    vertices = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    report = validate_cityjson(_document({"b1": {"type": "Building", "geometry": geometry}}, vertices))
    assert any("one entry per surface" in issue.message for issue in report.errors)


def test_parent_that_does_not_list_its_child_is_reported():
    city_objects = {"b1": {"type": "Building"}, "b2": {"type": "BuildingPart", "parents": ["b1"]}}
    report = validate_cityjson(_document(city_objects, []))
    assert any("does not list" in issue.message for issue in report.errors)


def test_generated_extension_declares_semantic_surfaces_with_a_type_enum():
    import json

    from app.settings import get_settings

    extension = json.loads((get_settings().SCHEMA_DIR / "cityjson" / "energy-ade3-gateway.ext.json").read_text())
    party_wall = extension["extraSemanticSurfaces"]["+Energy-PartyWallSurface"]
    assert party_wall["properties"]["type"]["enum"] == ["+Energy-PartyWallSurface"]
    assert party_wall["required"] == ["type"]
