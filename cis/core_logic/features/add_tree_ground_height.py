import numpy as np
import pandas as pd
from pyproj import Transformer

from .load_dtm import sample_dtm

_TO_32632 = Transformer.from_crs(4326, 32632, always_xy=True)


def add_tree_ground_height(trees: pd.DataFrame, dtm) -> pd.DataFrame:
    """Project tree points to EPSG:32632 and read the ground height under each from the DTM.

    `dtm` is the mosaic from `load_dtm`. Where the DTM has no data the height is the median of
    the trees of the same site (`descr_ambito`), else of all trees.
    Adds `x_32632`, `y_32632`, `ground_z` and `ground_height_source` (dtm | estimated).
    """
    x, y = _TO_32632.transform(trees.geometry.x.to_numpy(), trees.geometry.y.to_numpy())
    z = pd.Series(sample_dtm(dtm, x, y), index=trees.index, dtype=float)
    z = z.where(z > -90)
    source = np.where(z.notna(), "dtm", "estimated")
    if "descr_ambito" in trees.columns:
        z = z.fillna(z.groupby(trees["descr_ambito"]).transform("median"))
    z = z.fillna(z.median())
    result = trees.copy()
    result["x_32632"] = x
    result["y_32632"] = y
    result["ground_z"] = z.round(2)
    result["ground_height_source"] = source
    return result
