"""Stored clips: what /clip/glb and /clip/webmap hand out an id for.

A clip is identified by a hash of its request (polygon in the storage CRS rounded to the
millimetre, cut, layers), so asking twice for the same area gives the same id and reuses the GLBs
already built. Each clip is a small JSON file (polygon, shared GLB origin, counts, and the
gml:ids of its top-level objects, which the web-map layers are filtered by) plus a folder of
per-layer GLBs built on first request. Files live in CLIP_CACHE_DIR (a Docker volume on the
server, so they survive redeploys) and are removed CLIP_KEEP_HOURS after their last use.
Writes are atomic (temp file + rename), so the two uvicorn workers can share the folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import shapely
from fastapi import HTTPException

from app.settings import get_settings


@dataclass
class ClipSession:
    id: str
    created: float
    srid: int
    polygon_wkt: str  # storage CRS
    cut: bool
    layers: list[str]
    origin: list[float]  # [E, N, H] in the storage CRS, shared by every GLB of the clip
    area_m2: float
    counts: dict[str, int]
    objects_per_layer: dict[str, int]
    bbox_4326: list[float]  # minLon, minLat, maxLon, maxLat of the polygon
    gmlids: dict[str, list[str]] = field(default_factory=dict)  # layer -> top-level gml:ids


def cache_dir() -> Path:
    configured = get_settings().CLIP_CACHE_DIR
    root = configured if configured is not None else Path(tempfile.gettempdir()) / "citydb_gateway_clips"
    root.mkdir(parents=True, exist_ok=True)
    return root


def clip_id(polygon_wkt: str, cut: bool, layers: list[str]) -> str:
    rounded = shapely.to_wkt(shapely.from_wkt(polygon_wkt), rounding_precision=3, trim=True)
    key = json.dumps({"polygon": rounded, "cut": cut, "layers": sorted(layers)}, sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:20]


def _valid_id(value: str) -> bool:
    return len(value) == 20 and all(c in "0123456789abcdef" for c in value)


def _json_path(identifier: str) -> Path:
    return cache_dir() / f"{identifier}.json"


def glb_path(identifier: str, layer: str) -> Path:
    return cache_dir() / identifier / f"{layer}.glb"


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def save(session: ClipSession) -> None:
    write_atomic(_json_path(session.id), json.dumps(asdict(session)).encode())


def touch(path: Path) -> None:
    try:
        os.utime(path)
    except OSError:
        pass


def load(identifier: str) -> ClipSession:
    """The stored clip, or 404 (unknown or expired id: create it again with /clip/glb or /clip/webmap)."""
    path = _json_path(identifier) if _valid_id(identifier) else None
    if path is None or not path.is_file():
        raise HTTPException(404, detail=f"No clip {identifier!r} (unknown or expired). Create it again with /clip/glb or /clip/webmap.")
    touch(path)
    return ClipSession(**json.loads(path.read_text()))


def exists(identifier: str) -> bool:
    return _json_path(identifier).is_file()


def cleanup() -> int:
    """Remove clips not used for CLIP_KEEP_HOURS. Returns how many were removed."""
    root = cache_dir()
    limit = time.time() - get_settings().CLIP_KEEP_HOURS * 3600
    removed = 0
    for path in root.glob("*.json"):
        try:
            if path.stat().st_mtime < limit:
                path.unlink(missing_ok=True)
                shutil.rmtree(root / path.stem, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def manifest_base(session: ClipSession) -> dict[str, Any]:
    keep_s = get_settings().CLIP_KEEP_HOURS * 3600
    return {
        "clip_id": session.id,
        "polygon_area_m2": round(session.area_m2, 1),
        "cut": session.cut,
        "layers": session.layers,
        "counts": session.counts,
        "expires_after_unused_s": keep_s,
    }
