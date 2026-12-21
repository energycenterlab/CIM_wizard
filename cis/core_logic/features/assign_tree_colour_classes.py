import pandas as pd

from ._tree_phenology import CLASSES, classify, reference_rgb, rgb_to_hex


def assign_tree_colour_classes(trees: pd.DataFrame, species_column: str = "descr_specie") -> pd.DataFrame:
    """Give every tree one of 36 seasonal crown colour classes (`crown_colour_class`).

    The longest matching species prefix wins ('acer platanoides crimson king' before 'acer');
    unmatched species fall back on `veg_class` (conifer -> spruce_fir, palm, shrub) or `unknown`.
    Adds `colour_matched`, `leaf_habit` and `crown_summer_hex` (the static crown colour, which a
    Dynamizer per class then varies through the year, see `tree_phenology_calendar`).
    """
    veg_class = trees["veg_class"] if "veg_class" in trees.columns else pd.Series(None, index=trees.index)
    matches = [classify(species if isinstance(species, str) else None, veg)
               for species, veg in zip(trees[species_column], veg_class)]
    result = trees.copy()
    result["crown_colour_class"] = [cls for cls, _ in matches]
    result["colour_matched"] = [matched for _, matched in matches]
    result["leaf_habit"] = result["crown_colour_class"].map(lambda cls: CLASSES[cls].habit)
    result["crown_summer_hex"] = result["crown_colour_class"].map(lambda cls: rgb_to_hex(reference_rgb(CLASSES[cls])))
    return result
