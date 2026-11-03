from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath
from typing import Optional


def sanitize_grass_name(name: str) -> str:
    """
    Sanitize a name for GRASS GIS by stripping spaces, converting to lowercase,
    and replacing non-alphanumeric characters with underscores.
    """
    s = name.strip().lower()
    s = re.sub(r"[^a-z0-9_]+", "_", s)
    if not s:
        s = "map"
    if not s[0].isalpha():
        s = f"m_{s}"
    return s


def _safe_filename_base(name: str) -> str:
    """
    Sanitize a filename by stripping spaces, replacing invalid characters with underscores,
    and ensuring a valid file name format.
    """
    base = (name or "").strip()
    base = re.sub(r"[^A-Za-z0-9\-_]+", "_", base)
    base = re.sub(r"_+", "_", base).strip("_")
    return base or "file"


def cleanup_empty_dir(path: str, *, stop_at: Optional[str] = None) -> None:
    """
    Remove an empty directory and its empty parents up to (but excluding) stop_at.
    """
    if not path:
        return
    try:
        cur = Path(path).resolve()
    except Exception:
        return

    limit = None
    if stop_at:
        try:
            limit = Path(stop_at).resolve()
        except Exception:
            limit = None

    while True:
        if limit is not None and cur == limit:
            return
        try:
            cur.rmdir()
        except OSError:
            return
        parent = cur.parent
        if parent == cur:
            return
        cur = parent


def rel_path_for_db(
    host_path: str,
    *,
    primary_root: str,
    secondary_root: Optional[str] = None,
    secondary_prefix: str = "_tmp",
) -> str:
    """
    Build a stable DB path relative to known roots.
    """
    host_abs = os.path.abspath(str(host_path or ""))
    primary_abs = os.path.abspath(str(primary_root or ""))

    def _within(path_a: str, root_a: str) -> bool:
        try:
            return os.path.commonpath([path_a, root_a]) == root_a
        except Exception:
            return False

    if primary_abs and _within(host_abs, primary_abs):
        return os.path.relpath(host_abs, primary_abs).replace("\\", "/")

    if secondary_root:
        secondary_abs = os.path.abspath(str(secondary_root))
        if secondary_abs and _within(host_abs, secondary_abs):
            rel = os.path.relpath(host_abs, secondary_abs).replace("\\", "/")
            return f"{secondary_prefix}/{rel}".strip("/")

    return host_abs.replace("\\", "/")


def to_container_path(host_path: str, storage_root: str, container_root: str) -> str:
    """
    Convert a host file path under storage_root into the container-visible path.
    If the path is outside storage_root, return a normalized host path unchanged.
    """
    host_abs = Path(host_path).resolve(strict=False)
    root_abs = Path(storage_root).resolve(strict=False)

    try:
        rel = host_abs.relative_to(root_abs)
    except ValueError:
        return host_abs.as_posix()

    container_base = PurePosixPath(str(container_root).replace("\\", "/"))
    return str(container_base / PurePosixPath(rel.as_posix()))
