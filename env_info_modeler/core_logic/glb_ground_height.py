"""Height to give a GLB model so that its ground sits on the Torino DTM.

The city layers (buildings, trees, relief, roads, water) are exported with
absolute heights taken from cim_raster.dtm, so a GLB placed with
glb_to_tileset.py needs `--height` = the DTM height of the model's own zero.

A model's lowest point is often not its ground (meshes continue below ground
under buildings, tiles have skirts), so the height is found by matching: for
every CELL m cell of the model take its lowest vertex, subtract it from the
DTM height at that spot, and take the most common value. Ground cells agree
with each other; roofs and below-ground parts do not.

Not reliable on tight crops around a single building: the matcher can lock
onto the mesh's skirts (tens of metres below the ground) and return a height
that is far too high. Check the result against the original capture's `base`
(they should agree within about 1 m); if they do not, use the `base` minus
about 0.2 m. Pass `--base` to have the script do that check.

Assumes the model frame used by glb_to_tileset.py with `--anchor origin`:
metres, x east, y up, z south, origin at lon/lat.

Run (webgis env):
    python glb_ground_height.py model.glb --lon 7.6992 --lat 45.0623
"""
from __future__ import annotations

import argparse
import json
import struct

import numpy as np
from pyproj import Transformer

from ground_to_citygml import load_dtm, sample_dtm

CELL = 8.0      # m
EARTH_R = 6371010.0


def glb_positions(path: str) -> np.ndarray:
    """All vertex positions of a GLB as (n, 3), node transforms applied."""
    b = open(path, "rb").read()
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    bin0 = 20 + n + 8

    def mesh_points(mi: int) -> np.ndarray:
        out = []
        for p in j["meshes"][mi]["primitives"]:
            a = j["accessors"][p["attributes"]["POSITION"]]
            bv = j["bufferViews"][a["bufferView"]]
            off = bin0 + bv.get("byteOffset", 0) + a.get("byteOffset", 0)
            stride = bv.get("byteStride", 12)
            raw = np.frombuffer(b, dtype=np.uint8, count=(a["count"] - 1) * stride + 12, offset=off)
            idx = np.arange(a["count"])[:, None] * stride + np.arange(12)[None, :]
            out.append(raw[idx].copy().view("<f4").reshape(-1, 3).astype(float))
        return np.vstack(out)

    def node_matrix(nd: dict) -> np.ndarray:
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        m = np.eye(4)
        if "scale" in nd:
            m = np.diag([*nd["scale"], 1.0]) @ m
        if "rotation" in nd:
            x, y, z, w = nd["rotation"]
            r = np.eye(4)
            r[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                         [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                         [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
            m = r @ m
        if "translation" in nd:
            t = np.eye(4)
            t[:3, 3] = nd["translation"]
            m = t @ m
        return m

    pts = []

    def walk(ni: int, parent: np.ndarray):
        nd = j["nodes"][ni]
        m = parent @ node_matrix(nd)
        if "mesh" in nd:
            p = mesh_points(nd["mesh"])
            pts.append(p @ m[:3, :3].T + m[:3, 3])
        for c in nd.get("children", []):
            walk(c, m)

    for root in j["scenes"][j.get("scene", 0)]["nodes"]:
        walk(root, np.eye(4))
    return np.vstack(pts)


def ground_height(path: str, lon: float, lat: float) -> dict:
    p = glb_positions(path)
    east, north, up = p[:, 0], -p[:, 2], p[:, 1]
    vlat = lat + np.degrees(north / EARTH_R)
    vlon = lon + np.degrees(east / (EARTH_R * np.cos(np.radians(lat))))
    x, y = Transformer.from_crs(4326, 32632, always_xy=True).transform(vlon, vlat)

    key = np.floor(east / CELL).astype(np.int64) * 100000 + np.floor(north / CELL).astype(np.int64)
    order = np.lexsort((up, key))
    low = order[np.r_[True, key[order][1:] != key[order][:-1]]]      # lowest vertex of each cell
    d = sample_dtm(load_dtm(), x[low], y[low]) - up[low]
    d = d[~np.isnan(d)]
    hist, edges = np.histogram(d, bins=np.arange(np.floor(d.min()), np.ceil(d.max()) + 1.0, 1.0))
    mode = edges[hist.argmax()] + 0.5
    ground = d[np.abs(d - mode) <= 2.0]
    cx, cy = Transformer.from_crs(4326, 32632, always_xy=True).transform(lon, lat)
    return dict(height=float(np.median(ground)), spread=float(ground.std()), ground_cells=int(len(ground)),
                cells=int(len(d)), dtm_at_anchor=float(sample_dtm(load_dtm(), np.array([cx]), np.array([cy]))[0]),
                model_min=float(up.min()), model_max=float(up.max()))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("glb")
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--base", type=float, help="the original capture's base (asset.extras.base), for a sanity check")
    a = ap.parse_args()
    r = ground_height(a.glb, a.lon, a.lat)
    if a.base is not None and abs(r["height"] - a.base) > 1.0:
        print(f"WARNING: {r['height']:.2f} differs from the capture base {a.base:.2f} by {r['height'] - a.base:+.2f} m; "
              f"probably a tight crop with skirts. Use --height {a.base - 0.2:.2f} instead.")
    print(f"--height {r['height']:.2f}   (ground cells {r['ground_cells']}/{r['cells']}, spread {r['spread']:.2f} m, "
          f"DTM at anchor {r['dtm_at_anchor']:.2f} m, model y {r['model_min']:.1f}..{r['model_max']:.1f})")


if __name__ == "__main__":
    main()
