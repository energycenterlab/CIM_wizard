"""Place a GLB on the globe as a one-tile 3D Tiles 1.1 tileset.

Writes <out_dir>/tileset.json next to a copy of the GLB. The tileset's root
transform puts the model's footprint centre (or its local origin) at the
given lon/lat and its lowest point (or local z = 0) at the given height, turned
by `heading` degrees clockwise seen from above. The GLB itself is not changed,
so placement can be corrected by re-running this script only.

glTF is y-up: CesiumJS maps glTF (x, y, z) to local (east, north, up) as
(x, -z, y), i.e. glTF -z points north before the heading is applied.

`height` is an ellipsoidal height (WGS84), which is what Cesium draws in. On
the default ellipsoid without terrain, 0 is the ground. With a terrain layer
use orthometric height + geoid undulation.

Usage:
  python glb_to_tileset.py model.glb out_dir --lon 7.66 --lat 45.06 --height 0 \
      [--heading 0] [--anchor footprint|origin] [--base lowest|origin]
"""
import argparse
import json
import shutil
import struct
from pathlib import Path

import numpy as np

WGS84_A = 6378137.0
WGS84_E2 = 6.69437999014e-3


def read_glb_json(path):
    with open(path, "rb") as f:
        magic, version, _ = struct.unpack("<4sII", f.read(12))
        if magic != b"glTF" or version != 2:
            raise ValueError(f"{path} is not a glTF 2.0 binary (.glb)")
        length, kind = struct.unpack("<I4s", f.read(8))
        return json.loads(f.read(length))


def node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T  # glTF is column-major
    t = np.array(node.get("translation", [0, 0, 0]), float)
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    r = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    s = np.diag(node.get("scale", [1, 1, 1]))
    m = np.eye(4)
    m[:3, :3] = r @ s
    m[:3, 3] = t
    return m


def model_corners(gltf):
    """Corners of every mesh primitive's POSITION box, in glTF scene coordinates."""
    corners = []
    nodes = gltf.get("nodes", [])
    scene = gltf.get("scenes", [{}])[gltf.get("scene", 0)] if gltf.get("scenes") else {"nodes": range(len(nodes))}

    def walk(index, parent):
        node = nodes[index]
        m = parent @ node_matrix(node)
        if "mesh" in node:
            for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
                accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
                lo, hi = np.array(accessor["min"]), np.array(accessor["max"])
                box = np.array([[x, y, z, 1] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                corners.append((m @ box.T).T[:, :3])
        for child in node.get("children", []):
            walk(child, m)

    for index in scene["nodes"]:
        walk(index, np.eye(4))
    return np.vstack(corners)


def enu_to_ecef(lon, lat, height):
    lon, lat = np.radians(lon), np.radians(lat)
    n = WGS84_A / np.sqrt(1 - WGS84_E2 * np.sin(lat) ** 2)
    origin = np.array([
        (n + height) * np.cos(lat) * np.cos(lon),
        (n + height) * np.cos(lat) * np.sin(lon),
        (n * (1 - WGS84_E2) + height) * np.sin(lat),
    ])
    east = np.array([-np.sin(lon), np.cos(lon), 0])
    north = np.array([-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)])
    up = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = east, north, up, origin
    return m


def placement(corners_gltf, lon, lat, height, heading, anchor, base):
    """4x4 transform from Cesium's z-up model frame to ECEF, and the model box in that frame."""
    # glTF y-up -> local z-up, as CesiumJS does for tile content.
    local = np.column_stack([corners_gltf[:, 0], -corners_gltf[:, 2], corners_gltf[:, 1]])
    shift = np.zeros(3)
    if anchor == "footprint":
        shift[:2] = -(local[:, :2].min(0) + local[:, :2].max(0)) / 2
    if base == "lowest":
        shift[2] = -local[:, 2].min()
    h = np.radians(heading)  # clockwise from north = negative rotation about up
    rotate = np.array([[np.cos(h), np.sin(h), 0], [-np.sin(h), np.cos(h), 0], [0, 0, 1]])
    model = np.eye(4)
    model[:3, :3] = rotate
    model[:3, 3] = rotate @ shift
    transform = enu_to_ecef(lon, lat, height) @ model
    placed = (local + shift) @ rotate.T
    return transform, placed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("glb")
    parser.add_argument("out_dir")
    parser.add_argument("--lon", type=float, required=True)
    parser.add_argument("--lat", type=float, required=True)
    parser.add_argument("--height", type=float, required=True, help="ellipsoidal height of the base [m]")
    parser.add_argument("--heading", type=float, default=0.0, help="degrees clockwise from north")
    parser.add_argument("--anchor", choices=["footprint", "origin"], default="footprint")
    parser.add_argument("--base", choices=["lowest", "origin"], default="lowest")
    args = parser.parse_args()

    glb = Path(args.glb)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    corners = model_corners(read_glb_json(glb))
    transform, placed = placement(corners, args.lon, args.lat, args.height, args.heading, args.anchor, args.base)

    lo, hi = placed.min(0), placed.max(0)
    centre, half = (lo + hi) / 2, (hi - lo) / 2
    tileset = {
        "asset": {"version": "1.1"},
        "geometricError": float(2 * np.linalg.norm(half)),
        "root": {
            "transform": transform.T.ravel().tolist(),  # column-major
            "boundingVolume": {"box": [*centre, half[0], 0, 0, 0, half[1], 0, 0, 0, half[2]]},
            "geometricError": 0,
            "refine": "ADD",
            "content": {"uri": glb.name},
        },
    }
    if glb.resolve() != (out / glb.name).resolve():
        shutil.copy2(glb, out / glb.name)
    (out / "tileset.json").write_text(json.dumps(tileset, indent=2))
    size = hi - lo
    print(f"{out / 'tileset.json'}: model {size[0]:.1f} x {size[1]:.1f} x {size[2]:.1f} m (E x N x up after heading), "
          f"placed at lon {args.lon}, lat {args.lat}, height {args.height}, heading {args.heading} deg")


if __name__ == "__main__":
    main()
