import re

import pandas as pd

METHOD = "episcope distribution"
SIZE_CLASS_TO_BUILDING_CLASS = {"SFH": "SFH", "MFH": "MFH", "AB": "Apartments"}


def _construction_period_to_year(label: object) -> float | None:
    """DBGT labels: '1946 - 1960' -> midpoint, '1918 (al ..)' -> 1918, '2013' -> 2013."""
    if not isinstance(label, str):
        return None
    years = [int(value) for value in re.findall(r"\d{4}", label)]
    if not years:
        return None
    return sum(years) / len(years)


def _year_to_period_id(year: float, periods: pd.DataFrame) -> str | None:
    for _, period in periods.iterrows():
        year_to = period["year_to"]
        if pd.isna(year_to) or year <= year_to:
            return period["period_id"]
    return None


def assign_archetype_period_and_class(
    buildings: pd.DataFrame,
    tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Assign TABULA `archetype_period_id` and `archetype_class` with `_method` columns."""
    result = buildings.copy()
    periods = tables["periods"]
    years = result["construction_period"].map(_construction_period_to_year)
    result["archetype_period_id"] = years.map(
        lambda year: None if pd.isna(year) else _year_to_period_id(year, periods)
    )
    result["archetype_period_id_method"] = METHOD

    size_col = "tabula_size_class" if "tabula_size_class" in result.columns else "building_size_class"
    result["archetype_class"] = result[size_col].map(SIZE_CLASS_TO_BUILDING_CLASS)
    result["archetype_class_method"] = METHOD
    return result
