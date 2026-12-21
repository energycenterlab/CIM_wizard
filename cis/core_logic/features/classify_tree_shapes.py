import pandas as pd

from ._tree_shapes import GROUPS, classify


def classify_tree_shapes(trees: pd.DataFrame, species_column: str = "descr_specie") -> pd.DataFrame:
    """Give every tree one of 13 crown-shape groups from its species (`shape_group`).

    Order: exact species, cultivar keyword ('pendula' -> weeping, 'fastigiata' -> columnar ...),
    two-word prefix, genus. Missing species -> `unknown`; unrecognised species are also `unknown`
    with `shape_matched` False. Adds `veg_class` (CityGML veg:class: deciduous tree, coniferous
    tree, palm, shrub, tree).
    """
    groups = trees[species_column].map(lambda species: classify(species if isinstance(species, str) else None))
    result = trees.copy()
    result["shape_matched"] = groups.notna()
    result["shape_group"] = groups.fillna("unknown")
    result["veg_class"] = result["shape_group"].map(lambda group: GROUPS[group]["cls"])
    return result
