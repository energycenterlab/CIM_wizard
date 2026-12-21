import numpy as np
import pandas as pd
import shapely

from ._street_lamps import ROAD_LIFT
from .load_dtm import sample_dtm


def add_lamp_ground_height(lamps: pd.DataFrame, mesh, roads=None, dtm=None) -> pd.DataFrame:
    """Ground height straight below each lamp, on the same surfaces as the relief and road layers.

    The height is the plane of the terrain-mesh triangle under the lamp (exactly the relief TIN of
    `build_terrain_mesh`), + 0.30 m when the lamp stands on a draped road polygon (`roads` from
    `load_bdtre_roads`), so the foot sits on the surface that is drawn. Outside the mesh the DTM is
    sampled instead (if `dtm` is given). Adds `ground_z` and `ground_surface` (relief | road | dtm).
    """
    points = shapely.points(lamps["x_32632"].to_numpy(), lamps["y_32632"].to_numpy())
    lamp_index, triangle = mesh.tree.query(points, predicate="intersects")
    first = pd.Series(triangle, index=lamp_index).groupby(level=0).first()
    z = np.full(len(lamps), np.nan)
    hit = first.index.to_numpy()
    t = first.to_numpy()
    x = lamps["x_32632"].to_numpy()
    y = lamps["y_32632"].to_numpy()
    z[hit] = mesh.a[t] * x[hit] + mesh.b[t] * y[hit] + mesh.c[t]
    surface = np.where(np.isfinite(z), "relief", "dtm")

    if roads is not None and len(roads):
        road_tree = shapely.STRtree(roads.geometry.to_numpy())
        on_road = np.unique(road_tree.query(points, predicate="intersects")[0])
        on_road = on_road[np.isfinite(z[on_road])]
        z[on_road] += ROAD_LIFT
        surface[on_road] = "road"
    missing = ~np.isfinite(z)
    if missing.any() and dtm is not None:
        z[missing] = sample_dtm(dtm, x[missing], y[missing])

    result = lamps.copy()
    result["ground_z"] = np.round(z, 2)
    result["ground_surface"] = surface
    return result
