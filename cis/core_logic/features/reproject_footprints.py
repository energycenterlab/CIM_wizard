from concurrent.futures import ProcessPoolExecutor

import pandas as pd
import shapely
from pyproj import Transformer


def _reproject_chunk(footprints: pd.Series) -> list:
    if isinstance(footprints.iloc[0], str):
        polygons = shapely.from_wkt(footprints.to_numpy())
    else:
        polygons = footprints.to_numpy()
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32632", always_xy=True)
    return list(shapely.transform(polygons, transformer.transform, interleaved=False))


def reproject_footprints(
    buildings: pd.DataFrame,
    n_workers: int = 1,
    chunk_size: int = 5000,
    source_column: str = "lod0_footprint_4326",
) -> pd.DataFrame:
    """Reproject EPSG:4326 footprints to EPSG:32632 (`lod0_footprint_32632`)."""
    footprints = buildings[source_column]
    chunks = [
        footprints.iloc[start : start + chunk_size]
        for start in range(0, len(footprints), chunk_size)
    ]
    if n_workers <= 1 or len(chunks) <= 1:
        projected = [_reproject_chunk(chunk) for chunk in chunks]
    else:
        with ProcessPoolExecutor(max_workers=n_workers) as pool:
            projected = list(pool.map(_reproject_chunk, chunks))

    result = buildings.copy()
    result["lod0_footprint_32632"] = [polygon for chunk in projected for polygon in chunk]
    return result
