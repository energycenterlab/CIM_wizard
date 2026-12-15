"""GTFS shapes in 3D, and snapping GPS fixes to them.

A `Shape` is one GTFS shape (the path of a trip), densified to 10 m like the draped route curves
in 3DCityDB, with a height at every vertex:

- `route`: from the route curve `route_<shape_id>` (gen:GenericCityObject lod1Geometry, lineage
  `torino_transit_routes`), which lies 0.35 m above the relief. A vertex takes the curve's height
  when the curve passes within `CURVE_TOL` of it.
- `extended`: the curves are clipped to the Comune di Torino. Outside it a vertex takes the height
  of the curve along the shape: linear between two modelled stretches, constant past the last one.
- `nearest_route`: a shape that never enters the Comune takes, everywhere, the height of the
  nearest route curve.

Geometry runs in a local plane around Torino (equirectangular at 45.07°N, metres), from the
WGS84 coordinates the database returns, so no projection library is needed. Over the GTT network
its scale is right within 0.3%; distances along a shape (`d`) are in this plane, and the same
plane is used everywhere, so positions and distances stay consistent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import shapely

LAT0, LON0 = 45.07, 7.68
R_EARTH = 6_371_008.8
KX = R_EARTH * math.radians(1.0) * math.cos(math.radians(LAT0))   # m per degree of longitude
KY = R_EARTH * math.radians(1.0)                                   # m per degree of latitude

STEP = 10.0             # m between vertices, as the draped route curves (load_transit_network.STEP)
CURVE_TOL = 3.0         # m: a vertex takes the route curve's height when the curve is this close
SNAP_MAX = 50.0         # m: a fix farther than this from its shape is not snapped
PASS_SLACK = 15.0       # m: other passes of the shape this much farther still compete (loops, two-way streets)
BEARING_WEIGHT = 0.25   # m of distance per degree of bearing mismatch, when choosing between passes
H_SOURCES = ("route", "extended", "nearest_route")


def to_local(lon, lat) -> tuple[np.ndarray, np.ndarray]:
    return (np.asarray(lon, float) - LON0) * KX, (np.asarray(lat, float) - LAT0) * KY


def to_wgs84(x, y) -> tuple[np.ndarray, np.ndarray]:
    return np.asarray(x, float) / KX + LON0, np.asarray(y, float) / KY + LAT0


def densify(P: np.ndarray, step: float) -> np.ndarray:
    """(n, k) polyline -> no segment longer than `step` in its first two columns (original vertices kept)."""
    out = [P[:1]]
    for a, b in zip(P[:-1], P[1:]):
        n = max(1, int(math.ceil(math.hypot(*(b[:2] - a[:2])) / step)))
        t = np.arange(1, n + 1)[:, None] / n
        out.append(a + t * (b - a))
    return np.vstack(out)


def fill_along(z: np.ndarray) -> np.ndarray:
    """NaN heights take the height along the line: linear between valid ones, constant past the ends."""
    ok = ~np.isnan(z)
    if ok.all() or not ok.any():
        return z
    k = np.arange(len(z))
    return np.interp(k, k[ok], z[ok])


def dp3(P: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker in 3D: indices of the vertices of P (n, 3) needed to stay within tol of it."""
    keep = np.zeros(len(P), bool)
    keep[[0, -1]] = True
    stack = [(0, len(P) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        seg = P[b] - P[a]
        L2 = float(seg @ seg)
        Q = P[a + 1:b] - P[a]
        t = np.clip(Q @ seg / L2, 0, 1) if L2 > 0 else np.zeros(len(Q))
        dist = np.linalg.norm(Q - t[:, None] * seg, axis=1)
        k = int(dist.argmax())
        if dist[k] > tol:
            m = a + 1 + k
            keep[m] = True
            stack += [(a, m), (m, b)]
    return np.flatnonzero(keep)


def _angle_diff(a: np.ndarray | float, b: float) -> np.ndarray:
    return np.abs((np.asarray(a) - b + 180.0) % 360.0 - 180.0)


@dataclass
class Snap:
    d: float          # m along the shape
    offset: float     # m from the fix to the shape
    x: float
    y: float


class Shape:
    """One GTFS shape with heights; see the module docstring."""

    def __init__(self, shape_id: str, lonlat: np.ndarray, curve_lonlatz: list[np.ndarray],
                 fallback_z: float | None = None):
        self.shape_id = shape_id
        x, y = to_local(lonlat[:, 0], lonlat[:, 1])
        xy = densify(np.column_stack([x, y]), STEP)
        keep = np.r_[True, np.hypot(*np.diff(xy, axis=0).T) > 1e-6]     # drop repeated points
        self.xy = xy[keep]
        seg = np.diff(self.xy, axis=0)
        self.seg_len = np.hypot(seg[:, 0], seg[:, 1])
        self.d = np.r_[0.0, np.cumsum(self.seg_len)]
        self.seg_azimuth = np.degrees(np.arctan2(seg[:, 0], seg[:, 1])) % 360.0   # from north, clockwise
        self.z, self.src = self._heights(curve_lonlatz, fallback_z)

    @property
    def length(self) -> float:
        return float(self.d[-1])

    def _heights(self, curves: list[np.ndarray], fallback_z: float | None) -> tuple[np.ndarray, np.ndarray]:
        n = len(self.xy)
        z = np.full(n, np.nan)
        segs = []
        for c in curves:
            if len(c) >= 2:
                cx, cy = to_local(c[:, 0], c[:, 1])
                P = np.column_stack([cx, cy, c[:, 2]])
                segs.append(np.stack([P[:-1], P[1:]], axis=1))
        if segs:
            S = np.concatenate(segs)                                   # (m, 2, 3) curve segments
            tree = shapely.STRtree(shapely.linestrings(S[:, :, :2]))
            (pi, si), _ = tree.query_nearest(shapely.points(self.xy), max_distance=CURVE_TOL,
                                             return_distance=True, all_matches=False)
            A, AB = S[si, 0], S[si, 1] - S[si, 0]
            L2 = np.maximum((AB[:, :2] ** 2).sum(axis=1), 1e-12)
            t = np.clip(((self.xy[pi] - A[:, :2]) * AB[:, :2]).sum(axis=1) / L2, 0.0, 1.0)
            z[pi] = A[:, 2] + t * AB[:, 2]
        src = np.where(np.isnan(z), 1, 0).astype(np.int8)
        if np.isnan(z).all():
            src[:] = 2
            z[:] = np.nan if fallback_z is None else fallback_z
            return z, src
        return fill_along(z), src

    # ------------------------------------------------------------------ queries
    def snap(self, x: float, y: float, bearing: float | None = None) -> Snap:
        """Nearest point of the shape to (x, y). Where the shape passes the fix more than once
        (a loop, both directions of one street), the pass whose direction agrees with the GPS
        bearing wins over a slightly nearer one."""
        A = self.xy[:-1]
        AB = self.xy[1:] - A
        L2 = np.maximum((AB * AB).sum(axis=1), 1e-12)
        t = np.clip(((x - A[:, 0]) * AB[:, 0] + (y - A[:, 1]) * AB[:, 1]) / L2, 0.0, 1.0)
        qx, qy = A[:, 0] + t * AB[:, 0], A[:, 1] + t * AB[:, 1]
        dist = np.hypot(qx - x, qy - y)
        k = int(dist.argmin())
        best = float(dist[k])
        if bearing is not None and best <= SNAP_MAX:
            cand = np.flatnonzero(dist <= best + PASS_SLACK)
            if len(cand) > 1:
                # one candidate per pass: runs of consecutive segments
                runs = np.split(cand, np.flatnonzero(np.diff(cand) > 1) + 1)
                firsts = [int(r[dist[r].argmin()]) for r in runs]
                if len(firsts) > 1:
                    score = dist[firsts] + BEARING_WEIGHT * _angle_diff(self.seg_azimuth[firsts], bearing)
                    k = firsts[int(score.argmin())]
        return Snap(d=float(self.d[k] + t[k] * self.seg_len[k]), offset=float(dist[k]), x=float(qx[k]), y=float(qy[k]))

    def at(self, d: float) -> tuple[float, float, float, str]:
        """lon, lat, h and height source at distance d along the shape."""
        d = min(max(d, 0.0), self.length)
        x = float(np.interp(d, self.d, self.xy[:, 0]))
        y = float(np.interp(d, self.d, self.xy[:, 1]))
        z = float(np.interp(d, self.d, self.z))
        i = min(int(np.searchsorted(self.d, d)), len(self.src) - 1)
        lon, lat = to_wgs84(x, y)
        return float(lon), float(lat), z, H_SOURCES[int(self.src[i])]

    def heading(self, d: float, half: float = 5.0) -> float:
        """Direction of travel at d, degrees clockwise from true north (over +- half metres)."""
        a, b = max(d - half, 0.0), min(d + half, self.length)
        ax, ay = np.interp(a, self.d, self.xy[:, 0]), np.interp(a, self.d, self.xy[:, 1])
        bx, by = np.interp(b, self.d, self.xy[:, 0]), np.interp(b, self.d, self.xy[:, 1])
        return float(math.degrees(math.atan2(bx - ax, by - ay)) % 360.0)

    def nearest_height(self, x: float, y: float) -> float:
        """Height of the shape where it passes nearest to (x, y) (for fixes not snapped to it)."""
        i = int(np.hypot(self.xy[:, 0] - x, self.xy[:, 1] - y).argmin())
        return float(self.z[i])

    def for_client(self, tol: float = 0.25) -> dict:
        """The 3D path, simplified to tol metres, as flat [lon, lat, h, ...] with d at each vertex."""
        P = np.column_stack([self.xy, np.nan_to_num(self.z)])
        k = dp3(P, tol)
        lon, lat = to_wgs84(self.xy[k, 0], self.xy[k, 1])
        coords = [v for a, b, c in zip(lon, lat, self.z[k]) for v in
                  (round(float(a), 7), round(float(b), 7), None if math.isnan(c) else round(float(c), 2))]
        counts = np.bincount(self.src, weights=np.r_[np.diff(self.d), 0.0], minlength=3)
        return {
            "shape_id": self.shape_id,
            "length_m": round(self.length, 1),
            "d": [round(float(v), 2) for v in self.d[k]],
            "coords": coords,
            "h_source_m": {name: round(float(v), 1) for name, v in zip(H_SOURCES, counts) if v > 0},
        }
