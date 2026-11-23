"""3D area and orientation of planar polygons (Newell's method).

PostGIS ST_Area is planimetric, so a vertical wall has area 0 there; these
functions measure the true 3D area. Coordinates must be metric (EPSG:32632).
"""

from __future__ import annotations

import math

import numpy as np
from shapely.geometry import Polygon

ORIENTATION_BINS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _ring_vector_area(coordinates: np.ndarray) -> np.ndarray:
    """Newell vector of a ring: its direction is the normal, its length twice the area."""
    points = coordinates[:, :3] - coordinates[0, :3]
    following = np.roll(points, -1, axis=0)
    return np.cross(points, following).sum(axis=0)


def _ring_array(ring) -> np.ndarray:
    coordinates = np.asarray(ring.coords, dtype=float)
    if coordinates.shape[1] == 2:
        coordinates = np.column_stack([coordinates, np.zeros(len(coordinates))])
    return coordinates


def polygon_area_3d(polygon: Polygon) -> float:
    exterior = np.linalg.norm(_ring_vector_area(_ring_array(polygon.exterior))) / 2.0
    holes = sum(
        np.linalg.norm(_ring_vector_area(_ring_array(ring))) / 2.0 for ring in polygon.interiors
    )
    return float(exterior - holes)


def gross_area_3d(polygon: Polygon) -> float:
    """Area of the exterior ring only, i.e. a wall's area including its window holes."""
    return float(np.linalg.norm(_ring_vector_area(_ring_array(polygon.exterior))) / 2.0)


def polygon_normal(polygon: Polygon) -> np.ndarray | None:
    """Unit normal of the exterior ring (right-hand rule), or None for a degenerate ring."""
    vector = _ring_vector_area(_ring_array(polygon.exterior))
    length = np.linalg.norm(vector)
    if length == 0.0:
        return None
    return vector / length


def azimuth_deg(normal: np.ndarray) -> float | None:
    """Compass direction the surface faces: 0 = north, 90 = east. None when horizontal."""
    east, north = float(normal[0]), float(normal[1])
    if math.hypot(east, north) < 1e-6:
        return None
    return math.degrees(math.atan2(east, north)) % 360.0


def tilt_deg(normal: np.ndarray) -> float:
    """Angle from the horizontal plane: 0 = flat roof facing up, 90 = vertical wall."""
    up = max(-1.0, min(1.0, float(normal[2])))
    return math.degrees(math.acos(up))


def orientation_bin(azimuth: float | None) -> str | None:
    if azimuth is None:
        return None
    index = int(((azimuth + 22.5) % 360.0) // 45.0)
    return ORIENTATION_BINS[index]
