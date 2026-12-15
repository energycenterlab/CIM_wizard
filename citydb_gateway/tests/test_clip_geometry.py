"""Offline checks of the polygon clip: exact cutting, region parsing, triangulation, writers."""

import math

import numpy as np
import pytest
import shapely
from fastapi import HTTPException
from lxml import etree
from shapely.geometry import LineString, Polygon, box

from app.clip.geometry import (
    clip_line,
    clip_polygon,
    implicit_matrix,
    newell_normal,
    place_prototype,
    ring_array,
    triangulate,
)
from app.clip.out_citygml import _Writer
from app.clip.out_cityjson import _Builder
from app.clip.region import build_region, parse_polygon_body, parse_polygon_text
from app.clip.store import ClipObject, ClipResult, Implicit, Prototype, parse_layers
from app.exporters.citygml import IdRegistry
from app.exporters.cityjson import VertexPool

REGION = box(0, 0, 5, 5)


def test_sloped_face_is_cut_with_the_height_of_its_plane():
    face = Polygon([(0, 0, 0), (10, 0, 10), (10, 10, 10), (0, 10, 0)])  # z = x, facing up-west
    [piece] = clip_polygon(face, REGION)
    coordinates = np.asarray(piece.exterior.coords)
    assert np.allclose(coordinates[:, 2], coordinates[:, 0])
    assert math.isclose(piece.area, 25.0)
    original, cut = newell_normal(ring_array(face.exterior)), newell_normal(ring_array(piece.exterior))
    assert np.dot(original, cut) > 0  # same orientation


def test_inside_outside_and_vertical_faces():
    inside = Polygon([(1, 1, 3), (2, 1, 3), (2, 2, 3)])
    assert clip_polygon(inside, REGION) == [inside]
    assert clip_polygon(Polygon([(8, 8, 0), (9, 8, 0), (9, 9, 0)]), REGION) == []
    wall_in = Polygon([(1, 1, 0), (2, 1, 0), (2, 1, 3), (1, 1, 3)])
    wall_out = Polygon([(4, 1, 0), (8, 1, 0), (8, 1, 3), (4, 1, 3)])  # centre at x = 6
    assert clip_polygon(wall_in, REGION) == [wall_in]
    assert clip_polygon(wall_out, REGION) == []


def test_line_is_cut_with_interpolated_height_and_split_when_it_leaves():
    line = LineString([(-5, 1, 0), (10, 1, 15), (10, 4, 15), (-5, 4, 0)])
    parts = clip_line(line, REGION)
    assert [list(p.coords) for p in parts] == [[(0, 1, 5), (5, 1, 10)], [(5, 4, 10), (0, 4, 5)]]


def test_triangulation_keeps_holes_and_orientation():
    square = Polygon([(0, 0, 1), (4, 0, 1), (4, 4, 1), (0, 4, 1)], [[(1, 1, 1), (1, 2, 1), (2, 2, 1), (2, 1, 1)]])
    vertices, triangles = triangulate(square)
    area = sum(np.linalg.norm(np.cross(vertices[b] - vertices[a], vertices[c] - vertices[a])) / 2 for a, b, c in triangles)
    assert math.isclose(area, 15.0)
    normals = [np.cross(vertices[b] - vertices[a], vertices[c] - vertices[a])[2] for a, b, c in triangles]
    assert all(n > 0 for n in normals)


def test_prototype_placement_is_reference_plus_matrix():
    matrix = implicit_matrix("5 0 0 0 0 5 0 0 0 0 10 0 0 0 0 1")
    [placed] = place_prototype([Polygon([(0, 0, 0), (1, 0, 0), (1, 0, 1)])], matrix, (100, 200, 300))
    assert list(placed.exterior.coords)[:3] == [(100, 200, 300), (105, 200, 300), (105, 200, 310)]


