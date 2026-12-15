"""Catalogue of the 3DCityDB VIS layers (impexp `export-vis` output) behind the web map on :28000.

Each layer is described by a `<name>_<displayform>_MasterJSON.json` (keys: layername,
displayform, fileextension, colnum, rownum, bbox in EPSG:4326), either at the top of
`webmap-data` or one folder down. The gateway reads them from VIS_DATA_DIR when that
folder is mounted (the server deployment); otherwise it walks the directory listing the
web-map container serves under VIS_PUBLIC_BASE_URL/data/ (local development).

Measured 2026-11-18 on 130.192.238.11:28000: 31 MasterJSON files (torino_v2.1–v2.4,
windows, trees, relief, roads, water, alderaan, ...); /data/ listings are HTML with
`href="/data/<path>"` links. Viewer links follow the format in
env_info_modeler/core_logic/landmarks/viewer_link.txt.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx

MASTER_SUFFIX = "_MasterJSON.json"
_HREF = re.compile(r'href="(/data/[A-Za-z0-9_.\-/]+)"')
# Folder names can contain dots (torino_v2.4), so a folder is anything without a file suffix.
_FILE = re.compile(r"\.(json|kml|kmz|glb|gltf|dae|png|jpe?g|xml|txt|html?|log|csv|zip|py|sh)$", re.IGNORECASE)
LAYER_TYPE = "vis-masterjson"
LAYER_DATA_TYPE = {"collada": "COLLADA/KML/glTF", "geometry": "COLLADA/KML/glTF", "extruded": "COLLADA/KML/glTF", "footprint": "COLLADA/KML/glTF"}


@dataclass(frozen=True)
class VisLayer:
    name: str
    display_form: str
    master_json_url: str
    file_extension: str | None
    bbox_4326: dict[str, float] | None
    tiles: dict[str, int] | None
    type: str = LAYER_TYPE

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def layer_from_master(master: dict[str, Any], url: str) -> VisLayer:
    tiles = None
    if "colnum" in master and "rownum" in master:
        tiles = {"columns": int(master["colnum"]), "rows": int(master["rownum"])}
    return VisLayer(
        name=str(master.get("layername") or url.rsplit("/", 1)[-1].removesuffix(MASTER_SUFFIX)),
        display_form=str(master.get("displayform", "unknown")),
        master_json_url=url,
        file_extension=master.get("fileextension"),
        bbox_4326=master.get("bbox"),
        tiles=tiles,
    )


def scan_directory(root: Path, base_url: str) -> list[VisLayer]:
    """MasterJSON files at depth 1 and 2 under `root` (the mounted webmap-data folder).
    A file that cannot be read (e.g. an export still being written) is skipped."""
    files = sorted([*root.glob(f"*{MASTER_SUFFIX}"), *root.glob(f"*/*{MASTER_SUFFIX}")])
    layers = []
    for path in files:
        relative = path.relative_to(root).as_posix()
        try:
            master = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        layers.append(layer_from_master(master, f"{base_url.rstrip('/')}/data/{relative}"))
    return layers


def _listing(client: httpx.Client, base_url: str, path: str) -> list[str]:
    response = client.get(f"{base_url}{path}")
    response.raise_for_status()
    return sorted({href for href in _HREF.findall(response.text) if ".." not in href})


def scan_http(base_url: str, timeout_s: float = 10.0) -> list[VisLayer]:
    """MasterJSON files found by walking the web map's /data/ listing two levels deep."""
    base = base_url.rstrip("/")
    master_paths: list[str] = []
    with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
        top = _listing(client, base, "/data/")
        master_paths.extend(path for path in top if path.endswith(MASTER_SUFFIX))
        folders = [path for path in top if path.count("/") == 2 and not _FILE.search(path)]
        for folder in folders:
            try:
                listing = _listing(client, base, folder + "/")
            except httpx.HTTPStatusError:  # a file the suffix list does not know, or an unreadable folder
                continue
            master_paths.extend(path for path in listing if path.endswith(MASTER_SUFFIX))
        layers = []
        for path in sorted(set(master_paths)):
            response = client.get(f"{base}{path}")
            try:
                master = response.json() if response.status_code == 200 else None
            except ValueError:
                master = None
            if isinstance(master, dict):
                layers.append(layer_from_master(master, f"{base}{path}"))
    return layers


def viewer_url(
    base_url: str,
    layers: list[VisLayer],
    thematic_url: str | None = None,
    title: str = "CityDB Gateway",
    camera: tuple[float, float, float] = (45.050, 7.690, 1500.0),
) -> str:
    """A 3dwebclient link that opens the given layers (same parameters as viewer_link.txt)."""
    latitude, longitude, height = camera
    query = [("t", title), ("s", "0"), ("ts", "0"), ("la", f"{latitude}"), ("lo", f"{longitude}"),
             ("h", f"{height}"), ("hd", "0"), ("p", "-35"), ("r", "0")]
    for index, layer in enumerate(layers):
        options = [
            ("u", layer.master_json_url), ("n", layer.name),
            ("ld", LAYER_DATA_TYPE.get(layer.display_form, "COLLADA/KML/glTF")),
            ("lp", "false"), ("lc", "true"), ("gv", "2.0"), ("a", "true"),
            ("tdu", thematic_url or ""), ("ds", "PostgreSQL" if thematic_url else "GoogleSheets"),
            ("tt", "Horizontal"), ("gc", ""), ("il", "0"), ("al", "1.7976931348623157e+308"),
            ("ac", "200"), ("av", "200"), ("msse", "16"),
        ]
        query.append((f"l_{index}", urlencode(options, quote_via=quote)))
    return f"{base_url.rstrip('/')}/3dwebclient/index.html?{urlencode(query, quote_via=quote)}"
