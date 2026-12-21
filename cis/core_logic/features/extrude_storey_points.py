import numpy as np
import pandas as pd

from .parse_floor_count import parse_floor_count

LEVEL_SPAN = np.int64(100)
BASEMENT_HEIGHT_M = 3.0


def extrude_storey_points(
    buildings: pd.DataFrame,
    points: pd.DataFrame,
    basement_height_m: float = BASEMENT_HEIGHT_M,
) -> pd.DataFrame:
    """One 3D point per footprint corner per storey level."""
    footprint = points.set_index("point_id")
    floor_count = parse_floor_count(buildings["floor_count_raw"])
    rows = []
    for building, n_floors in zip(buildings.itertuples(index=False), floor_count):
        if pd.isna(n_floors) or int(n_floors) < 1 or pd.isna(building.building_height_m):
            continue
        n_floors = int(n_floors)
        if float(building.building_height_m) <= 0:
            continue
        storey_height = float(building.building_height_m) / n_floors
        ground = float(building.ground_elevation_m) if pd.notna(building.ground_elevation_m) else 0.0
        levels = [-basement_height_m] + [index * storey_height for index in range(n_floors + 1)]
        corner_ids = [point_id for ring in building.footprint_rings for point_id in ring]
        corners = footprint.loc[corner_ids]
        for level_index, relative_z in enumerate(levels):
            rows.append(pd.DataFrame({
                "point_id": corners.index.to_numpy() * LEVEL_SPAN + level_index,
                "footprint_point_id": corners.index.to_numpy(),
                "building_id": building.building_id,
                "level_index": level_index,
                "z": ground + relative_z,
                "x_32632": corners["x_32632"].to_numpy(),
                "y_32632": corners["y_32632"].to_numpy(),
                "lon": corners["lon"].to_numpy(),
                "lat": corners["lat"].to_numpy(),
            }))
    if not rows:
        return pd.DataFrame(
            columns=["point_id", "footprint_point_id", "building_id", "level_index", "z", "x_32632", "y_32632", "lon", "lat"]
        )
    return pd.concat(rows, ignore_index=True).drop_duplicates("point_id")
