"""Rough lon/lat of a GLB landmark capture from its node names, as a start for glb_locate.py.

The captures in landmarks/ keep Google's tile names as glTF node names, e.g.
'306040505051724530361'. These are octant paths: after a 4-digit prefix every
digit halves the cell, (digit & 2) -> north half, (digit & 1) -> east half
(digit & 4 is the height half and does not matter here). Each node is a mesh
made of several tiles but named after one of them, so the decoded centre is
only good to about 10-100 m (tested on the nine landmarks placed before
17 Nov 2026). That is close enough for glb_locate.py --radius 200.

Only the two prefixes seen around Torino are known: 3060 (north of 45N) and
3042 (south of 45N, down to 22.5N).

Run (webgis env):
    python glb_octant_guess.py landmarks/model.glb [more.glb ...]
"""
from __future__ import annotations

import json
import re
import struct
import sys

import numpy as np

# cell (south, north, west, east) after the 4-digit prefix, derived from placed landmarks
PREFIX_CELLS = {"3060": (45.0, 67.5, 0.0, 45.0), "3042": (22.5, 45.0, 0.0, 22.5)}


def octant_box(name: str):
    path = re.match(r"\d+", name).group()
    s, n, w, e = PREFIX_CELLS[path[:4]]
    for digit in path[4:]:
        q = int(digit) & 3
        lat_mid, lon_mid = (s + n) / 2, (w + e) / 2
        s, n = (lat_mid, n) if q & 2 else (s, lat_mid)
        w, e = (lon_mid, e) if q & 1 else (w, lon_mid)
    return s, n, w, e


def guess(path: str):
    with open(path, "rb") as f:
        head = f.read(20)
        gltf = json.loads(f.read(struct.unpack("<I", head[12:16])[0]))
    boxes = np.array([octant_box(nd["name"]) for nd in gltf["nodes"] if re.match(r"\d{8}", nd.get("name", ""))])
    return (boxes[:, 2].min() + boxes[:, 3].max()) / 2, (boxes[:, 0].min() + boxes[:, 1].max()) / 2, len(boxes)


def main() -> None:
    for path in sys.argv[1:]:
        lon, lat, count = guess(path)
        print(f"{path}: --lon {lon:.6f} --lat {lat:.6f}   ({count} named nodes)")
        print(f"  then: python glb_locate.py {path} --lon {lon:.6f} --lat {lat:.6f} --radius 200")


if __name__ == "__main__":
    main()
