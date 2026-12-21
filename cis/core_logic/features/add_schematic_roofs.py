import numpy as np
import pandas as pd
import shapely

SCHEMATIC_SLOPE = 0.15
GABLE_PERIODS = {"P1", "P2", "P3"}


def _schematic_kind(size_class, period):
    if size_class == "SFH":
        return "gable"
    if size_class in {"MFH", "AB"} and period in GABLE_PERIODS:
        return "gable"
    return "flat"


def _raise_polygon(polygon, height):
    coordinates = shapely.get_coordinates(polygon, include_z=True)
    coordinates[:, 2] += height
    return shapely.set_coordinates(polygon, coordinates)


def _schematic_gable(footprint, eave_z):
    corners = shapely.get_coordinates(shapely.minimum_rotated_rectangle(footprint))[:-1]
    nxt = (np.arange(4) + 1) % 4
    edge = np.linalg.norm(corners[nxt] - corners, axis=1)
    i = 0 if edge[0] >= edge[1] else 1
    a, b = corners[i], corners[(i + 1) % 4]
    c, d = corners[(i + 2) % 4], corners[(i + 3) % 4]
    rise = SCHEMATIC_SLOPE * edge[1 - i] / 2
    ridge_z = eave_z + rise
    ridge_start = (a + d) / 2
    ridge_end = (b + c) / 2

    def xyz(point, z):
        return (float(point[0]), float(point[1]), float(z))

    axis = shapely.LineString([xyz(ridge_start, ridge_z), xyz(ridge_end, ridge_z)])
    roof = shapely.MultiPolygon([
        shapely.Polygon([
            xyz(a, eave_z), xyz(b, eave_z),
            xyz(ridge_end, ridge_z), xyz(ridge_start, ridge_z),
        ]),
        shapely.Polygon([
            xyz(c, eave_z), xyz(d, eave_z),
            xyz(ridge_start, ridge_z), xyz(ridge_end, ridge_z),
        ]),
    ])
    return axis, roof


def add_schematic_roofs(buildings: pd.DataFrame) -> pd.DataFrame:
    """Add `main_roof_axe`, `roof_geo` and `roof_geo_method` (15% gable or flat)."""
    footprints = buildings["lod0_footprint_32632"].to_numpy()
    footprints_3d = buildings["lod0_3d_footprint_32632"].to_numpy()
    heights = pd.to_numeric(buildings["building_height_m"], errors="coerce").to_numpy()
    size_col = "building_size_class" if "building_size_class" in buildings.columns else "tabula_size_class"
    size_classes = buildings[size_col].to_numpy()
    periods = buildings["archetype_period_id"].to_numpy()
    axes, geos, methods = [], [], []
    for footprint, footprint_3d, height, size_class, period in zip(
        footprints, footprints_3d, heights, size_classes, periods
    ):
        if footprint is None or footprint_3d is None or not np.isfinite(height) or height <= 0:
            axes.append(None)
            geos.append(None)
            methods.append(None)
            continue
        ground_z = shapely.get_coordinates(footprint_3d, include_z=True)[0, 2]
        if _schematic_kind(size_class, period) == "gable":
            axis, roof = _schematic_gable(footprint, ground_z + float(height))
            axes.append(axis)
            geos.append(roof)
            methods.append("schematic_gable_15pct")
        else:
            axes.append(None)
            geos.append(_raise_polygon(footprint_3d, float(height)))
            methods.append("schematic_flat")
    result = buildings.copy()
    result["main_roof_axe"] = axes
    result["roof_geo"] = geos
    result["roof_geo_method"] = methods
    return result
