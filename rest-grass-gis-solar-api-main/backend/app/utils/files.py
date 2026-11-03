from __future__ import annotations

from pathlib import Path
import shutil
import zipfile


def unique_dest_path(path: Path) -> Path:
    """Return a non-existing destination path by appending an incrementing suffix."""
    if not path.exists():
        return path

    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    i = 1
    while True:
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def unzip_shapefile_zip_to_dir(zip_path: str | Path, out_dir: str | Path) -> str:
    """Extract a zipped shapefile archive and return the first discovered `.shp` path."""
    zip_p = Path(zip_path)
    out_p = Path(out_dir)

    if not zip_p.exists():
        raise FileNotFoundError(f"Zip not found: {zip_p}")

    if out_p.exists():
        shutil.rmtree(out_p, ignore_errors=True)
    out_p.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_p, "r") as zf:
            zf.extractall(out_p)
    except Exception as ex:  # pragma: no cover - defensive passthrough
        raise ValueError(f"Cannot unzip shapefile zip: {ex}") from ex

    shp_files = sorted(str(p) for p in out_p.rglob("*.shp"))
    if not shp_files:
        raise ValueError("No .shp found in zip archive")

    return shp_files[0]
