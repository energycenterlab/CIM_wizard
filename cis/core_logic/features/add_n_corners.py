import numpy as np
import pandas as pd
import shapely


def add_n_corners(
    buildings: pd.DataFrame,
    geometry_column: str = "lod0_footprint_4326",
) -> pd.DataFrame:
    """Copy of `buildings` with an `n_corners` column (closing vertex excluded)."""
    geometry = buildings[geometry_column]
    if isinstance(geometry.iloc[0], str):
        polygons = shapely.from_wkt(geometry.to_numpy())
    else:
        polygons = geometry.to_numpy()
    rings, ring_building = shapely.get_rings(polygons, return_index=True)
    _, coordinate_ring = shapely.get_coordinates(rings, return_index=True)
    is_closing = np.empty(len(coordinate_ring), dtype=bool)
    is_closing[:-1] = coordinate_ring[:-1] != coordinate_ring[1:]
    is_closing[-1] = True
    corners_per_ring = pd.Series(coordinate_ring[~is_closing]).value_counts()
    corners_per_building = np.zeros(len(buildings), dtype=int)
    for ring_index, n_corners in corners_per_ring.items():
        corners_per_building[ring_building[ring_index]] += int(n_corners)
    result = buildings.copy()
    result["n_corners"] = corners_per_building
    return result
