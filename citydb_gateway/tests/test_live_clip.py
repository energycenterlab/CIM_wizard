"""Live checks of the polygon clip (run: pytest -m live)."""

import json
import re
import struct
from urllib.parse import urlparse

import pytest

from app.routers.clip import EXAMPLE_POLYGON_GEOJSON, EXAMPLE_POLYGON_WKT
from app.settings import get_settings
from app.validation.cityjson import validate_cityjson
from app.validation.xsd import validate_citygml

pytestmark = pytest.mark.live

URL = "/api/v1/clip/{}"


def test_geojson_has_every_layer_inside_the_polygon(live_client):
    r = live_client.get(URL.format("geojson"), params={"polygon": EXAMPLE_POLYGON_WKT})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/geo+json")
    collection = r.json()
    layers = {feature["properties"]["layer"] for feature in collection["features"]}
    buildings = [f for f in collection["features"] if f["properties"]["object_class"] == "Building"]
    assert buildings and all(f["properties"]["class"] == "habitation" for f in buildings[:1])
    assert layers == {"buildings", "relief", "roads", "railways", "vegetation", "furniture", "water", "generic"}
    assert int(r.headers["x-object-count"]) == sum(collection["clip"]["counts"].values())
    lon_min, lat_min, lon_max, lat_max = 7.697, 45.0635, 7.6992, 45.0651
    for feature in collection["features"]:
        if feature["properties"].get("clipped"):
            flat = _points(feature["geometry"])
            assert all(lon_min - 1e-6 <= x <= lon_max + 1e-6 and lat_min - 1e-6 <= y <= lat_max + 1e-6 for x, y, _ in flat)


def _points(geometry):
    def walk(value):
        if isinstance(value[0], (int, float)):
            yield value
        else:
            for item in value:
                yield from walk(item)
    return list(walk(geometry["coordinates"]))


def test_citygml_is_xsd_valid(live_client):
    r = live_client.get(URL.format("citygml"), params={"polygon": EXAMPLE_POLYGON_WKT})
    assert r.status_code == 200
    report = validate_citygml(r.content, engine="lxml")
    assert report.valid, report.errors[:5]
    for tag in (b"<bldg:Building", b"<dem:TINRelief", b"<tran:Road", b"<tran:Railway", b"<veg:SolitaryVegetationObject",
                b"<frn:CityFurniture", b"<wtr:WaterBody", b"<gen:GenericCityObject"):
        assert tag in r.content


def test_cityjson_post_is_schema_valid(live_client):
    r = live_client.post(URL.format("cityjson"), json=EXAMPLE_POLYGON_GEOJSON)
    assert r.status_code == 200
    document = r.json()
    report = validate_cityjson(document)
    assert report.valid, report.errors[:5]
    assert "geometry-templates" in document


def test_glb_manifest_and_layers_share_one_origin(live_client):
    r = live_client.get(URL.format("glb"), params={"polygon": EXAMPLE_POLYGON_WKT})
    assert r.status_code == 200
    manifest = r.json()
    assert manifest["crs"] == "EPSG:32632" and len(manifest["origin"]) == 3
    assert {entry["layer"] for entry in manifest["glb"]} == {
        "buildings", "relief", "roads", "railways", "vegetation", "furniture", "water", "generic"}
    for entry in manifest["glb"]:
        glb = live_client.get(urlparse(entry["url"]).path)
        assert glb.status_code == 200 and glb.headers["content-type"] == "model/gltf-binary"
        magic, version, length = struct.unpack("<4sII", glb.content[:12])
        assert (magic, version, length) == (b"glTF", 2, len(glb.content))
        gltf = json.loads(glb.content[20 : 20 + struct.unpack("<I", glb.content[12:16])[0]])
        assert gltf["asset"]["extras"]["origin"] == manifest["origin"]
        assert gltf["asset"]["extras"]["layer"] == entry["layer"]
        assert len(gltf["nodes"]) >= entry["objects"] > 0
    again = live_client.post(URL.format("glb"), json=EXAMPLE_POLYGON_GEOJSON).json()
    assert again["clip_id"] == manifest["clip_id"]  # the same area gives the same clip
    assert live_client.get(f"/api/v1/clip/glb/{manifest['clip_id']}").json()["glb"] == manifest["glb"]


def test_webmap_link_and_virtual_layer(live_client):
    r = live_client.get(URL.format("webmap"), params={"polygon": EXAMPLE_POLYGON_WKT})
    assert r.status_code == 200
    body = r.json()
    assert body["url"].startswith(get_settings().VIS_PUBLIC_BASE_URL) and "3dwebclient" in body["url"]
    buildings = next(layer for layer in body["layers_shown"] if layer["vis_layer"] == "torino_v2.5")
    master_path = urlparse(buildings["master_json"]).path
    master = live_client.get(master_path).json()
    base = master_path.rsplit("/", 1)[0]
    names = set()
    for row in range(master["rownum"]):
        for col in range(master["colnum"]):
            tile = live_client.get(f"{base}/Tiles/{row}/{col}/{master['layername']}_Tile_{row}_{col}_collada.kml")
            assert tile.status_code == 200
            names.update(re.findall(r"<name>(b_\d+)</name>", tile.text))
    assert len(names) == buildings["objects"] == 9
    redirect = live_client.get(URL.format("webmap"), params={"polygon": EXAMPLE_POLYGON_WKT, "open": "true"},
                               follow_redirects=False)
    assert redirect.status_code == 307 and redirect.headers["location"] == body["url"]


def test_errors(live_client):
    assert live_client.get(URL.format("shp"), params={"polygon": EXAMPLE_POLYGON_WKT}).status_code == 422
    big = "POLYGON((7.6 45.0, 7.8 45.0, 7.8 45.1, 7.6 45.1, 7.6 45.0))"
    assert live_client.get(URL.format("geojson"), params={"polygon": big}).status_code == 413
    nothing = "POLYGON((7.0 44.0, 7.001 44.0, 7.001 44.001, 7.0 44.0))"
    assert live_client.get(URL.format("geojson"), params={"polygon": nothing}).status_code == 404
