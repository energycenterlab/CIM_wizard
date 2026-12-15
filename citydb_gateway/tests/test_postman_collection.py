"""The Postman collection covers every route of the OpenAPI spec and is well-formed v2.1."""

import importlib.util
import json
import re

from main import app
from app.settings import PROJECT_DIR

SPEC = importlib.util.spec_from_file_location("build_postman_collection", PROJECT_DIR / "scripts" / "build_postman_collection.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


def _requests(collection):
    return [item for folder in collection["item"] for item in folder["item"]]


def test_every_operation_has_one_request_in_its_tag_folder():
    spec = app.openapi()
    collection = builder.build_collection(spec)
    operations = {(method.upper(), path) for path, methods in spec["paths"].items() for method in methods}
    requests = {
        (item["request"]["method"], "/" + "/".join(re.sub(r"\{\{(\w+)\}\}", r"{\1}", segment) for segment in item["request"]["url"]["path"]))
        for item in _requests(collection)
    }
    assert requests == operations
    assert len(_requests(collection)) == len(operations)
    assert [folder["name"].lower() for folder in collection["item"]] == [
        "meta", "buildings", "export", "validate", "visualizer", "dynamizer", "eureca", "idf", "clip", "transit"]


def test_requests_are_ready_to_send():
    collection = builder.build_collection(app.openapi())
    assert collection["info"]["schema"] == builder.COLLECTION_SCHEMA
    variables = {variable["key"]: variable["value"] for variable in collection["variable"]}
    assert variables == {"baseUrl": "http://130.192.238.11:8012", "gmlid": "b_83",
                         "file_name": "energy-ade3-gateway.ext.json", "series_id": "1", "format": "geojson",
                         "clip_id": "9f715e60f9a564259920", "layer": "buildings"}
    for item in _requests(collection):
        url = item["request"]["url"]
        assert url["raw"].startswith("{{baseUrl}}/")
        assert set(re.findall(r"\{\{(\w+)\}\}", url["raw"])) <= set(variables), item["name"]
        required = [query for query in url.get("query", []) if "(required)" in query["description"]]
        assert all(not query["disabled"] and query["value"] for query in required), item["name"]
        assert item["name"] and not item["name"].startswith(("GET ", "POST ")), "every route needs a summary"


def test_upload_routes_send_a_file_field():
    collection = builder.build_collection(app.openapi())
    uploads = [item for item in _requests(collection) if item["request"]["method"] == "POST" and "validate" in item["request"]["url"]["path"]]
    assert len(uploads) == 2
    for item in uploads:
        assert item["request"]["body"]["mode"] == "formdata"
        assert item["request"]["body"]["formdata"][0]["key"] == "file"
        assert item["request"]["body"]["formdata"][0]["type"] == "file"


def test_clip_post_sends_a_geojson_body():
    collection = builder.build_collection(app.openapi())
    [item] = [i for i in _requests(collection) if i["request"]["method"] == "POST" and "clip" in i["request"]["url"]["path"]]
    body = item["request"]["body"]
    assert body["mode"] == "raw" and json.loads(body["raw"])["type"] == "Polygon"
    assert {"key": "Content-Type", "value": "application/json"} in item["request"]["header"]


def test_shorten_cuts_lists_recursively():
    assert builder.shorten({"a": [1, 2, 3, [4, 5, 6]], "b": [[7, 8, 9]] * 5}) == {"a": [1, 2], "b": [[7, 8, 9]] * 2}
    assert builder.shorten(list(range(7))) == [0, 1]


def test_pretty_xml_drops_repeated_namespace_declarations():
    document = (
        b'<a:root xmlns:a="urn:a" xmlns:b="urn:b"><b:child xmlns:a="urn:a" xmlns:b="urn:b" xmlns:c="urn:other">'
        b"<c:leaf/></b:child></a:root>"
    )
    lines = builder.pretty_xml(document).splitlines()
    assert lines[1].strip() == '<b:child xmlns:c="urn:other">'


def test_committed_collection_matches_the_routes():
    committed = json.loads((PROJECT_DIR / "docs" / "postman" / "CityDB-Gateway.postman_collection.json").read_text())
    fresh = builder.build_collection(app.openapi())
    names = lambda collection: [(item["name"], item["request"]["url"]["raw"]) for item in _requests(collection)]  # noqa: E731
    assert names(committed) == names(fresh), "run scripts/build_postman_collection.py --examples"
