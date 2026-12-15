"""Geometry of "Noi" (Luigi Stoisa, 1998), the Luci d'Artista work in Via Garibaldi, Torino.

The work is a row of suspended arches, each a pair of giant human figures (a man and a woman) drawn as an
outline in red fluorescent tube. The figures lean towards each other, feet towards the edges of the street,
and their heads interpenetrate at the top of the arch. MuseoTorino gives the arches as 8 m wide; Guida Torino
counts 15 pairs. The rest (heights, the figure outline, the frame) is read from a photo of the street, so it is
an estimate.

Prototype frame (metres): x across the street (the man's feet at -x, the woman's at +x), y along the street,
z up from the street surface below the centre of the arch. The arch lies in the plane y = 0.

  outline(side)        closed centre line of a figure's tube, (n, 2) in (x, z)
  tube_polygons()      the tubes of both figures, square section TUBE_W, as quads
  frame_polygons()     the steel frame each figure is fixed to (two rails, cross bars, an apex bar)
  wire_polygons(w)     suspension cables from the frame to facades w metres apart (one arch; differs per arch)
  glow_ribbon(side)    a flat ribbon along the outline for the viewer's halo (not part of the CityGML)
"""
from __future__ import annotations

import numpy as np

SPAN = 8.0          # toe tip to toe tip across the street (MuseoTorino: arches 8 m wide)
FOOT_Z = 5.3        # height of the tips of the toes above the street (photo estimate)
APEX_Z = 9.3        # height where the heads meet (photo estimate)
HEAD_OVERLAP = 0.15  # each head reaches this far past the centre line, so the heads interpenetrate
TUBE_W = 0.03       # tube section (square), m
BAR_W = 0.025       # frame bar section, m
WIRE_W = 0.012      # cable section, m
STEP = 0.06         # spacing of the points on the outline, m
BODY_SLIM = 0.85    # the photo shows slimmer bodies than the profiles below (heads unchanged)

# Side profile of a figure of height 1, toes pointed as in the photo: (u, v), u from the tip of the toes (0) to
# the top of the head (1), v towards the front (+, the face) or the back (-). Front contour from the toes up,
# round the head, back contour down to the heel. Stylised, as the work.
MAN = [
    (0.0, 0.012), (0.02, 0.03), (0.05, 0.034), (0.08, 0.028), (0.15, 0.032), (0.24, 0.038), (0.285, 0.043),
    (0.31, 0.037), (0.40, 0.05), (0.47, 0.056), (0.53, 0.05), (0.60, 0.058), (0.66, 0.066), (0.72, 0.072),
    (0.77, 0.062), (0.80, 0.04), (0.825, 0.036), (0.85, 0.055), (0.88, 0.068), (0.91, 0.075), (0.95, 0.068),
    (0.985, 0.04), (1.0, 0.0), (0.99, -0.04), (0.96, -0.07), (0.92, -0.078), (0.87, -0.06), (0.84, -0.04),
    (0.81, -0.05), (0.77, -0.066), (0.72, -0.064), (0.65, -0.046), (0.59, -0.062), (0.545, -0.074), (0.50, -0.066),
    (0.44, -0.05), (0.36, -0.04), (0.30, -0.03), (0.25, -0.046), (0.19, -0.05), (0.13, -0.034), (0.08, -0.022),
    (0.06, -0.03), (0.035, -0.018), (0.012, -0.004),
]
WOMAN = [
    (0.0, 0.012), (0.02, 0.028), (0.05, 0.032), (0.08, 0.026), (0.15, 0.03), (0.24, 0.035), (0.285, 0.04),
    (0.31, 0.034), (0.40, 0.046), (0.47, 0.05), (0.53, 0.046), (0.60, 0.05), (0.64, 0.056), (0.68, 0.082),
    (0.71, 0.094), (0.745, 0.08), (0.775, 0.054), (0.80, 0.038), (0.825, 0.034), (0.85, 0.052), (0.88, 0.064),
    (0.91, 0.072), (0.95, 0.066), (0.985, 0.04), (1.0, 0.0), (0.99, -0.045), (0.96, -0.076), (0.91, -0.088),
    (0.86, -0.082), (0.82, -0.066), (0.78, -0.06), (0.72, -0.054), (0.65, -0.04), (0.60, -0.06), (0.55, -0.084),
    (0.50, -0.076), (0.44, -0.054), (0.36, -0.04), (0.30, -0.03), (0.25, -0.045), (0.19, -0.048), (0.13, -0.032),
    (0.08, -0.02), (0.06, -0.028), (0.035, -0.016), (0.012, -0.004),
]
# frame rails, in the same (u, v) units: back rail above the figure, front rail below it, cross bars between
RAIL_BACK, RAIL_FRONT = -0.105, 0.085
RAIL_BACK_U, RAIL_FRONT_U = (0.02, 0.985), (0.10, 0.90)
CROSS_U = (0.10, 0.50, 0.90)


