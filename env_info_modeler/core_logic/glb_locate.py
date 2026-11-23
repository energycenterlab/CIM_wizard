"""Find where a GLB landmark belongs when its lon/lat was lost.

The landmark meshes are captured around a centre point and are written in a
local frame (metres, x east, y up, z south, origin at that centre). When the
centre is not known any more, this script finds it by matching the model's
top surface against the 0.5 m DSM (cim_raster.dsm) near a rough guess: at the
right place, DSM - model top is the same constant almost everywhere (roofs,
trees and ground alike). It searches east/north shifts around the guess,
coarse then fine, and prints the best lon/lat. The height for
glb_to_tileset.py is then taken from the DTM (glb_ground_height.py), as for
the other landmarks. Heading is assumed 0 (true for these captures).

Run (webgis env):
    python glb_locate.py landmarks/model.glb --lon 7.6858 --lat 45.0547 [--radius 150]
"""
from __future__ import annotations

import argparse

import numpy as np
import shapely
from pyproj import Transformer

from glb_ground_height import EARTH_R, glb_positions

CELL = 2.0        # m, model raster


def model_raster(path: str):
    p = glb_positions(path)
    east, north, up = p[:, 0], -p[:, 2], p[:, 1]
    i = np.floor((east - east.min()) / CELL).astype(int)
    j = np.floor((north - north.min()) / CELL).astype(int)
    top = np.full((j.max() + 1, i.max() + 1), np.nan)
    low = np.full_like(top, np.nan)
    np.fmax.at(top, (j, i), up)
    np.fmin.at(low, (j, i), up)
    ce = east.min() + (np.arange(i.max() + 1) + 0.5) * CELL
    cn = north.min() + (np.arange(j.max() + 1) + 0.5) * CELL
    return top, low, ce, cn


def site_rasters(lon, lat, half):
    """DSM on a 1 m UTM grid around the guess (bilinear from the 0.5 m DSM)."""
    import struct
    import psycopg2
    from scipy import ndimage
    from ground_to_citygml import DB_URL
    cx, cy = Transformer.from_crs(4326, 32632, always_xy=True).transform(lon, lat)
    xs = cx + np.arange(-half, half + 1.0)
    ys = cy + np.arange(-half, half + 1.0)
    X, Y = np.meshgrid(xs, ys)
    to_ll = Transformer.from_crs(32632, 4326, always_xy=True)
    lo0, la0 = to_ll.transform(xs[0] - 5, ys[0] - 5)
    lo1, la1 = to_ll.transform(xs[-1] + 5, ys[-1] + 5)
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT ST_AsBinary(ST_Union(ST_Clip(rast, e))) FROM cim_raster.dsm, "
                    "ST_MakeEnvelope(%s,%s,%s,%s,4326) e WHERE ST_Intersects(rast, e)", (lo0, la0, lo1, la1))
        w = bytes(cur.fetchone()[0])
    sx, sy, x0, y0 = struct.unpack("<4d", w[5:37])
    width, height = struct.unpack("<HH", w[57:61])
    pixtype = w[61] & 0x0F
    dt, fmt, size = {10: ("<f4", "<f", 4), 11: ("<f8", "<d", 8)}[pixtype]
    nodata = struct.unpack(fmt, w[62:62 + size])[0]
    a = np.frombuffer(w, dtype=dt, count=width * height, offset=62 + size).reshape(height, width).astype(float)
    a[(a == nodata) | (a < -1000)] = np.nan
    lon_, lat_ = to_ll.transform(X, Y)
    col = (lon_ - x0) / sx - 0.5
    row = (lat_ - y0) / sy - 0.5
    dsm = ndimage.map_coordinates(a, [row, col], order=1, mode="constant", cval=np.nan)
    return cx, cy, dsm


def score(model, site, dx, dy, half):
    """Share of model cells whose top is within 1.5 m of DSM - offset."""
    top, low, ce, cn = model
    cx, cy, dsm = site
    E, N = np.meshgrid(ce + dx, cn + dy)
    col = np.rint(E + half).astype(int)
    row = np.rint(N + half).astype(int)
    ok = ~np.isnan(top) & (col >= 0) & (row >= 0) & (col < dsm.shape[1]) & (row < dsm.shape[0])
    d = dsm[row[ok], col[ok]] - top[ok]
    d = d[~np.isnan(d)]
    if len(d) < 0.5 * ok.sum() or len(d) < 50:
        return -1.0, np.nan, np.nan, 0.0
    hist, edges = np.histogram(d, bins=np.arange(np.floor(d.min()), np.ceil(d.max()) + 0.5, 0.5))
    mode = edges[hist.argmax()] + 0.25
    near = d[np.abs(d - mode) <= 1.5]
    return len(near) / len(d), float(np.median(near)), float(near.std()), len(near) / len(d)


def search(model, site, half, centre, radius, step):
    best = None
    for dx in np.arange(centre[0] - radius, centre[0] + radius + 1e-9, step):
        for dy in np.arange(centre[1] - radius, centre[1] + radius + 1e-9, step):
            s = score(model, site, dx, dy, half)
            if best is None or s[0] > best[0][0]:
                best = (s, dx, dy)
    return best


def locate(path, lon, lat, radius=150.0):
    model = model_raster(path)
    ext = max(abs(model[2]).max(), abs(model[3]).max())
    half = float(np.ceil(radius + ext + 10))
    site = site_rasters(lon, lat, half)
    (s, dx, dy) = search(model, site, half, (0.0, 0.0), radius, 6.0)
    (s, dx, dy) = search(model, site, half, (dx, dy), 8.0, 1.0)
    (s, dx, dy) = search(model, site, half, (dx, dy), 1.0, 0.25)
    nlat = lat + np.degrees(dy / EARTH_R)
    nlon = lon + np.degrees(dx / (EARTH_R * np.cos(np.radians(lat))))
    return dict(lon=float(nlon), lat=float(nlat), dx=float(dx), dy=float(dy), match=float(s[0]),
                dsm_offset=float(s[1]), spread=float(s[2]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("glb")
    ap.add_argument("--lon", type=float, required=True, help="rough guess")
    ap.add_argument("--lat", type=float, required=True, help="rough guess")
    ap.add_argument("--radius", type=float, default=150.0, help="search radius around the guess [m]")
    a = ap.parse_args()
    r = locate(a.glb, a.lon, a.lat, a.radius)
    print(f"--lon {r['lon']:.9f} --lat {r['lat']:.9f}   (shift E {r['dx']:+.2f} m N {r['dy']:+.2f} m, "
          f"{r['match']:.0%} of the model within 1.5 m of the DSM, spread {r['spread']:.2f} m)")
    print("then: python glb_ground_height.py", a.glb, f"--lon {r['lon']:.9f} --lat {r['lat']:.9f}")


if __name__ == "__main__":
    main()
