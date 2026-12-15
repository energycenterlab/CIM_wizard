"""Generic low-poly 3D vehicles for the live GTT layer: buses of 8, 12 and 18 m, trams of 22, 28 and
34 m, and a 2-car metro train, as binary glTF (GLB) for the 3DCityDB web client (Cesium).

    python cim-database/transit/transit_vehicle_models.py <out_dir>     # -> <out_dir>/vehicles/*.glb
    then cim-database/transit/viewer/publish.sh <out_dir>

The models are deliberately generic: boxes, prisms and cylinders in neutral greys. They do not copy a
manufacturer's design or GTT's livery. Their only job is to show size and direction:
- buses: off-white body, dark glazing, doors on the right side, an amber destination sign at the
  front, black wheels; the 18 m bus is articulated (a dark bellows between two sections);
- trams: pale grey, 3, 5 or 7 sections with dark joints, a pantograph on the roof, signs at both ends;
- metro: two silver cars with panoramic ends (a driverless train), for phase 3.

The gateway (citydb_gateway app/transit/live.py, `vehicle_model`) picks the model from the fleet
category's length in GTFS `vehicle_categories.txt`.

Axes: the vehicle is built with x forward, y left, z up, origin at the centre of its footprint on the
ground, then written in glTF axes (+Z forward, +Y up, +X left). Cesium turns glTF +Z into the model's
forward axis, so `heading` = compass bearing - 90 degrees in `Transforms.headingPitchRollQuaternion`.
Faces are flat-shaded (each face has its own vertices and normal). Colours are sRGB in this file,
linear in the GLB.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "dynamizer/trees"))
import trees_to_3dtiles as T  # noqa: E402  (Glb)

COLOURS = {   # sRGB, metallic, roughness, emissive
    "body_bus": ((0.93, 0.93, 0.91), 0.0, 0.55, 0.0),
    "body_tram": ((0.86, 0.87, 0.88), 0.0, 0.5, 0.0),
    "body_metro": ((0.78, 0.80, 0.82), 0.4, 0.35, 0.0),
    "skirt": ((0.33, 0.35, 0.37), 0.0, 0.8, 0.0),
    "roof": ((0.62, 0.63, 0.64), 0.0, 0.7, 0.0),
    "glass": ((0.10, 0.14, 0.18), 0.1, 0.15, 0.0),
    "rubber": ((0.09, 0.09, 0.09), 0.0, 0.9, 0.0),
    "hub": ((0.55, 0.56, 0.58), 0.5, 0.4, 0.0),
    "sign": ((0.98, 0.66, 0.0), 0.0, 0.5, 0.6),
    "light": ((1.0, 0.97, 0.85), 0.0, 0.3, 0.8),
    "pantograph": ((0.25, 0.25, 0.27), 0.6, 0.4, 0.0),
}


class Mesh:
    """Flat-shaded triangles grouped by material, in vehicle axes (x forward, y left, z up)."""

    def __init__(self):
        self.parts = defaultdict(lambda: {"P": [], "N": [], "I": []})

    def poly(self, mat: str, pts) -> None:
        """A planar convex polygon, vertices counter-clockwise seen from outside."""
        P = np.asarray(pts, float)
        n = np.cross(P[1] - P[0], P[2] - P[0])
        n /= np.linalg.norm(n) or 1.0
        part = self.parts[mat]
        base = sum(len(p) for p in part["P"])
        part["P"].append(P)
        part["N"].append(np.repeat(n[None], len(P), axis=0))
        part["I"].extend(base + np.array([[0, k, k + 1] for k in range(1, len(P) - 1)]).ravel())

    def box(self, mat, x0, x1, y0, y1, z0, z1, faces="fbrlud") -> None:
        """Axis-aligned box; faces: f(ront +x) b(ack) r(ight -y) l(eft +y) u(p) d(own)."""
        c = {"f": [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)],
             "b": [(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)],
             "r": [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)],
             "l": [(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)],
             "u": [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)],
             "d": [(x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)]}
        for f in faces:
            self.poly(mat, c[f])

    def side_rect(self, mat, x0, x1, z0, z1, y) -> None:
        """A rectangle on a side wall at y (> 0: left side, facing +y; < 0: right side, facing -y)."""
        if y > 0:
            self.poly(mat, [(x1, y, z0), (x0, y, z0), (x0, y, z1), (x1, y, z1)])
        else:
            self.poly(mat, [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)])

    def end_rect(self, mat, y0, y1, z0, z1, x) -> None:
        """A rectangle on an end wall at x (> 0: front, facing +x; < 0: back, facing -x)."""
        if x > 0:
            self.poly(mat, [(x, y0, z0), (x, y1, z0), (x, y1, z1), (x, y0, z1)])
        else:
            self.poly(mat, [(x, y1, z0), (x, y0, z0), (x, y0, z1), (x, y1, z1)])

    def wheel(self, x, y_out, r, width, n=12) -> None:
        """A wheel on the side at y_out (its outer face), axle along y, with a hub cap."""
        s = 1.0 if y_out > 0 else -1.0
        yi = y_out - s * width
        a = np.linspace(0, 2 * math.pi, n, endpoint=False)
        ring = [(x + r * math.cos(t), r * math.sin(t) + r) for t in a]          # (x, z), wheel on the ground
        outer = [(px, y_out, pz) for px, pz in ring]
        inner = [(px, yi, pz) for px, pz in ring]
        self.poly("rubber", outer if s > 0 else outer[::-1])
        self.poly("rubber", inner[::-1] if s > 0 else inner)
        for k in range(n):
            j = (k + 1) % n
            q = [inner[k], inner[j], outer[j], outer[k]]
            self.poly("rubber", q if s > 0 else q[::-1])
        hub = [(x + 0.45 * r * math.cos(t), y_out + s * 0.01, 0.45 * r * math.sin(t) + r) for t in a[::2]]
        self.poly("hub", hub if s > 0 else hub[::-1])

    def triangles(self) -> int:
        return sum(len(p["I"]) // 3 for p in self.parts.values())


def _glazed_body(m: Mesh, x0, x1, W, body, z_floor, z_sill, z_head, z_roof, pillar_step, ends=(True, True)) -> None:
    """One car body or section from x0 to x1: lower body, glazing band with pillars, roof band."""
    h = W / 2
    end_faces = ("f" if ends[0] else "") + ("b" if ends[1] else "")
    m.box(body, x0, x1, -h, h, z_floor, z_sill, "rlud" + end_faces)
    m.box("glass", x0, x1, -h + 0.03, h - 0.03, z_sill, z_head, "rl" + end_faces)
    m.box(body, x0, x1, -h, h, z_head, z_roof, "rlu" + end_faces)
    n = max(1, int(round((x1 - x0) / pillar_step)))
    for k in range(n + 1):
        xc = x0 + (x1 - x0) * k / n
        a, b = max(x0, xc - 0.07), min(x1, xc + 0.07)
        for y in (h, -h):
            m.side_rect(body, a, b, z_sill, z_head, y)


def bus(L: float) -> Mesh:
    m = Mesh()
    W = 2.3 if L < 10 else 2.55
    h = W / 2
    z_floor, z_sill, z_head, z_roof = 0.32, 1.05, 2.55, 2.95
    articulated = L > 15
    joint = (L / 2 - 10.9) if articulated else None
    pieces = [(joint + 0.3, L / 2, (True, False)), (-L / 2, joint - 0.3, (False, True))] if articulated else [(-L / 2, L / 2, (True, True))]
    for x0, x1, ends in pieces:
        _glazed_body(m, x0, x1, W, "body_bus", z_floor, z_sill, z_head, z_roof, 1.6, ends=(ends[0], ends[1]))
        if not ends[0]:
            m.box("body_bus", x0, x1, -h, h, z_floor, z_roof, "f")
        if not ends[1]:
            m.box("body_bus", x0, x1, -h, h, z_floor, z_roof, "b")
    if articulated:
        m.box("rubber", joint - 0.3, joint + 0.3, -h + 0.12, h - 0.12, z_floor + 0.1, z_roof - 0.05, "rlu")
        m.box("hub", joint - 0.35, joint + 0.35, -0.6, 0.6, 0.25, 0.35, "rlu")       # turntable
    # front: large windscreen, sign above it, lights; back: small rear window
    xf, xb = L / 2 + 0.005, -L / 2 - 0.005
    m.end_rect("glass", -h + 0.12, h - 0.12, 0.9, 2.5, xf)
    m.end_rect("sign", -h + 0.35, h - 0.35, 2.58, 2.86, xf)
    for y in (-h + 0.3, h - 0.55):
        m.end_rect("light", y, y + 0.25, 0.5, 0.68, xf)
    m.end_rect("sign", -0.5, 0.5, 2.6, 2.84, xb)
    m.box("skirt", -L / 2, L / 2, -h - 0.005, h + 0.005, z_floor, z_floor + 0.18, "rlfb")
    # doors on the right side (-y): front door ahead of the front axle, then one per ~5 m
    doors = [L / 2 - 0.9] + [x for x in np.arange(L / 2 - 6.0, -L / 2 + 1.5, -5.2)]
    for xd in doors[: 2 if L < 10 else (3 if L < 15 else 4)]:
        m.side_rect("glass", xd - 0.6, xd + 0.6, z_floor + 0.05, z_head - 0.05, -h - 0.006)
    # roof equipment and wheels
    m.box("roof", L / 2 - 5.5, L / 2 - 2.0, -0.95, 0.95, z_roof, z_roof + 0.32)
    if articulated:
        axles = [L / 2 - 2.6, L / 2 - 8.3, -L / 2 + 3.1]
    elif L < 10:
        axles = [L / 2 - 1.9, -L / 2 + 2.1]
    else:
        axles = [L / 2 - 2.7, -L / 2 + 3.4]
    for x in axles:
        for y in (h + 0.012, -h - 0.012):
            m.wheel(x, y, 0.5, 0.32)
    return m


def tram(L: float, sections: int) -> Mesh:
    m = Mesh()
    W, gap = 2.4, 0.4
    h = W / 2
    z_floor, z_sill, z_head, z_roof = 0.35, 1.0, 2.6, 3.3
    s = (L - gap * (sections - 1)) / sections
    xs = [L / 2 - k * (s + gap) for k in range(sections)]           # front of each section
    for k, x1 in enumerate(xs):
        x0 = x1 - s
        _glazed_body(m, x0, x1, W, "body_tram", z_floor, z_sill, z_head, z_roof, 1.4)
        m.box("roof", x0 + 0.4, x1 - 0.4, -0.9, 0.9, z_roof, z_roof + 0.3)
        m.box("skirt", x0, x1, -h - 0.005, h + 0.005, 0.12, z_floor, "rlfbd")
        m.side_rect("glass", x0 + s / 2 - 0.65, x0 + s / 2 + 0.65, z_floor + 0.05, z_head - 0.05, -h - 0.006)
        m.side_rect("glass", x0 + s / 2 - 0.65, x0 + s / 2 + 0.65, z_floor + 0.05, z_head - 0.05, h + 0.006)
        if k < sections - 1:
            m.box("rubber", x0 - gap, x0, -h + 0.1, h - 0.1, z_floor, z_roof - 0.05, "rlu")
    # both ends: windscreen, sign, lights (trams in Torino run both ways on the 34 m bidirectional ones)
    for x in (L / 2 + 0.005, -L / 2 - 0.005):
        m.end_rect("glass", -h + 0.15, h - 0.15, 1.0, 2.85, x)
        m.end_rect("sign", -h + 0.4, h - 0.4, 2.92, 3.2, x)
        for y in (-h + 0.3, h - 0.55):
            m.end_rect("light", y, y + 0.25, 0.55, 0.72, x)
    # pantograph on the middle section: base, two arms, contact bar
    xm = xs[sections // 2] - s / 2
    zt = z_roof + 0.3
    m.box("pantograph", xm - 0.7, xm + 0.7, -0.6, 0.6, zt, zt + 0.15)
    for sgn in (-1, 1):
        a = (xm + sgn * 0.6, zt + 0.15)
        b = (xm + sgn * 0.05, zt + 1.05)
        d = np.array([b[0] - a[0], b[1] - a[1]])
        nrm = np.array([-d[1], d[0]]) / np.linalg.norm(d) * 0.04
        quad = [(a[0] - nrm[0], a[1] - nrm[1]), (a[0] + nrm[0], a[1] + nrm[1]),
                (b[0] + nrm[0], b[1] + nrm[1]), (b[0] - nrm[0], b[1] - nrm[1])]
        for y in (0.45, -0.45):
            pts = [(px, y, pz) for px, pz in quad]
            m.poly("pantograph", pts if (sgn > 0) == (y > 0) else pts[::-1])
            m.poly("pantograph", pts[::-1] if (sgn > 0) == (y > 0) else pts)
    m.box("pantograph", xm - 0.12, xm + 0.12, -0.85, 0.85, zt + 1.05, zt + 1.12)
    return m


def metro(cars: int = 2, car_len: float = 13.0) -> Mesh:
    m = Mesh()
    W, gap = 2.08, 0.25
    h = W / 2
    L = cars * car_len + (cars - 1) * gap
    z_floor, z_sill, z_head, z_roof = 0.3, 1.05, 2.55, 3.2
    for k in range(cars):
        x1 = L / 2 - k * (car_len + gap)
        x0 = x1 - car_len
        _glazed_body(m, x0, x1, W, "body_metro", z_floor, z_sill, z_head, z_roof, 1.3)
        m.box("skirt", x0, x1, -h - 0.005, h + 0.005, 0.1, z_floor, "rlfbd")
        for xd in (x0 + car_len * 0.3, x0 + car_len * 0.7):
            for y in (h + 0.006, -h - 0.006):
                m.side_rect("glass", xd - 0.65, xd + 0.65, z_floor + 0.05, z_head - 0.05, y)
        if k < cars - 1:
            m.box("rubber", x0 - gap, x0, -h + 0.1, h - 0.1, z_floor, z_roof - 0.05, "rlu")
    for x in (L / 2 + 0.005, -L / 2 - 0.005):            # panoramic ends, no driver's cab
        m.end_rect("glass", -h + 0.1, h - 0.1, 0.8, 2.95, x)
        for y in (-h + 0.2, h - 0.45):
            m.end_rect("light", y, y + 0.25, 0.45, 0.62, x)
    return m


MODELS = {   # name -> (builder, nominal length, what it stands for)
    "bus_8m": (lambda: bus(8.0), 8.0, "minibus / short bus (fleet categories up to 9.5 m)"),
    "bus_12m": (lambda: bus(12.0), 12.0, "standard bus (9.5-14.5 m, and categories without a length)"),
    "bus_18m": (lambda: bus(18.0), 18.0, "articulated bus (over 14.5 m)"),
    "tram_22m": (lambda: tram(22.0, 3), 22.0, "tram up to 24 m, 3 sections (20-22 m low-floor and historic cars)"),
    "tram_28m": (lambda: tram(28.0, 5), 28.0, "tram 24-31 m, 5 sections"),
    "tram_34m": (lambda: tram(34.0, 7), 34.0, "tram over 31 m, 7 sections"),
    "metro_2car": (lambda: metro(2, 13.0), 26.25, "driverless metro train, 2 cars (timetable, phase 3)"),
}


def to_gltf(P: np.ndarray) -> np.ndarray:
    """vehicle (x forward, y left, z up) -> glTF (+X left, +Y up, +Z forward)."""
    return np.column_stack([P[:, 1], P[:, 2], P[:, 0]])


def write_glb(mesh: Mesh, path: Path, name: str, extras: dict) -> int:
    g = T.Glb()
    materials, prims = [], []
    for mat, part in sorted(mesh.parts.items()):
        rgb, metal, rough, emis = COLOURS[mat]
        lin = [c ** 2.2 for c in rgb]
        mdef = {"name": mat, "pbrMetallicRoughness": {"baseColorFactor": [*lin, 1.0], "metallicFactor": metal,
                                                      "roughnessFactor": rough}}
        if emis:
            mdef["emissiveFactor"] = [c * emis for c in lin]
        materials.append(mdef)
        P = to_gltf(np.vstack(part["P"]))
        N = to_gltf(np.vstack(part["N"]))
        idx = np.asarray(part["I"], np.uint32)
        prims.append({"attributes": {"POSITION": g.accessor(P, "VEC3", minmax=True), "NORMAL": g.accessor(N, "VEC3")},
                      "indices": g.accessor(idx, "SCALAR", target=34963, ctype=5123 if idx.max() < 65535 else 5125),
                      "material": len(materials) - 1})
    gltf = {"asset": {"version": "2.0", "generator": "cim-database/transit/transit_vehicle_models.py",
                      "extras": extras},
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": name, "mesh": 0}],
            "meshes": [{"name": name, "primitives": prims}], "materials": materials}
    return g.write(path, gltf)


def preview(meshes: dict[str, Mesh], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    fig = plt.figure(figsize=(14, 9))
    for k, (name, mesh) in enumerate(meshes.items()):
        ax = fig.add_subplot(3, 3, k + 1, projection="3d")
        polys, cols = [], []
        for mat, part in mesh.parts.items():
            for P in part["P"]:
                polys.append(P)
                cols.append(COLOURS[mat][0])
        ax.add_collection3d(Poly3DCollection(polys, facecolors=cols, edgecolors=(0, 0, 0, 0.15), linewidths=0.2))
        L = MODELS[name][1]
        ax.set_xlim(-L / 2, L / 2)
        ax.set_ylim(-L / 2, L / 2)
        ax.set_zlim(0, L)
        ax.view_init(elev=18, azim=-60)       # from the front right
        ax.set_axis_off()
        ax.set_title(f"{name}  ({mesh.triangles()} triangles)", fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--preview", action="store_true", help="also draw vehicles_preview.png")
    a = ap.parse_args()
    out = a.out / "vehicles"
    out.mkdir(parents=True, exist_ok=True)
    meshes, index = {}, {}
    for name, (build, length, what) in MODELS.items():
        mesh = build()
        meshes[name] = mesh
        P = np.vstack([np.vstack(p["P"]) for p in mesh.parts.values()])
        size = (P.max(axis=0) - P.min(axis=0)).round(2).tolist()
        extras = {"model": name, "stands_for": what, "length_m": length, "size_m_lwh": size,
                  "note": "generic low-poly prototype, not a real vehicle design or livery"}
        n = write_glb(mesh, out / f"{name}.glb", name, extras)
        index[name] = {"file": f"{name}.glb", "length_m": length, "size_m_lwh": size, "triangles": mesh.triangles(),
                       "bytes": n, "stands_for": what}
        print(f"{name:11s} {size} m, {mesh.triangles():5d} triangles, {n / 1024:5.1f} KB")
    (out / "models.json").write_text(json.dumps({"axes": "glTF +Z forward, +Y up, +X left; origin = footprint centre on the ground",
                                                 "models": index}, indent=1))
    if a.preview:
        preview(meshes, out / "vehicles_preview.png")
        print(f"preview: {out / 'vehicles_preview.png'}")


if __name__ == "__main__":
    main()