def chaikin(p: np.ndarray, rounds: int = 3) -> np.ndarray:
    """Corner cutting on a closed polygon: a smooth curve through the profile, as a bent tube."""
    for _ in range(rounds):
        q = np.roll(p, -1, axis=0)
        p = np.column_stack([0.75 * p + 0.25 * q, 0.25 * p + 0.75 * q]).reshape(-1, 2)
    return p


def resample(p: np.ndarray, step: float) -> np.ndarray:
    """Points evenly spaced along a closed polyline."""
    q = np.vstack([p, p[:1]])
    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(q, axis=0).T))]
    n = max(8, int(round(s[-1] / step)))
    t = np.linspace(0.0, s[-1], n, endpoint=False)
    return np.column_stack([np.interp(t, s, q[:, 0]), np.interp(t, s, q[:, 1])])


def figure_frame(side: int):
    """Toe tip, axis (toes -> head) and front normal in (x, z), and the figure height. side -1 man, +1 woman."""
    sole = np.array([side * SPAN / 2, FOOT_Z])
    apex = np.array([0.0, APEX_Z])
    axis = (apex - sole) / np.linalg.norm(apex - sole)
    length = float(np.linalg.norm(apex - sole)) + HEAD_OVERLAP
    front = np.array([axis[1], -axis[0]]) * -side   # perpendicular to the axis, towards the other figure (down, in)
    if front[1] > 0:
        front = -front
    return sole, axis, front, length


def to_arch(side: int, uv) -> np.ndarray:
    sole, axis, front, length = figure_frame(side)
    uv = np.asarray(uv, float)
    return sole + length * (uv[:, :1] * axis + uv[:, 1:] * front)


def slim(profile, factor: float = BODY_SLIM) -> np.ndarray:
    """The profile with the body (not the head) narrowed: v * factor below the neck, blending to 1 at the chin."""
    uv = np.array(profile, float)
    f = factor + (1.0 - factor) * np.clip((uv[:, 0] - 0.76) / 0.08, 0.0, 1.0)
    return np.column_stack([uv[:, 0], uv[:, 1] * f])


def outline(side: int) -> np.ndarray:
    """Closed centre line of the tube, (n, 2) in (x, z), counter-clockwise."""
    p = resample(chaikin(to_arch(side, slim(MAN if side < 0 else WOMAN))), STEP)
    area = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
    return p if area > 0 else p[::-1]


def _miter(p: np.ndarray, closed: bool) -> np.ndarray:
    """In-plane offset directions at each point of a polyline (x, z), mitred, length >= 1."""
    d = np.diff(np.vstack([p, p[:1]]) if closed else p, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None]
    nrm = np.column_stack([-d[:, 1], d[:, 0]])          # left normal of each segment
    if closed:
        prev = np.roll(nrm, 1, axis=0)
        m = prev + nrm
    else:
        m = np.vstack([nrm[:1], nrm[:-1] + nrm[1:], nrm[-1:]])
    m /= np.linalg.norm(m, axis=1)[:, None]
    ref = nrm if closed else np.vstack([nrm, nrm[-1:]])
    cos = np.clip(np.sum(m * ref, axis=1), 0.3, 1.0)
    return m / cos[:, None]


