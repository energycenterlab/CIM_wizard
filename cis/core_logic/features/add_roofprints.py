import numpy as np
import pandas as pd
import shapely


def add_roofprints(buildings: pd.DataFrame, distance_m: float = 0.5) -> pd.DataFrame:
    """Inset EPSG:32632 footprints by `distance_m` to avoid edge noise (`roofprint_32632`)."""
    footprints = shapely.make_valid(buildings["lod0_footprint_32632"].to_numpy())
    inset = shapely.buffer(footprints, -distance_m, join_style="mitre", mitre_limit=2)
    collapsed = shapely.is_empty(inset) | (shapely.area(inset) < 1)
    roofprints = np.where(collapsed, footprints, inset)
    result = buildings.copy()
    result["roofprint_32632"] = roofprints
    result["roofprint_method"] = np.where(collapsed, "footprint", f"inset_{distance_m:.1f}m")
    return result
