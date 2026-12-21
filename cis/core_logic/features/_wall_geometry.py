"""Small helpers shared by the wall, roof and window calculators (EPSG:32632, absolute heights)."""

import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon


def building_levels(buildings: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(ground z, eave z) per building: `eave_elevation_m`, else ground + `building_height_m`."""
    ground = pd.to_numeric(buildings["ground_elevation_m"], errors="coerce")
    height = pd.to_numeric(buildings["building_height_m"], errors="coerce")
    eave = pd.to_numeric(buildings["eave_elevation_m"], errors="coerce").fillna(ground + height)
    return ground.to_numpy(dtype=float), eave.to_numpy(dtype=float)


def vertical_polygon(line, z_bottom: float, z_top: float) -> Polygon:
    """Vertical rectangle over a 2D wall line.

    Wall lines run with the outside on their left (clockwise exterior rings), so the ring is
    written end -> start -> start top -> end top: counter-clockwise seen from outside, normal outward.
    """
    coordinates = shapely.get_coordinates(line)
    (x0, y0), (x1, y1) = coordinates[0], coordinates[-1]
    return Polygon([
        (x1, y1, z_bottom), (x0, y0, z_bottom), (x0, y0, z_top), (x1, y1, z_top),
    ])


def _newell(ring) -> np.ndarray:
    points = np.asarray(ring, dtype=float)[:, :3]
    nxt = np.roll(points, -1, axis=0)
    return np.array([
        np.sum((points[:, 1] - nxt[:, 1]) * (points[:, 2] + nxt[:, 2])),
        np.sum((points[:, 2] - nxt[:, 2]) * (points[:, 0] + nxt[:, 0])),
        np.sum((points[:, 0] - nxt[:, 0]) * (points[:, 1] + nxt[:, 1])),
    ])


def newell_normal(ring) -> np.ndarray:
    """Unit normal of a closed or open 3D ring (Newell's method); zeros when degenerate."""
    normal = _newell(ring)
    length = np.linalg.norm(normal)
    return normal / length if length > 0 else normal


def planar_area(polygon: Polygon) -> float:
    """Area of a planar 3D polygon (any tilt), holes removed."""
    area = 0.5 * np.linalg.norm(_newell(polygon.exterior.coords))
    return float(area - sum(0.5 * np.linalg.norm(_newell(ring.coords)) for ring in polygon.interiors))


def azimuth_inclination(normal: np.ndarray) -> tuple[float, float]:
    """Energy ADE angles of a face normal: azimuth clockwise from north (-1 if horizontal), tilt from horizontal."""
    horizontal = float(np.hypot(normal[0], normal[1]))
    inclination = float(np.degrees(np.arctan2(horizontal, normal[2])))
    if horizontal < 1e-9:
        return -1.0, inclination
    return float(np.degrees(np.arctan2(normal[0], normal[1])) % 360.0), inclination
