import os
import struct
from pathlib import Path

import numpy as np
from pyproj import Transformer
from scipy import ndimage

DEFAULT_DTM_CACHE = (
    Path(__file__).resolve().parents[3] / "env_info_modeler" / "core_logic" / "bdtre" / "dtm_mosaic.npz"
)
_TO_WGS84 = Transformer.from_crs(32632, 4326, always_xy=True)


def load_dtm(
    dtm_cache: str | Path = DEFAULT_DTM_CACHE,
    db_url: str | None = None,
    dtm_table: str = "cim_raster.dtm",
    refresh: bool = False,
) -> tuple[np.ndarray, float, float, float, float]:
    """Load DTM mosaic as (array[row, col], x0, y0, sx, sy) in EPSG:4326 from cache or PostGIS."""
    cache_path = Path(dtm_cache)
    if cache_path.exists() and not refresh:
        data = np.load(cache_path)
        return data["z"], float(data["x0"]), float(data["y0"]), float(data["sx"]), float(data["sy"])

    import psycopg2

    with psycopg2.connect(db_url) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT ST_AsBinary(rast) FROM {dtm_table}")
        tiles = [bytes(r[0]) for r in cur.fetchall()]

    heads = [struct.unpack("<6d", t[5:53]) + struct.unpack("<HH", t[57:61]) for t in tiles]
    sx, sy = heads[0][0], heads[0][1]
    x0 = min(h[2] for h in heads)
    y0 = max(h[3] for h in heads)
    ncol = int(round((max(h[2] + h[6] * sx for h in heads) - x0) / sx))
    nrow = int(round((min(h[3] + h[7] * sy for h in heads) - y0) / sy))

    z = np.full((nrow, ncol), np.nan, dtype=np.float32)
    for t, h in zip(tiles, heads):
        w, hgt = h[6], h[7]
        nodata = struct.unpack("<f", t[62:66])[0]
        arr = np.frombuffer(t, dtype="<f4", count=w * hgt, offset=66).reshape(hgt, w).copy()
        arr[arr == nodata] = np.nan
        c = int(round((h[2] - x0) / sx))
        r = int(round((h[3] - y0) / sy))
        z[r : r + hgt, c : c + w] = arr

    os.makedirs(cache_path.parent, exist_ok=True)
    np.savez_compressed(cache_path, z=z, x0=x0, y0=y0, sx=sx, sy=sy)
    return z, x0, y0, sx, sy


def sample_dtm(dtm: tuple[np.ndarray, float, float, float, float], x, y) -> np.ndarray:
    """Bilinear DTM height at EPSG:32632 points; NaN where there is no data."""
    z, x0, y0, sx, sy = dtm
    lon, lat = _TO_WGS84.transform(x, y)
    col = (np.asarray(lon) - x0) / sx - 0.5
    row = (np.asarray(lat) - y0) / sy - 0.5
    return ndimage.map_coordinates(z, [row, col], order=1, mode="constant", cval=np.nan)
