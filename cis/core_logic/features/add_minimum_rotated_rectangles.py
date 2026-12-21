import numpy as np
import pandas as pd
import shapely


def add_minimum_rotated_rectangles(buildings: pd.DataFrame, fill_threshold: float = 0.85) -> pd.DataFrame:
    """Fit the minimum rotated rectangle to each EPSG:32632 footprint and score the fit.

    Adds `minimum_rotated_rectangle_32632`, `footprint_area_m2`, `rectangle_area_m2`,
    `area_difference_m2`, `rectangle_fill` (footprint / rectangle area) and
    `rectangle_well_fitted` (fill >= `fill_threshold`): a well-fitted rectangle is used as the
    roofprint of a gable roof by `build_rectangle_roofs`.
    """
    footprints = shapely.make_valid(buildings["lod0_footprint_32632"].to_numpy())
    rectangles = shapely.minimum_rotated_rectangle(footprints)
    footprint_area = shapely.area(footprints)
    rectangle_area = shapely.area(rectangles)
    with np.errstate(divide="ignore", invalid="ignore"):
        fill = np.where(rectangle_area > 0, footprint_area / rectangle_area, np.nan)
    result = buildings.copy()
    result["minimum_rotated_rectangle_32632"] = rectangles
    result["footprint_area_m2"] = footprint_area
    result["rectangle_area_m2"] = rectangle_area
    result["area_difference_m2"] = rectangle_area - footprint_area
    result["rectangle_fill"] = fill
    result["rectangle_well_fitted"] = np.nan_to_num(fill, nan=0.0) >= fill_threshold
    return result
