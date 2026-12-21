import numpy as np
import pandas as pd

from ._tree_shapes import C_MAX, C_MIN, H_MAX, H_MIN


def estimate_tree_dimensions(trees: pd.DataFrame) -> pd.DataFrame:
    """Tree height and crown diameter in metres, measured where valid, estimated elsewhere.

    Census values outside the plausible ranges (height 1.5-45 m, crown 0.5-30 m) count as missing.
    A missing height comes from the crown through the shape group's median crown/height ratio,
    else the median height of the same species and age class, then shape group and age, then
    shape group, then the whole set; a missing crown comes from the height and that ratio.
    Run it on the whole city before clipping to a window, so the medians use every tree.
    Adds `tree_height_m`, `crown_diameter_m` and `dimension_source` (measured | estimated).
    """
    height = pd.to_numeric(trees["altezza"], errors="coerce")
    crown = pd.to_numeric(trees["diametro_medio_chioma"], errors="coerce")
    height = height.where((height > H_MIN) & (height <= H_MAX))
    crown = crown.where((crown > C_MIN) & (crown <= C_MAX))
    measured = height.notna() & crown.notna()

    group = trees["shape_group"]
    ratio = (crown / height).groupby(group).transform("median").fillna((crown / height).median())
    height = height.fillna((crown / ratio).clip(2.0, H_MAX))
    for keys in (["descr_specie", "descr_eta"], ["shape_group", "descr_eta"], ["shape_group"]):
        height = height.fillna(height.groupby([trees[k] for k in keys], dropna=True).transform("median"))
    height = height.fillna(height.median())
    crown = crown.fillna((height * ratio).clip(1.0, C_MAX))

    result = trees.copy()
    result["tree_height_m"] = height.round(2)
    result["crown_diameter_m"] = crown.round(2)
    result["dimension_source"] = np.where(measured, "measured", "estimated")
    return result
