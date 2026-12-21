from pathlib import Path

import geopandas as gpd
import pandas as pd

NUMERIC = ["id_posto_pianta", "altezza", "diametro_medio_chioma", "diametro_fusto", "altezza_impalcato"]


def load_torino_trees(
    csv_path: str | Path,
    bbox_4326: tuple[float, float, float, float] | None = None,
) -> gpd.GeoDataFrame:
    """Torino tree census (`alberate`, one row per planted position) as EPSG:4326 points.

    Reads the cached CSV export (same columns as the `AlberatePt` WFS layer that
    `get_torino_trees` downloads and as `cim_vector.alberate`). `bbox_4326` =
    (min lon, min lat, max lon, max lat) clips to a window. Numeric census fields
    (height `altezza`, crown diameter `diametro_medio_chioma`, ...) are coerced to numbers.
    """
    table = pd.read_csv(csv_path, dtype={"num_posto_pianta": str, "id_pianta": str}, low_memory=False)
    trees = gpd.GeoDataFrame(
        table.drop(columns=["geometry"]),
        geometry=gpd.GeoSeries.from_wkt(table["geometry"]),
        crs="EPSG:4326",
    )
    if bbox_4326 is not None:
        min_x, min_y, max_x, max_y = bbox_4326
        trees = trees.cx[min_x:max_x, min_y:max_y]
    return normalise_tree_fields(trees.reset_index(drop=True))


def normalise_tree_fields(trees: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Coerce the numeric census fields (the WFS returns them as text, empty when missing)."""
    result = trees.copy()
    for column in NUMERIC:
        if column in result.columns:
            result[column] = pd.to_numeric(result[column], errors="coerce")
    return result
