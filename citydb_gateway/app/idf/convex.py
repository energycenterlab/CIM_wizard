"""Convex pieces of a dented outside face, with a guard the converter's cut does not have.

The converter (`geometry/rings.py`, convex_pieces) cuts at the first dent along an edge, then
again on each half, until no piece has a dent. On many Torino flat roofs (20-30 corners, some on
an almost straight line) a corner that turns right by a few square micrometres counts as a dent,
each cut makes a sliver that keeps it, and the loop never ends: the converter hangs on those
buildings (b_21 still ran after 60 s).

When it does finish, the cut can also leave slivers of zero area, which EnergyPlus refuses.

`convex_pieces` here runs the converter's own cut first, so every face it cuts cleanly gets exactly
its pieces. It stops after a budget of cuts, when a cut fails or leaves a sliver, and then cuts the
face by ear clipping (mapbox-earcut) and merges the triangles back while the union stays convex
(Hertel-Mehlhorn: at most four times the fewest possible pieces). The fallback uses only the
face's own corners, in its own order, so every piece faces the same way as the face.
"""

from __future__ import annotations

import mapbox_earcut
import numpy as np

from app.idf import rings

EPSILON = 1e-9  # the converter's tolerance on a turn (m²)
MIN_PIECE_AREA = 1e-3  # m²: a piece below it is a sliver of a cut, which EnergyPlus refuses


def _converter_cut(points: list) -> list[list[list[float]]] | None:
    """The converter's convex_pieces with a budget; None when it does not finish."""
    normal = rings.unit_normal(points)
    corners = [np.array(p, dtype=float) for p in rings.drop_closing_point(points)]
    budget = 2 * len(corners) + 10  # each sound cut removes a dent, so this is never reached
    waiting = [corners]
    pieces = []
    cuts = 0
    while waiting:
        current = waiting.pop(0)
        dent = rings._first_dent(current, normal)
        if dent is None:
            pieces.append([[float(x), float(y), float(z)] for x, y, z in current])
            continue
        cuts += 1
        if cuts > budget:
            return None
        try:
            first, second = rings._cut_at(current, dent, normal)
        except (TypeError, ValueError, ZeroDivisionError, FloatingPointError):
            return None  # e.g. no edge hit
        if len(first) < 3 or len(second) < 3:
            return None
        waiting.extend((first, second))
    return pieces


def _turn_2d(a, b, c) -> float:
    return float((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))


def _is_convex_2d(polygon: list[int], xy: np.ndarray) -> bool:
    count = len(polygon)
    return all(_turn_2d(xy[polygon[i - 1]], xy[polygon[i]], xy[polygon[(i + 1) % count]]) >= -EPSILON
               for i in range(count))


def _merge(first: list[int], second: list[int], a: int, b: int) -> list[int]:
    """`first` holds edge a -> b, `second` holds b -> a: the polygon without that edge."""
    i = first.index(b)
    first_from_b = first[i:] + first[:i]  # b ... a
    j = second.index(a)
    second_from_a = second[j:] + second[:j]  # a ... b
    return first_from_b + second_from_a[1:-1]


def _triangulated(points: list) -> list[list[list[float]]]:
    """Hertel-Mehlhorn: ear-clip, then merge neighbouring pieces while the result stays convex."""
    normal = rings.unit_normal(points)
    corners: list[np.ndarray] = []
    for point in rings.drop_closing_point(points):
        corner = np.array(point, dtype=float)
        if not corners or np.linalg.norm(corner - corners[-1]) > 1e-6:
            corners.append(corner)
    if len(corners) > 1 and np.linalg.norm(corners[0] - corners[-1]) <= 1e-6:
        corners.pop()
    longest = max(range(len(corners)), key=lambda i: np.linalg.norm(corners[(i + 1) % len(corners)] - corners[i]))
    axis_u = corners[(longest + 1) % len(corners)] - corners[longest]
    axis_u = axis_u - np.dot(axis_u, normal) * normal
    axis_u /= np.linalg.norm(axis_u)
    axis_v = np.cross(normal, axis_u)  # (u, v, normal) right-handed: the ring stays counter-clockwise
    origin = corners[0]
    xy = np.array([[np.dot(c - origin, axis_u), np.dot(c - origin, axis_v)] for c in corners], dtype=np.float64)
    triangles = mapbox_earcut.triangulate_float64(xy, np.array([len(xy)], dtype=np.uint32))
    polygons = []
    for k in range(0, len(triangles), 3):
        triangle = [int(index) for index in triangles[k:k + 3]]
        if _turn_2d(*(xy[index] for index in triangle)) < 0:
            triangle.reverse()
        polygons.append(triangle)
    merged = True
    while merged:
        merged = False
        owner = {}
        for number, polygon in enumerate(polygons):
            for i, a in enumerate(polygon):
                owner[(a, polygon[(i + 1) % len(polygon)])] = number
        for (a, b), number in owner.items():
            other = owner.get((b, a))
            if other is None or other == number:
                continue
            candidate = _merge(polygons[number], polygons[other], a, b)
            if _is_convex_2d(candidate, xy):
                polygons[number] = candidate
                del polygons[other]
                merged = True
                break
    pieces = []
    for polygon in polygons:
        cleaned = rings._clean_ring([corners[index] for index in polygon], normal)
        if len(cleaned) >= 3:
            pieces.append([[float(x), float(y), float(z)] for x, y, z in cleaned])
    return pieces


def convex_pieces(points: list) -> tuple[list[list[list[float]]], str | None]:
    """(pieces, why): the converter's cut when it finishes, covers the face and leaves no sliver
    (why = None); else the triangulation, and `why` says what was wrong with the cut."""
    pieces = _converter_cut(points)
    if pieces is None:
        return _triangulated(points), "the converter's convex cut does not finish on this face"
    area = rings.polygon_area(points)
    if abs(sum(rings.polygon_area(p) for p in pieces) - area) > 1e-6 * max(area, 1.0):
        return _triangulated(points), "the converter's convex cut does not cover this face"
    if min(rings.polygon_area(p) for p in pieces) < MIN_PIECE_AREA:
        return _triangulated(points), "the converter's convex cut leaves a sliver of almost no area"
    return pieces, None
