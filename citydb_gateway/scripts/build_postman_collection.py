"""Build the Postman collection, environments and OpenAPI file for the gateway.

    cd citydb_gateway
    python scripts/build_postman_collection.py             # from the OpenAPI spec only
    python scripts/build_postman_collection.py --examples  # also record example responses (needs .env + DB)

Writes `docs/openapi.json` and `docs/postman/`:
- `CityDB-Gateway.postman_collection.json`: one folder per tag, one request per route, and a
  `{{baseUrl}}` variable. With `--examples`, each request also gets a recorded response, shortened.
- `CityDB-Gateway-<name>.postman_environment.json`: one environment per entry of `SERVERS`.

Everything is generated from the FastAPI app, so `/docs`, the OpenAPI file and Postman stay in step.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from app.api_docs import (  # noqa: E402
    EXAMPLE_BBOX,
    EXAMPLE_GMLID,
    EXAMPLE_LAYER,
    TAGS,
)

COLLECTION_SCHEMA = "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"
NAMESPACE = uuid.UUID("6f1c2a52-6f0e-4c55-9d1e-3c2d5b7a9e10")
SERVERS = {
    "local": ("http://localhost:8012", "Local development server"),
    "server": ("http://130.192.238.11:8012", "Gateway on 130.192.238.11 (once deployed)"),
}
MAX_LIST_ITEMS = 2
MAX_TEXT_LINES = 45
ADE_EXCERPT_LINES = 30
# Static files whose example would only repeat the file itself.
NO_EXAMPLE = {str(uuid.uuid5(NAMESPACE, "get//api/v1/schemas/cityjson/{file_name}"))}
ADE_OBJECT = re.compile(r"^\s*<nrg3:[A-Z]")
NS_DECLARATION = re.compile(r' xmlns:(\w+)="([^"]*)"')

# Values that make each request work as sent. Parameters listed here are enabled; other optional
# parameters are included but disabled, so readers see them without sending them.
REQUEST_VALUES: dict[tuple[str, str], dict[str, Any]] = {
    ("get", "/api/v1/buildings"): {"bbox": EXAMPLE_BBOX, "limit": 10},
    ("get", "/api/v1/export/citygml"): {"gmlid": EXAMPLE_GMLID, "ade": "true", "validate": "false"},
    ("get", "/api/v1/export/cityjson"): {"gmlid": EXAMPLE_GMLID, "ade": "true", "validate": "false"},
    ("get", "/api/v1/vis/viewer-link"): {"layer": EXAMPLE_LAYER},
    ("get", "/api/v1/vis/thematic"): {"gmlid": f"eq.{EXAMPLE_GMLID}"},
    ("post", "/api/v1/validate/citygml"): {"engine": "lxml"},
}


def stable_id(*parts: str) -> str:
    return str(uuid.uuid5(NAMESPACE, "/".join(parts)))


def as_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return as_text(value[0]) if value else ""
    return "" if value is None else str(value)


def parameter_example(parameter: dict[str, Any]) -> Any:
    schema = parameter.get("schema", {})
    if "examples" in schema:
        return schema["examples"][0]
    if "example" in parameter:
        return parameter["example"]
    return schema.get("default")


def parameter_description(parameter: dict[str, Any]) -> str:
    text = parameter.get("description") or parameter.get("schema", {}).get("description", "")
    schema = parameter.get("schema", {})
    if "default" in schema:
        text += f" (default: {as_text(schema['default'])})"
    if parameter.get("required"):
        text += " (required)"
    return text.strip()


def build_url(path: str, parameters: list[dict[str, Any]], values: dict[str, Any]) -> dict[str, Any]:
    """A v2.1 URL. Path parameters become `{{name}}` collection variables (see `path_variables`)."""
    segments = ["{{" + segment[1:-1] + "}}" if segment.startswith("{") else segment for segment in path.strip("/").split("/")]
    query = []
    for parameter in parameters:
        name = parameter["name"]
        value = as_text(values.get(name, parameter_example(parameter)))
        if parameter["in"] == "query":
            query.append({
                "key": name,
                "value": value,
                "description": parameter_description(parameter),
                "disabled": name not in values and not parameter.get("required", False),
            })
    enabled = [f"{item['key']}={item['value']}" for item in query if not item["disabled"]]
    raw = "{{baseUrl}}/" + "/".join(segments) + ("?" + "&".join(enabled) if enabled else "")
    url: dict[str, Any] = {"raw": raw, "host": ["{{baseUrl}}"], "path": segments}
    if query:
        url["query"] = query
    return url


def path_variables(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """One collection variable per path parameter name, valued with its example."""
    variables: dict[str, dict[str, Any]] = {}
    for operations in spec["paths"].values():
        for operation in operations.values():
            for parameter in operation.get("parameters", []):
                if parameter["in"] == "path" and parameter["name"] not in variables:
                    variables[parameter["name"]] = {
                        "key": parameter["name"],
                        "value": as_text(parameter_example(parameter)),
                        "type": "string",
                    }
    return list(variables.values())


def multipart_body(spec: dict[str, Any], operation: dict[str, Any]) -> dict[str, Any] | None:
    content = operation.get("requestBody", {}).get("content", {})
    if "multipart/form-data" not in content:
        return None
    reference = content["multipart/form-data"]["schema"]["$ref"].rsplit("/", 1)[-1]
    schema = spec["components"]["schemas"][reference]
    fields = []
    for name, field in schema["properties"].items():
        is_file = field.get("format") == "binary"
        entry = {"key": name, "type": "file" if is_file else "text", "description": field.get("description", "")}
        entry["src" if is_file else "value"] = [] if is_file else ""
        fields.append(entry)
    return {"mode": "formdata", "formdata": fields}


def request_item(spec: dict[str, Any], method: str, path: str, operation: dict[str, Any]) -> dict[str, Any]:
    values = REQUEST_VALUES.get((method, path), {})
    request: dict[str, Any] = {
        "method": method.upper(),
        "header": [],
        "url": build_url(path, operation.get("parameters", []), values),
        "description": operation.get("description", ""),
    }
    body = multipart_body(spec, operation)
    if body is not None:
        request["body"] = body
    return {
        "id": stable_id(method, path),
        "name": operation.get("summary") or f"{method.upper()} {path}",
        "request": request,
        "response": [],
    }


def build_collection(spec: dict[str, Any]) -> dict[str, Any]:
    tag_order = [tag["name"] for tag in TAGS]
    folders: dict[str, dict[str, Any]] = {
        tag["name"]: {"id": stable_id("folder", tag["name"]), "name": tag["name"].capitalize(),
                      "description": tag["description"], "item": []}
        for tag in TAGS
    }
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            tag = (operation.get("tags") or ["meta"])[0]
            if tag not in folders:
                folders[tag] = {"id": stable_id("folder", tag), "name": tag.capitalize(), "item": []}
                tag_order.append(tag)
            folders[tag]["item"].append(request_item(spec, method, path, operation))
    info = spec["info"]
    return {
        "info": {
            "_postman_id": stable_id("collection"),
            "name": f"{info['title']} API",
            "description": info.get("description", ""),
            "schema": COLLECTION_SCHEMA,
            "version": info.get("version", ""),
        },
        "item": [folders[name] for name in tag_order if folders[name]["item"]],
        "variable": [{"key": "baseUrl", "value": SERVERS["local"][0], "type": "string"}, *path_variables(spec)],
    }


def build_environment(name: str, base_url: str) -> dict[str, Any]:
    return {
        "id": stable_id("environment", name),
        "name": f"CityDB Gateway - {name}",
        "values": [{"key": "baseUrl", "value": base_url, "type": "default", "enabled": True}],
        "_postman_variable_scope": "environment",
    }


# --- example responses -------------------------------------------------------------------------


def shorten(value: Any) -> Any:
    """Cut lists to MAX_LIST_ITEMS items, recursively, so examples stay readable.

    Short lists of numbers (coordinates, vertices, `transform.scale`, extents) stay whole.
    """
    if isinstance(value, list):
        if len(value) <= 6 and all(isinstance(item, (int, float)) for item in value):
            return value
        return [shorten(item) for item in value[:MAX_LIST_ITEMS]]
    if isinstance(value, dict):
        return {key: shorten(item) for key, item in value.items()}
    return value


def example_body(response) -> tuple[str, str, bool]:  # noqa: ANN001 - httpx.Response
    """(body, Postman preview language, shortened?)."""
    content_type = response.headers.get("content-type", "")
    if "json" in content_type:
        data = response.json()
        short = shorten(data)
        return json.dumps(short, indent=2, ensure_ascii=False), "json", short != data
    if "xml" not in content_type:
        return response.text, "text", False
    lines = pretty_xml(response.content).splitlines()
    if len(lines) <= MAX_TEXT_LINES:
        return "\n".join(lines), "xml", False
    kept = lines[:MAX_TEXT_LINES]
    # Show where the first Energy ADE object (e.g. a ThermalZone) starts, with its property line.
    first_ade = next((index for index, line in enumerate(lines) if index > MAX_TEXT_LINES and ADE_OBJECT.search(line)), None)
    if first_ade is not None:
        kept += ["", "<!-- ... -->", "<!-- Energy ADE excerpt -->"] + lines[first_ade - 1:first_ade - 1 + ADE_EXCERPT_LINES]
    kept += ["", f"<!-- ... the full response has {len(lines)} lines ... -->"]
    return "\n".join(kept), "xml", True


def pretty_xml(document: bytes) -> str:
    """Indented XML without the namespace declarations repeated from the root element."""
    from lxml import etree

    parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(document, parser)
    root_namespaces = {prefix: uri for prefix, uri in root.nsmap.items() if prefix}
    lines = etree.tostring(root, pretty_print=True, encoding="unicode").splitlines()

    def drop_repeated(match: re.Match[str]) -> str:
        return "" if root_namespaces.get(match.group(1)) == match.group(2) else match.group(0)

    return "\n".join(lines[:1] + [NS_DECLARATION.sub(drop_repeated, line) for line in lines[1:]])


KEPT_HEADERS = ("content-type", "content-disposition", "x-building-count", "x-xsd-valid", "x-cityjson-valid")


def postman_example(item: dict[str, Any], name: str, response, original: dict[str, Any]) -> dict[str, Any]:  # noqa: ANN001
    body, language, shortened = example_body(response)
    headers = [{"key": key, "value": value} for key, value in response.headers.items() if key.lower() in KEPT_HEADERS]
    return {
        "id": stable_id(item["id"], name),
        "name": name + (" (shortened)" if shortened else ""),
        "originalRequest": original,
        "status": response.reason_phrase,
        "code": response.status_code,
        "_postman_previewlanguage": language,
        "header": headers,
        "body": body,
    }


def send(client, request: dict[str, Any], variables: dict[str, str], files: dict[str, Any] | None = None):  # noqa: ANN001
    url = request["url"]
    path = "/" + "/".join(url["path"])
    for key, value in variables.items():
        path = path.replace("{{" + key + "}}", value)
    params = [(item["key"], item["value"]) for item in url.get("query", []) if not item["disabled"]]
    return client.request(request["method"], path, params=params, files=files)


def with_variable(request: dict[str, Any], key: str, value: str) -> dict[str, Any]:
    """A copy of `request` with path variable or enabled query parameter `key` set to `value`."""
    copy = json.loads(json.dumps(request))
    url = copy["url"]
    url["path"] = [value if segment == "{{" + key + "}}" else segment for segment in url["path"]]
    for item in url.get("query", []):
        if item["key"] == key and not item["disabled"]:
            item["value"] = value
    enabled = [f"{q['key']}={q['value']}" for q in url.get("query", []) if not q["disabled"]]
    url["raw"] = "{{baseUrl}}/" + "/".join(url["path"]) + ("?" + "&".join(enabled) if enabled else "")
    return copy


def record_examples(collection: dict[str, Any]) -> None:
    from fastapi.testclient import TestClient

    from main import app

    items = {item["id"]: item for folder in collection["item"] for item in folder["item"]}
    variables = {variable["key"]: variable["value"] for variable in collection["variable"]}

    def item_for(method: str, path: str) -> dict[str, Any]:
        return items[stable_id(method, path)]

    # Recorded URLs (viewer link, CityJSON extension) should name the local server, not "testserver".
    with TestClient(app, base_url=SERVERS["local"][0]) as client:
        exported: dict[str, bytes] = {}
        for item in items.values():
            request = item["request"]
            files = None
            if "body" in request:
                kind = "citygml" if request["url"]["path"][-1] == "citygml" else "cityjson"
                document = exported.get(kind)
                if document is None:
                    continue
                suffix = ".gml" if kind == "citygml" else ".city.json"
                files = {"file": (f"{EXAMPLE_GMLID}{suffix}", document)}
            if item["id"] in NO_EXAMPLE:
                continue
            response = send(client, request, variables, files)
            if request["url"]["path"][-2:] == ["export", "citygml"]:
                exported["citygml"] = response.content
            if request["url"]["path"][-2:] == ["export", "cityjson"]:
                exported["cityjson"] = response.content
            item["response"].append(postman_example(item, f"{response.status_code} {response.reason_phrase}", response, request))

        # Validation examples need the exports above, which may come later in the folder order.
        for item in items.values():
            request = item["request"]
            if "body" not in request or item["response"]:
                continue
            kind = "citygml" if request["url"]["path"][-1] == "citygml" else "cityjson"
            suffix = ".gml" if kind == "citygml" else ".city.json"
            response = send(client, request, variables, {"file": (f"{EXAMPLE_GMLID}{suffix}", exported[kind])})
            item["response"].append(postman_example(item, f"{response.status_code} {response.reason_phrase}", response, request))

        # One error example per kind of failure readers will meet first.
        for method, path, key, value in (
            ("get", "/api/v1/buildings/{gmlid}", "gmlid", "no_such_building"),
            ("get", "/api/v1/buildings", "bbox", "7.7,45.0"),
        ):
            item = item_for(method, path)
            request = with_variable(item["request"], key, value)
            response = send(client, request, variables)
            item["response"].append(postman_example(item, f"{response.status_code} {response.reason_phrase}", response, request))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--examples", action="store_true", help="record example responses from the live database")
    parser.add_argument("--out", type=Path, default=PROJECT_DIR / "docs")
    args = parser.parse_args()

    from main import app

    spec = app.openapi()
    spec["servers"] = [{"url": url, "description": description} for url, description in SERVERS.values()]
    collection = build_collection(spec)
    if args.examples:
        record_examples(collection)

    postman_dir = args.out / "postman"
    postman_dir.mkdir(parents=True, exist_ok=True)
    (args.out / "openapi.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n")
    (postman_dir / "CityDB-Gateway.postman_collection.json").write_text(json.dumps(collection, indent=2, ensure_ascii=False) + "\n")
    for name, (base_url, _) in SERVERS.items():
        environment = build_environment(name, base_url)
        (postman_dir / f"CityDB-Gateway-{name}.postman_environment.json").write_text(json.dumps(environment, indent=2) + "\n")
    requests = sum(len(folder["item"]) for folder in collection["item"])
    examples = sum(len(item["response"]) for folder in collection["item"] for item in folder["item"])
    print(f"{requests} requests in {len(collection['item'])} folders, {examples} examples -> {postman_dir}")


if __name__ == "__main__":
    main()
