import numpy as np
import pandas as pd
import shapely

from .build_point_table import SNAP_M, point_ids_from_coordinates


def assign_footprint_rings(
    buildings: pd.DataFrame,
    points: pd.DataFrame,
    geometry_column: str = "lod0_footprint_4326",
    snap_m: float = SNAP_M,
) -> pd.DataFrame:
    """Add `footprint_rings` (lists of snapped `point_id`s per ring) to a copy of `buildings`."""
    known_ids = set(points["point_id"])
    geometry = buildings[geometry_column]
    if isinstance(geometry.iloc[0], str):
        polygons = shapely.from_wkt(geometry.to_numpy())
    else:
        polygons = geometry.to_numpy()
    rings, ring_building = shapely.get_rings(polygons, return_index=True)
    coordinates, coordinate_ring = shapely.get_coordinates(rings, return_index=True)
    is_closing = np.empty(len(coordinate_ring), dtype=bool)
    is_closing[:-1] = coordinate_ring[:-1] != coordinate_ring[1:]
    is_closing[-1] = True
    coordinates = coordinates[~is_closing]
    coordinate_ring = coordinate_ring[~is_closing]
    point_id, _, _ = point_ids_from_coordinates(coordinates[:, 0], coordinates[:, 1], snap_m)
    missing = ~np.isin(point_id, list(known_ids))
    if missing.any():
        raise ValueError(
            f"{missing.sum()} corners are not in the point table. "
            "Rebuild the point table from these same footprints."
        )
    vertices = pd.DataFrame({"ring_index": coordinate_ring, "point_id": point_id})
    point_ids_per_ring = vertices.groupby("ring_index", sort=False)["point_id"].agg(
        lambda ids: [pt for pt, nxt in zip(ids, list(ids[1:]) + [None]) if pt != nxt]
    )
    ring_table = pd.DataFrame({
        "building_index": ring_building,
        "ring_index": np.arange(len(rings)),
    })
    ring_table["point_ids"] = ring_table["ring_index"].map(point_ids_per_ring)
    rings_per_building = ring_table.groupby("building_index", sort=False)["point_ids"].agg(list)
    result = buildings.copy()
    result["footprint_rings"] = rings_per_building.reindex(np.arange(len(buildings))).to_numpy()
    return result