def test_polygon_parsing():
    wkt = "POLYGON((7.68 45.06, 7.69 45.06, 7.69 45.07, 7.68 45.06))"
    assert parse_polygon_text(wkt).geom_type == "Polygon"
    geojson = '{"type": "Polygon", "coordinates": [[[7.68, 45.06], [7.69, 45.06], [7.69, 45.07], [7.68, 45.06]]]}'
    assert parse_polygon_text(geojson).equals(parse_polygon_text(wkt))
    feature = {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[7.68, 45.06], [7.69, 45.06], [7.69, 45.07], [7.68, 45.06]]]}}
    assert parse_polygon_body(feature).geom_type == "Polygon"
    for bad in ("POINT(7 45)", "nonsense", '{"type": "LineString", "coordinates": [[0, 0], [1, 1]]}'):
        with pytest.raises(HTTPException) as error:
            parse_polygon_text(bad)
        assert error.value.status_code == 400


def test_region_checks_area_and_coordinates():
    small = parse_polygon_text("POLYGON((7.68 45.06, 7.681 45.06, 7.681 45.061, 7.68 45.061, 7.68 45.06))")
    region = build_region(small, 4326, 32632)
    assert 7000 < region.area_m2 < 9000  # about 79 m x 111 m
    with pytest.raises(HTTPException) as error:
        build_region(parse_polygon_text("POLYGON((7.6 45.0, 7.8 45.0, 7.8 45.1, 7.6 45.1, 7.6 45.0))"), 4326, 32632)
    assert error.value.status_code == 413
    with pytest.raises(HTTPException):  # latitude and longitude swapped
        build_region(parse_polygon_text("POLYGON((45.06 7.68, 45.07 7.68, 45.07 7.69, 45.06 7.68))"), 4326, 32632)


def test_layers():
    assert parse_layers(None) == {"buildings", "relief", "roads", "railways", "vegetation", "furniture", "water", "generic"}
    assert parse_layers("Relief, roads") == {"relief", "roads"}
    with pytest.raises(HTTPException):
        parse_layers("cars")


def _tiny_result():
    region = build_region(parse_polygon_text("POLYGON((7.68 45.06, 7.681 45.06, 7.681 45.061, 7.68 45.061, 7.68 45.06))"), 4326, 32632)
    road = ClipObject(id=1, gmlid="road_1", cls="Road", layer="roads", attributes={"function": "tronco ordinario"}, children=[2])
    area = ClipObject(id=2, gmlid="road_1_ta", cls="TrafficArea", layer="roads", parent=1, lod=2, cut=True,
                      attributes={"surface_material": "pavimentato"},
                      surfaces=[Polygon([(0, 0, 1), (4, 0, 1), (4, 4, 1), (0, 4, 1)])])
    tree = ClipObject(id=3, gmlid="tree_1", cls="SolitaryVegetationObject", layer="vegetation", lod=2,
                      attributes={"height": 10.0, "height_unit": "m", "species": "Tilia"},
                      implicit=Implicit(9, (1.0, 1.0, 1.0), implicit_matrix("1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"),
                                        "1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"))
    prototype = Prototype(9, "proto_tree", [Polygon([(0, 0, 0), (1, 0, 0), (1, 0, 1)])])
    return ClipResult(region, [], {1: road, 2: area, 3: tree}, {9: prototype})


def test_cityjson_builder_merges_traffic_areas_and_uses_templates():
    result = _tiny_result()
    builder = _Builder(result, VertexPool((0, 0, 0)), IdRegistry())
    for item in result.roots():
        builder.add(item)
    road = builder.city_objects["road_1"]
    semantic = road["geometry"][0]["semantics"]["surfaces"][0]
    assert semantic == {"type": "TrafficArea", "id": "road_1_ta", "surfaceMaterial": "pavimentato", "clipped": True}
    tree = builder.city_objects["tree_1"]
    assert tree["geometry"][0]["type"] == "GeometryInstance" and builder.templates


def test_citygml_writer_nests_traffic_areas_and_reuses_prototypes():
    result = _tiny_result()
    second = ClipObject(id=4, gmlid="tree_2", cls="SolitaryVegetationObject", layer="vegetation", lod=2,
                        implicit=result.objects[3].implicit)
    result.objects[4] = second
    writer = _Writer(result, "EPSG:32632", IdRegistry())
    xml = b"".join(etree.tostring(writer.member(item)) for item in result.roots())
    assert xml.count(b"<tran:TrafficArea") == 1 and b"<tran:surfaceMaterial>pavimentato" in xml
    assert xml.count(b'gml:id="proto_tree"') == 1 and b'xlink:href="#proto_tree"' in xml
    assert b'<veg:height uom="m">10</veg:height>' in xml
