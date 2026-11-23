"""VIS layer catalogue, offline (a fake webmap-data folder)."""

import json
from urllib.parse import parse_qsl, urlparse

from app.vis.layers import _FILE, scan_directory, viewer_url

BASE = "http://webmap.example:28000"


def _master(folder, name, form):
    folder.mkdir(parents=True, exist_ok=True)
    content = {"layername": name, "displayform": form, "fileextension": ".kml", "colnum": 3, "rownum": 2,
               "bbox": {"xmin": 7.5, "xmax": 7.8, "ymin": 45.0, "ymax": 45.2}}
    (folder / f"{name}_{form}_MasterJSON.json").write_text(json.dumps(content))


def test_master_json_files_are_found_at_both_depths(tmp_path):
    _master(tmp_path, "torino", "collada")
    _master(tmp_path / "torino_v2.4", "torino_v2.4", "collada")
    _master(tmp_path / "torino_v2.4", "torino_v2.4", "footprint")
    layers = scan_directory(tmp_path, BASE)
    assert sorted((layer.name, layer.display_form) for layer in layers) == [
        ("torino", "collada"), ("torino_v2.4", "collada"), ("torino_v2.4", "footprint")
    ]
    nested = next(layer for layer in layers if layer.name == "torino_v2.4" and layer.display_form == "collada")
    assert nested.master_json_url == f"{BASE}/data/torino_v2.4/torino_v2.4_collada_MasterJSON.json"
    assert nested.tiles == {"columns": 3, "rows": 2}


def test_folder_names_with_dots_are_not_taken_for_files():
    assert not _FILE.search("/data/torino_v2.4")
    assert _FILE.search("/data/torino_collada_MasterJSON.json")


def test_viewer_link_carries_layer_url_and_thematic_source(tmp_path):
    _master(tmp_path / "torino_v2.4", "torino_v2.4", "collada")
    layer = scan_directory(tmp_path, BASE)[0]
    url = viewer_url(BASE, [layer], thematic_url="https://gw/api/v1/vis/thematic")
    query = dict(parse_qsl(urlparse(url).query))
    options = dict(parse_qsl(query["l_0"]))
    assert url.startswith(f"{BASE}/3dwebclient/index.html?")
    assert options["u"] == layer.master_json_url
    assert options["n"] == "torino_v2.4"
    assert options["tdu"] == "https://gw/api/v1/vis/thematic"
    assert options["ds"] == "PostgreSQL"
