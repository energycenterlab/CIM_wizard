import pandas as pd
import shapely


def add_ground_to_footprint(buildings: pd.DataFrame) -> pd.DataFrame:
    """Lift EPSG:32632 footprints to `ground_elevation_m` (`lod0_3d_footprint_32632`)."""
    ground = pd.to_numeric(buildings["ground_elevation_m"], errors="coerce").to_numpy()
    result = buildings.copy()
    result["lod0_3d_footprint_32632"] = shapely.force_3d(
        buildings["lod0_footprint_32632"].to_numpy(),
        z=ground,
    )
    return result
