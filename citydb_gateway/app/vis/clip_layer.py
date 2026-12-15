"""Virtual 3DCityDB web-map layers for a clip, built from the Importer/Exporter VIS tiles.

The 3DCityDB web client (3dwebclient, CitydbKmlTilingManager.js) loads a layer from its
MasterJSON (`bbox`, `colnum`, `rownum`, `layername`, `displayform`, `fileextension`) and builds
every tile URL from the MasterJSON's own folder:
    <folder>/Tiles/<row>/<col>/<layername>_Tile_<row>_<col>_<displayform><fileextension>
with row/col counted from the bbox's south-west corner. A model link inside a tile KML is
always resolved against the tile's folder (CitydbKmlDataSource.js: hostAndPath + "/" + href,
first as .gltf, then .glb), so models must be served next to the tiles.

For a clip the gateway serves, under /api/v1/clip/webmap/<clip_id>/<vis layer>/:
- a MasterJSON whose bbox is the original grid cut down to the tiles around the polygon
  (one tile of margin), so virtual tile (r, c) is original tile (r0 + r, c0 + c);
- each tile KML with only the placemarks of the clip's objects (placemark <name> = gml:id of
  the top-level object, as the clip selected them from the database);
- the model files of those tiles, read from the VIS export.
Nothing is converted or cut: relief, roads and water show whole objects, as exported.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import httpx
from fastapi import HTTPException
from lxml import etree

from app.settings import get_settings
from app.vis.layers import MASTER_SUFFIX, VisLayer

KML_NS = "http://www.opengis.net/kml/2.2"
MODEL_FILE = re.compile(r"^\d+/[A-Za-z0-9_.\-]+\.(glb|gltf|dae|png|jpe?g)$")
TILE_KML = re.compile(r"^[A-Za-z0-9_.\-]+\.kml$")
MARGIN_TILES = 1


def webmap_layers(setting: str | None = None) -> list[tuple[str, str]]:
    """[(clip layer, VIS layer name)] from CLIP_WEBMAP_LAYERS ("buildings:torino_v2.5,...")."""
    pairs = []
    for item in (setting if setting is not None else get_settings().CLIP_WEBMAP_LAYERS).split(","):
        if ":" in item:
            clip_layer, vis_name = (part.strip() for part in item.split(":", 1))
            if clip_layer and vis_name:
                pairs.append((clip_layer, vis_name))
    return pairs


@dataclass(frozen=True)
class VisFolder:
    """Where one VIS layer's files are, relative to the web map's /data/."""

    layer: VisLayer
    folder: str  # e.g. "torino_v2.5" ("" for layers at the top of webmap-data)
    master_file: str  # e.g. "torino_v2.5_collada_MasterJSON.json"

    @classmethod
    def of(cls, layer: VisLayer) -> VisFolder:
        prefix = get_settings().VIS_PUBLIC_BASE_URL.rstrip("/") + "/data/"
        if not layer.master_json_url.startswith(prefix):
            raise HTTPException(502, detail=f"VIS layer {layer.name} is not under {prefix}")
        relative = PurePosixPath(layer.master_json_url[len(prefix):])
        return cls(layer, "" if str(relative.parent) == "." else str(relative.parent), relative.name)

    def relative(self, *parts: str) -> str:
        return "/".join(part for part in (self.folder, *parts) if part)


def local_path(relative: str) -> Path | None:
    """The file in VIS_DATA_DIR, or None when the folder is not mounted (then use HTTP)."""
    root = get_settings().VIS_DATA_DIR
    if root is None or not root.is_dir():
        return None
    path = (root / relative).resolve()
    if root.resolve() not in path.parents:
        raise HTTPException(404, detail="Not found")
    return path


def read_bytes(relative: str) -> bytes | None:
    """A VIS file's content, or None if it does not exist."""
    path = local_path(relative)
    if path is not None:
        return path.read_bytes() if path.is_file() else None
    url = f"{get_settings().VIS_PUBLIC_BASE_URL.rstrip('/')}/data/{relative}"
    try:
        response = httpx.get(url, timeout=20)
    except httpx.HTTPError as error:
        raise HTTPException(502, detail=f"VIS web map unreachable: {error}") from error
    return response.content if response.status_code == 200 else None


def export_time(relative: str) -> str | None:
    path = local_path(relative)
    if path is None or not path.is_file():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Window:
    """Original tile rows r0..r1 and columns c0..c1 (inclusive) around a clip."""

    r0: int
    r1: int
    c0: int
    c1: int


def grid_window(master: dict[str, Any], bbox_4326: list[float], margin: int = MARGIN_TILES) -> Window | None:
    """Tiles of the layer's grid that cover `bbox_4326` (minLon, minLat, maxLon, maxLat), plus a margin.
    None when the clip is outside the layer."""
    box = master["bbox"]
    columns, rows = int(master["colnum"]), int(master["rownum"])
    dx = (box["xmax"] - box["xmin"]) / columns
    dy = (box["ymax"] - box["ymin"]) / rows
    c0 = math.floor((bbox_4326[0] - box["xmin"]) / dx) - margin
    c1 = math.floor((bbox_4326[2] - box["xmin"]) / dx) + margin
    r0 = math.floor((bbox_4326[1] - box["ymin"]) / dy) - margin
    r1 = math.floor((bbox_4326[3] - box["ymin"]) / dy) + margin
    c0, c1 = max(c0, 0), min(c1, columns - 1)
    r0, r1 = max(r0, 0), min(r1, rows - 1)
    if c0 > c1 or r0 > r1:
        return None
    return Window(r0, r1, c0, c1)


def virtual_master(master: dict[str, Any], window: Window) -> dict[str, Any]:
    """The layer's MasterJSON cut to the window: same tile size, bbox snapped to the grid."""
    box = master["bbox"]
    dx = (box["xmax"] - box["xmin"]) / int(master["colnum"])
    dy = (box["ymax"] - box["ymin"]) / int(master["rownum"])
    virtual = dict(master)
    virtual["colnum"] = window.c1 - window.c0 + 1
    virtual["rownum"] = window.r1 - window.r0 + 1
    virtual["bbox"] = {
        "xmin": box["xmin"] + window.c0 * dx,
        "xmax": box["xmin"] + (window.c1 + 1) * dx,
        "ymin": box["ymin"] + window.r0 * dy,
        "ymax": box["ymin"] + (window.r1 + 1) * dy,
    }
    return virtual


def original_tile(window: Window, row: int, col: int) -> tuple[int, int] | None:
    original = (window.r0 + row, window.c0 + col)
    if not (window.r0 <= original[0] <= window.r1 and window.c0 <= original[1] <= window.c1):
        return None
    return original


def filter_placemarks(kml: bytes, keep: set[str]) -> tuple[bytes, int]:
    """The tile KML with only the placemarks named in `keep`. Returns (KML, placemarks kept)."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(kml, parser)
    kept = 0
    for placemark in list(root.iter(f"{{{KML_NS}}}Placemark")):
        name = placemark.findtext(f"{{{KML_NS}}}name")
        if name is not None and name.strip() in keep:
            kept += 1
        else:
            placemark.getparent().remove(placemark)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), kept


def is_master_file(file_name: str) -> bool:
    return file_name.endswith(MASTER_SUFFIX)
