import math

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from ._wall_geometry import azimuth_inclination, building_levels, newell_normal, planar_area
from .add_minimum_rotated_rectangles import add_minimum_rotated_rectangles


def _four_corners(rectangle):
    if rectangle is None or rectangle.is_empty or rectangle.geom_type != "Polygon":
        return None
    corners = [(float(x), float(y)) for x, y in list(rectangle.exterior.coords)[:-1]]
    return corners if len(corners) == 4 else None


def _long_axis(corners):
    """Corners re-ordered as (a, b, c, d) with a-b and c-d the long (eave) sides."""
    c0, c1, c2, c3 = corners
    if math.dist(c0, c1) >= math.dist(c1, c2):
        return c0, c1, c2, c3
    return c1, c2, c3, c0


def _mid(p, q):
    return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)


def _ring_up(points):
    """Close a 3D ring and flip it so its normal points up."""
    ring = list(points) + [points[0]]
    return ring if newell_normal(np.array(ring))[2] >= 0 else ring[::-1]


def _ring_out(points, centre):
    """Close a vertical 3D ring and flip it so its normal points away from `centre`."""
    ring = list(points) + [points[0]]
    normal = newell_normal(np.array(ring))
    middle = np.mean(np.array(points)[:, :2], axis=0)
    return ring if np.dot(normal[:2], middle - np.asarray(centre)) >= 0 else ring[::-1]


def _face(building_id, face_idx, surface_id, roof_type, pitch, eave_z, ridge_z, polygon):
    azimuth, inclination = azimuth_inclination(newell_normal(polygon.exterior.coords))
    return {
        "building_id": building_id,
        "face_idx": face_idx,
        "surface_id": surface_id,
        "roof_type": roof_type,
        "pitch_deg": pitch,
        "eave_z": eave_z,
        "ridge_z": ridge_z,
        "azimuth_deg": azimuth,
        "inclination_deg": inclination,
        "area_m2": planar_area(polygon),
        "geometry": polygon,
    }


def build_rectangle_roofs(
    buildings: pd.DataFrame,
    pitch_deg: float = 30.0,
    default_height_m: float = 9.0,
) -> gpd.GeoDataFrame:
    """Gable roofs on well-fitted minimum rotated rectangles, flat roofs on every other footprint.

    A gable sits on the rectangle (the "minimum rectangle roofprint") with its ridge along the long
    side, `pitch_deg` slopes and two vertical gable-end triangles. Heights are absolute (EPSG:32632):
    the eave is `eave_elevation_m` (else ground + height, else ground + `default_height_m`).
    One row per face: building_id, face_idx, surface_id, roof_type (gable | gable_end | flat),
    pitch_deg, eave_z, ridge_z, azimuth_deg, inclination_deg, area_m2, geometry (3D polygon).
    Rings face outward (slopes up, gable ends away from the ridge).
    """
    if "rectangle_well_fitted" not in buildings.columns:
        buildings = add_minimum_rotated_rectangles(buildings)
    rise = math.tan(math.radians(pitch_deg))
    z_ground, z_eave = building_levels(buildings)
    z_eave = np.where(np.isfinite(z_eave), z_eave, z_ground + default_height_m)

    records = []
    for building_id, fitted, eave_z, footprint, rectangle in zip(
        buildings["building_id"].to_numpy(),
        buildings["rectangle_well_fitted"].fillna(False).to_numpy(),
        z_eave,
        buildings["lod0_footprint_32632"].to_numpy(),
        buildings["minimum_rotated_rectangle_32632"].to_numpy(),
    ):
        if not np.isfinite(eave_z) or footprint is None or footprint.is_empty:
            continue
        eave_z = float(eave_z)
        corners = _four_corners(rectangle) if fitted else None
        if corners is not None:
            a, b, c, d = _long_axis(corners)
            half_width = math.dist(b, c) / 2
            ridge_z = eave_z + rise * half_width
            ridge_bc, ridge_da = _mid(b, c), _mid(d, a)
            centre = _mid(ridge_bc, ridge_da)
            slopes = [
                [(*a, eave_z), (*b, eave_z), (*ridge_bc, ridge_z), (*ridge_da, ridge_z)],
                [(*c, eave_z), (*d, eave_z), (*ridge_da, ridge_z), (*ridge_bc, ridge_z)],
            ]
            for k, points in enumerate(slopes):
                records.append(_face(building_id, k, f"b_{building_id}_roof_{k}", "gable",
                                     pitch_deg, eave_z, ridge_z, Polygon(_ring_up(points))))
            ends = [
                [(*b, eave_z), (*c, eave_z), (*ridge_bc, ridge_z)],
                [(*d, eave_z), (*a, eave_z), (*ridge_da, ridge_z)],
            ]
            for k, points in enumerate(ends):
                records.append(_face(building_id, 2 + k, f"b_{building_id}_gable_{k}", "gable_end",
                                     pitch_deg, eave_z, ridge_z, Polygon(_ring_out(points, centre))))
            continue
        for k, part in enumerate(shapely.get_parts(shapely.make_valid(footprint))):
            if part.geom_type != "Polygon" or part.area <= 0:
                continue
            part = orient(part, 1.0)
            flat = Polygon(
                [(x, y, eave_z) for x, y in part.exterior.coords],
                [[(x, y, eave_z) for x, y in ring.coords] for ring in part.interiors],
            )
            records.append(_face(building_id, k, f"b_{building_id}_roof_{k}", "flat",
                                 0.0, eave_z, eave_z, flat))

    columns = ["building_id", "face_idx", "surface_id", "roof_type", "pitch_deg", "eave_z", "ridge_z",
               "azimuth_deg", "inclination_deg", "area_m2", "geometry"]
    return gpd.GeoDataFrame(records, columns=columns, geometry="geometry", crs="EPSG:32632")

