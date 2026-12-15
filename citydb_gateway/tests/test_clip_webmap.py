"""Offline checks of stored clips and the virtual web-map layer."""

from lxml import etree

from app.clip.session import clip_id
from app.vis import clip_layer

MASTER = {"version": "1.0.0", "layername": "torino_v2.5", "fileextension": ".kml", "displayform": "collada",
          "colnum": 100, "rownum": 50, "bbox": {"xmin": 7.0, "xmax": 8.0, "ymin": 45.0, "ymax": 45.5}}


def test_clip_id_is_stable_under_float_noise_and_layer_order():
    a = clip_id("POLYGON((396000 4990000, 396100 4990000, 396100 4990100, 396000 4990000))", True, ["roads", "buildings"])
    b = clip_id("POLYGON((396000.0000001 4990000, 396100 4990000, 396100 4990100, 396000.0000001 4990000))", True,
                ["buildings", "roads"])
    assert a == b and len(a) == 20
    assert a != clip_id("POLYGON((396000 4990000, 396100 4990000, 396100 4990100, 396000 4990000))", False, ["roads", "buildings"])


def test_window_snaps_to_the_grid_with_a_margin():
    window = clip_layer.grid_window(MASTER, [7.255, 45.123, 7.271, 45.131])  # tiles are 0.01 x 0.01 degrees
    assert window == clip_layer.Window(r0=11, r1=14, c0=24, c1=28)
    virtual = clip_layer.virtual_master(MASTER, window)
    assert (virtual["rownum"], virtual["colnum"]) == (4, 5)
    assert abs(virtual["bbox"]["xmin"] - 7.24) < 1e-9 and abs(virtual["bbox"]["ymax"] - 45.15) < 1e-9
    assert virtual["layername"] == "torino_v2.5"  # the client builds tile names from it
    assert clip_layer.original_tile(window, 0, 0) == (11, 24)
    assert clip_layer.original_tile(window, 4, 0) is None


def test_window_is_clamped_and_none_outside():
    assert clip_layer.grid_window(MASTER, [6.0, 44.0, 7.005, 45.002]) == clip_layer.Window(0, 1, 0, 1)
    assert clip_layer.grid_window(MASTER, [9.0, 46.0, 9.1, 46.1]) is None


def test_placemarks_are_filtered_by_gmlid():
    kml = b"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>t</name>
<Placemark id="COLLADA_b_1"><name>b_1</name><Model><Link><href>1/b_1.dae</href></Link></Model></Placemark>
<Placemark id="COLLADA_b_2"><name>b_2</name><Model><Link><href>2/b_2.dae</href></Link></Model></Placemark>
</Document></kml>"""
    filtered, kept = clip_layer.filter_placemarks(kml, {"b_2"})
    root = etree.fromstring(filtered)
    names = [n.text for n in root.iter("{http://www.opengis.net/kml/2.2}name")]
    assert kept == 1 and names == ["t", "b_2"]


def test_webmap_layers_setting():
    assert clip_layer.webmap_layers("buildings:torino_v2.5, relief:torino_relief,bad,") == [
        ("buildings", "torino_v2.5"), ("relief", "torino_relief")]
    assert clip_layer.MODEL_FILE.match("629248/b_11072.glb")
    assert not clip_layer.MODEL_FILE.match("../secret.glb")


def test_example_clip_id_matches_the_example_polygon():
    from app.clip.region import build_region, parse_polygon_text
    from app.clip.store import LAYERS
    from app.routers.clip import EXAMPLE_CLIP_ID, EXAMPLE_POLYGON_WKT

    region = build_region(parse_polygon_text(EXAMPLE_POLYGON_WKT), 4326, 32632)
    assert clip_id(region.wkt, True, list(LAYERS)) == EXAMPLE_CLIP_ID