def tube(p: np.ndarray, w: float, closed: bool = True) -> list[list[tuple]]:
    """Square-section tube along a polyline in the plane y = 0: four quads per segment (outward normals)."""
    h = w / 2
    m = _miter(p, closed) * h
    # corners at each point, (x, y, z): out-of-plane +-y, in-plane +-m
    c = [np.column_stack([p[:, 0] + sm * m[:, 0], np.full(len(p), sy * h), p[:, 1] + sm * m[:, 1]])
         for sm, sy in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    n = len(p)
    seg = range(n) if closed else range(n - 1)
    p3 = np.column_stack([p[:, 0], np.zeros(n), p[:, 1]])
    out, inside = [], []
    for i in seg:
        j = (i + 1) % n
        for k in range(4):
            a, b = c[k], c[(k + 1) % 4]
            out.append([tuple(np.round(a[i], 4)), tuple(np.round(b[i], 4)), tuple(np.round(b[j], 4)), tuple(np.round(a[j], 4))])
            inside.append((p3[i] + p3[j]) / 2)
    if not closed:  # end caps, just inside the ends
        out.append([tuple(np.round(c[k][0], 4)) for k in (3, 2, 1, 0)])
        out.append([tuple(np.round(c[k][-1], 4)) for k in range(4)])
        inside += [p3[0] + (p3[1] - p3[0]) * 0.5, p3[-1] + (p3[-2] - p3[-1]) * 0.5]
    return _orient(out, inside)


def bar(a, b, w: float) -> list[list[tuple]]:
    """Square-section bar between two points (x, y, z) in 3D, six quads."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = (b - a) / np.linalg.norm(b - a)
    up = np.array([0.0, 1.0, 0.0]) if abs(d[1]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(d, up); e1 /= np.linalg.norm(e1)
    e2 = np.cross(d, e1)
    h = w / 2
    ring = [(h, h), (h, -h), (-h, -h), (-h, h)]
    A = [a + s1 * e1 + s2 * e2 for s1, s2 in ring]
    B = [b + s1 * e1 + s2 * e2 for s1, s2 in ring]
    r = lambda v: tuple(np.round(v, 4))
    quads = [[r(A[k]), r(A[(k + 1) % 4]), r(B[(k + 1) % 4]), r(B[k])] for k in range(4)]
    quads += [[r(v) for v in A[::-1]], [r(v) for v in B]]
    return _orient(quads, [(a + b) / 2] * len(quads))


def _orient(quads: list[list[tuple]], inside: list[np.ndarray]) -> list[list[tuple]]:
    """Reverse each quad whose normal points towards its `inside` point (a point on the centre line)."""
    out = []
    for q, c in zip(quads, inside):
        a = np.array(q)
        n = np.cross(a[1] - a[0], a[2] - a[0])
        out.append(q if np.dot(n, a.mean(axis=0) - c) >= 0 else q[::-1])
    return out


def tube_polygons() -> list[list[tuple]]:
    return tube(outline(-1), TUBE_W) + tube(outline(1), TUBE_W)


def frame_lines() -> list[tuple[np.ndarray, np.ndarray]]:
    """The frame bars as (a, b) pairs in (x, y, z)."""
    out = []
    tops = []
    for side in (-1, 1):
        for v, (u0, u1) in ((RAIL_BACK, RAIL_BACK_U), (RAIL_FRONT, RAIL_FRONT_U)):
            a, b = to_arch(side, [(u0, v), (u1, v)])
            out.append((a, b))
            if v == RAIL_BACK:
                tops.append(b)
        for u in CROSS_U:
            a, b = to_arch(side, [(u, RAIL_BACK), (u, RAIL_FRONT)])
            out.append((a, b))
    out.append((tops[0], tops[1]))   # apex bar joining the two back rails
    to3 = lambda p: np.array([p[0], 0.0, p[1]])
    return [(to3(a), to3(b)) for a, b in out]


def frame_polygons() -> list[list[tuple]]:
    return [q for a, b in frame_lines() for q in bar(a, b, BAR_W)]


def anchors() -> dict[str, np.ndarray]:
    """Points of the frame the cables hang from, (x, y, z): top of each back rail and its foot end."""
    out = {}
    for side, name in ((-1, "man"), (1, "woman")):
        foot, top = to_arch(side, [(RAIL_BACK_U[0], RAIL_BACK), (RAIL_BACK_U[1], RAIL_BACK)])
        out[f"{name}_top"] = np.array([top[0], 0.0, top[1]])
        out[f"{name}_foot"] = np.array([foot[0], 0.0, foot[1]])
    return out


def wire_lines(width: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """Cables of one arch between facades `width` apart (x = -width/2 and +width/2): from the top of each figure's
    rail up to its facade 1.5 m higher, and from each foot end level to its facade."""
    a = anchors()
    half = width / 2
    out = []
    for side, name in ((-1, "man"), (1, "woman")):
        top, foot = a[f"{name}_top"], a[f"{name}_foot"]
        out.append((top, np.array([side * half, 0.0, top[2] + 1.5])))
        if abs(foot[0]) < half - 0.05:
            out.append((foot, np.array([side * half, 0.0, foot[2] + 0.2])))
    return out


def wire_polygons(width: float) -> list[list[tuple]]:
    return [q for a, b in wire_lines(width) for q in bar(a, b, WIRE_W)]


def glow_ribbon(side: int, half_width: float = 0.22):
    """Flat ribbon in the arch plane along a figure's outline: (P (n, 3), glow (n,), triangles (m, 3)).
    glow is 1 on the centre line and 0 on both edges."""
    p = outline(side)
    m = _miter(p, True) * half_width
    n = len(p)
    to3 = lambda q: np.column_stack([q[:, 0], np.zeros(len(q)), q[:, 1]])
    P = np.vstack([to3(p), to3(p + m), to3(p - m)])
    glow = np.r_[np.ones(n), np.zeros(2 * n)]
    tris = []
    for i in range(n):
        j = (i + 1) % n
        for off in (n, 2 * n):
            tris += [(i, j, off + j), (i, off + j, off + i)]
    return P, glow, np.array(tris, np.int64)


def extent(width: float) -> tuple[float, float]:
    """(z min, z max) of the arch with its cables."""
    zs = [p[2] for q in tube_polygons() + frame_polygons() + wire_polygons(width) for p in q]
    return min(zs), max(zs)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Preview the Noi arch (PNG).")
    ap.add_argument("png", nargs="?", default="noi_arch_preview.png")
    ap.add_argument("--width", type=float, default=11.5, help="facade to facade, m")
    a = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 6.5), facecolor="#0b0d1a")
    ax.set_facecolor("#0b0d1a")
    for aa, bb in wire_lines(a.width):
        ax.plot([aa[0], bb[0]], [aa[2], bb[2]], color="#777", lw=0.8)
    for aa, bb in frame_lines():
        ax.plot([aa[0], bb[0]], [aa[2], bb[2]], color="#999", lw=1.0)
    for side in (-1, 1):
        p = outline(side)
        q = np.vstack([p, p[:1]])
        ax.plot(q[:, 0], q[:, 1], color="#ff3b1f", lw=6, alpha=0.25)
        ax.plot(q[:, 0], q[:, 1], color="#ff6a4d", lw=1.8)
    for x in (-a.width / 2, a.width / 2):
        ax.axvline(x, color="#c9b99a", lw=3)
    ax.axhline(0, color="#555", lw=2)
    ax.set_aspect("equal")
    ax.set_xlim(-a.width / 2 - 0.5, a.width / 2 + 0.5)
    ax.set_ylim(-0.3, 12)
    ax.tick_params(colors="#aaa")
    ax.set_title(f"Noi arch: {len(tube_polygons())} tube quads, {len(frame_polygons())} frame quads; "
                 f"street {a.width:g} m", color="#ddd")
    fig.savefig(a.png, dpi=110, bbox_inches="tight", facecolor=fig.get_facecolor())
    print(a.png)
