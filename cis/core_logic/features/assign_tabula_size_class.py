import pandas as pd

from .parse_floor_count import parse_floor_count


def assign_tabula_size_class(buildings: pd.DataFrame) -> pd.DataFrame:
    """`floor_count` and TABULA size class for residential buildings.

    SFH = 1 floor, MFH = 2..15 floors, AB = 16+ floors. Non-residential stays null.
    """
    result = buildings.copy()
    landuse = result["landuse_category"].astype("string").str.lower().str.strip()
    floor_count = parse_floor_count(result["floor_count_raw"]).astype("Int64")
    result["floor_count"] = floor_count

    is_residential = landuse.str.contains(r"\b(?:residenzial\w*|residential)\b", regex=True, na=False)
    is_non_residential = landuse.str.contains(
        r"\b(?:non\s+residenzial\w*|non[-_\s]+residential)\b", regex=True, na=False
    )
    is_residential = is_residential & ~is_non_residential

    result["tabula_size_class"] = pd.Series(pd.NA, index=result.index, dtype="string")
    result.loc[is_residential & (floor_count == 1), "tabula_size_class"] = "SFH"
    result.loc[is_residential & floor_count.between(2, 15), "tabula_size_class"] = "MFH"
    result.loc[is_residential & (floor_count >= 16), "tabula_size_class"] = "AB"
    result["tabula_size_class_method"] = "episcope"
    return result
