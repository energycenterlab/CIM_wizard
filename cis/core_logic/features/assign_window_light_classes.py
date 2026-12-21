import hashlib

import pandas as pd

from ._window_lights import GROUPS, USES, class_id


def assign_window_light_classes(buildings: pd.DataFrame, groups: int = GROUPS) -> pd.DataFrame:
    """Give every building a window light class: its EUReCA use x one of `groups` groups.

    Use from `building_type` (URBEM) or else `landuse_category` (DBGT): residential, services
    (offices) or school; anything else counts as residential. The group is a stable hash of the
    building id, so neighbours fall in different groups and do not switch their lights together.
    Adds `window_light_use`, `window_light_group` (0-based) and `window_light_class` (e.g. residential_g3).
    """
    source = buildings["building_type"] if "building_type" in buildings.columns else buildings.get("landuse_category")
    uses = (source if source is not None else pd.Series("residential", index=buildings.index))
    uses = uses.astype("string").str.lower().map(USES).fillna("residential")
    group = buildings["building_id"].map(
        lambda building_id: int(hashlib.sha256(str(building_id).encode()).hexdigest()[:8], 16) % groups
    )
    result = buildings.copy()
    result["window_light_use"] = uses.to_numpy()
    result["window_light_group"] = group.to_numpy()
    result["window_light_class"] = [class_id(u, g) for u, g in zip(result["window_light_use"], result["window_light_group"])]
    return result
