import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

TO_32632 = Transformer.from_crs("EPSG:4326", "EPSG:32632", always_xy=True)
TO_4326 = Transformer.from_crs("EPSG:32632", "EPSG:4326", always_xy=True)
SNAP_M = 0.5
Y_CELL_SPAN = np.int64(20_000_000)


def point_ids_from_coordinates(
    longitude,
    latitude,
    snap_m: float = SNAP_M,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Stable int64 id for each corner snapped to a `snap_m` grid in EPSG:32632."""
    x_metres, y_metres = TO_32632.transform(longitude, latitude)
    x_cell = np.round(x_metres / snap_m).astype(np.int64)
    y_cell = np.round(y_metres / snap_m).astype(np.int64)
    point_id = x_cell * Y_CELL_SPAN + y_cell
    return point_id, x_cell * snap_m, y_cell * snap_m


def build_point_table(
    buildings: pd.DataFrame,
    geometry_column: str = "lod0_footprint_4326",
    snap_m: float = SNAP_M,
) -> pd.DataFrame:
    """One row per distinct snapped footprint corner (`point_id`, `x_32632`, `y_32632`, `lon`, `lat`)."""
    geometry = buildings[geometry_column]
    if isinstance(geometry.iloc[0], str):
        polygons = shapely.from_wkt(geometry.to_numpy())
    else:
        polygons = geometry.to_numpy()
    coordinates = shapely.get_coordinates(shapely.get_rings(polygons))
    point_id, x_32632, y_32632 = point_ids_from_coordinates(
        coordinates[:, 0], coordinates[:, 1], snap_m
    )
    points = pd.DataFrame({
        "point_id": point_id,
        "x_32632": x_32632,
        "y_32632": y_32632,
    }).drop_duplicates("point_id")
    longitude, latitude = TO_4326.transform(points["x_32632"], points["y_32632"])
    points["lon"] = longitude
    points["lat"] = latitude
    return points.sort_values("point_id").reset_index(drop=True)
