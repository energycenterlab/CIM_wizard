"""Exact 3D cutting of planar polygons and curves at a 2D region, and triangulation.

A planar face is cut in plan (x, y) and every new corner gets the z of the face's own plane,
so a cut terrain triangle or road surface stays exactly where it was. Faces steeper than
STEEP_NORMAL_Z (walls, kerbs) cannot be cut in plan; they are kept whole when their centre is
inside the region and dropped otherwise. Curves are cut segment by segment, z interpolated
along each segment.
"""

from __future__ import annotations

from collections.abc import Sequence

import mapbox_earcut
import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient

STEEP_NORMAL_Z = 0.05  # |n_z| below this: the face is (nearly) vertical
MIN_AREA = 1e-4  # m², pieces smaller than this are slivers of the cut
MIN_LENGTH = 1e-3  # m


def ring_array(ring) -> np.ndarray:
    coordinates = np.asarray(ring.coords, dtype=float)
    if coordinates.shape[1] == 2:
        coordinates = np.column_stack([coordinates, np.zeros(len(coordinates))])
    return coordinates


def newell_normal(points: np.ndarray) -> np.ndarray:
    """Unnormalised normal of a ring (length = 2 x area), right-hand rule."""
    shifted = points[:, :3] - points[0, :3]
    return np.cross(shifted, np.roll(shifted, -1, axis=0)).sum(axis=0)


def _polygons_of(geometry: BaseGeometry) -> list[Polygon]:
    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [part for item in geometry.geoms for part in _polygons_of(item)]
    return []


def _lines_of(geometry: BaseGeometry) -> list[LineString]:
    if geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [part for item in geometry.geoms for part in _lines_of(item)]
    return []


def clip_polygon(polygon: Polygon, region: BaseGeometry) -> list[Polygon]:
    """The parts of a planar 3D polygon inside `region` (2D, prepared), with exact z and the
    same orientation as the input. `[polygon]` itself when it lies wholly inside."""
    exterior = ring_array(polygon.exterior)
    normal = newell_normal(exterior)
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        return []
    unit = normal / length
    plan = Polygon(exterior[:, :2], [ring_array(ring)[:, :2] for ring in polygon.interiors])
    if abs(unit[2]) < STEEP_NORMAL_Z:
        centre = plan.centroid if not plan.is_empty and plan.area > 0 else shapely.Point(exterior[:, :2].mean(axis=0))
        return [polygon] if region.covers(centre) else []
    if not plan.is_valid:
        plan = plan.buffer(0)
    if region.covers(plan):
        return [polygon]
    if not region.intersects(plan):
        return []
    origin = exterior[0]

    def z_at(xy: np.ndarray) -> np.ndarray:
        return origin[2] - (unit[0] * (xy[:, 0] - origin[0]) + unit[1] * (xy[:, 1] - origin[1])) / unit[2]

    sign = 1.0 if unit[2] > 0 else -1.0
    pieces = []
    for part in _polygons_of(plan.intersection(region)):
        if part.area < MIN_AREA:
            continue
        part = orient(part, sign=sign)
        rings = []
        for ring in [part.exterior, *part.interiors]:
            xy = np.asarray(ring.coords, dtype=float)[:, :2]
            rings.append(np.column_stack([xy, z_at(xy)]))
        pieces.append(Polygon(rings[0], rings[1:]))
    return pieces


def clip_line(line: LineString, region: BaseGeometry) -> list[LineString]:
    """The parts of a 3D curve inside `region`, z interpolated along each cut segment."""
    points = np.asarray(line.coords, dtype=float)
    if points.shape[1] == 2:
        points = np.column_stack([points, np.zeros(len(points))])
    if len(points) < 2:
        return []
    plan = LineString(points[:, :2])
    if region.covers(plan):
        return [line]
    if not region.intersects(plan):
        return []
    starts, ends = points[:-1], points[1:]
    segments = shapely.linestrings(np.stack([starts[:, :2], ends[:, :2]], axis=1))
    cuts = shapely.intersection(segments, region)
    parts: list[list[np.ndarray]] = []
    for index, cut in enumerate(cuts):
        start, end = starts[index], ends[index]
        span = float(np.linalg.norm(end[:2] - start[:2]))
        for piece in _lines_of(cut):
            xy = np.asarray(piece.coords, dtype=float)[:, :2]
            t = np.zeros(len(xy)) if span == 0 else np.linalg.norm(xy - start[:2], axis=1) / span
            xyz = np.column_stack([xy, start[2] + t * (end[2] - start[2])])
            if parts and np.allclose(parts[-1][-1][-1], xyz[0], atol=1e-6):
                parts[-1].append(xyz[1:])
            else:
                parts.append([xyz])
    lines = []
    for chunks in parts:
        coordinates = np.vstack(chunks)
        if len(coordinates) >= 2 and LineString(coordinates[:, :2]).length >= MIN_LENGTH:
            lines.append(LineString(coordinates))
    return lines


def triangulate(polygon: Polygon) -> tuple[np.ndarray, np.ndarray]:
    """(vertices N x 3, triangles M x 3) of a planar 3D polygon with holes (earcut in the
    plane the polygon is most parallel to). Triangles keep the polygon's orientation."""
    rings = [ring_array(polygon.exterior)[:-1]] + [ring_array(ring)[:-1] for ring in polygon.interiors]
    rings = [ring for ring in rings if len(ring) >= 3]
    if not rings:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.uint32)
    vertices = np.vstack(rings)
    normal = newell_normal(rings[0])
    drop = int(np.argmax(np.abs(normal)))
    keep = [axis for axis in range(3) if axis != drop]
    ring_ends = np.cumsum([len(ring) for ring in rings]).astype(np.uint32)
    indices = mapbox_earcut.triangulate_float64(vertices[:, keep], ring_ends)
    triangles = np.asarray(indices, dtype=np.uint32).reshape(-1, 3)
    if len(triangles):
        a, b, c = (vertices[triangles[:, k]] for k in range(3))
        flipped = np.einsum("ij,j->i", np.cross(b - a, c - a), normal) < 0
        triangles[flipped] = triangles[flipped][:, ::-1]
    return vertices, triangles


def triangles_as_polygons(polygon: Polygon) -> list[Polygon]:
    vertices, triangles = triangulate(polygon)
    return [Polygon(vertices[triangle]) for triangle in triangles]


def implicit_matrix(text: str | None) -> np.ndarray:
    """3DCityDB stores the 4x4 transformation row by row as 16 numbers."""
    if not text:
        return np.eye(4)
    values = [float(value) for value in text.split()]
    return np.asarray(values, dtype=float).reshape(4, 4) if len(values) == 16 else np.eye(4)


def place_prototype(polygons: Sequence[Polygon], matrix: np.ndarray, reference: Sequence[float]) -> list[Polygon]:
    """Prototype polygons in world coordinates: reference point + matrix x prototype point."""
    placed = []
    offset = np.asarray(reference[:3], dtype=float)
    for polygon in polygons:
        rings = []
        for ring in [polygon.exterior, *polygon.interiors]:
            points = ring_array(ring)
            homogeneous = np.column_stack([points, np.ones(len(points))])
            rings.append((homogeneous @ matrix.T)[:, :3] + offset)
        placed.append(Polygon(rings[0], rings[1:]))
    return placed
