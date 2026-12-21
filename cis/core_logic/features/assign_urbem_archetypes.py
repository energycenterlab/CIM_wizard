import re

import numpy as np
import pandas as pd

OFFICE_USES = {
    "amministrativo",
    "amministrativo - sede regione",
    "amministrativo - sede ambasciata o consolato",
    "commerciale - terziario",
}
CATALOGUE_PERIODS = {
    "-1930": (1800, 1930),
    "1931-1940": (1931, 1940),
    "1941-1950": (1941, 1950),
    "1951-1960": (1951, 1960),
    "1961-1970": (1961, 1970),
    "1971-1980": (1971, 1980),
    "1981-1990": (1981, 1990),
    "1991-2000": (1991, 2000),
    "2001-2010": (2001, 2010),
    "2011-": (2011, 2100),
}
CODE_PREFIX = {
    ("residential", "apartment_block"): "RES_APPBLOCK",
    ("residential", "single_house"): "RES_SINGLE",
    ("office", None): "OFF",
    ("educational", None): "EDUC",
}


def _building_type(landuse):
    if landuse == "residenziale":
        return "residential"
    if landuse in OFFICE_USES:
        return "office"
    if isinstance(landuse, str) and landuse.startswith("servizi - istruzione"):
        return "educational"
    return None


def _bdtre_years(label):
    if not isinstance(label, str):
        return None
    if label.startswith("1918"):
        return (1800, 1918)
    years = [int(year) for year in re.findall(r"\d{4}", label)]
    return (years[0], years[-1]) if years else None


def _period_weights(label):
    span = _bdtre_years(label)
    if span is None:
        return {}
    start, end = span
    weights = {}
    for period, (period_start, period_end) in CATALOGUE_PERIODS.items():
        overlap = min(end, period_end) - max(start, period_start) + 1
        if overlap > 0:
            weights[period] = overlap
    total = sum(weights.values())
    return {period: years / total for period, years in weights.items()}


def _leading_floor_count(raw):
    match = re.match(r"\s*(\d+)", str(raw))
    return float(match.group(1)) if match else np.nan


def assign_urbem_archetypes(
    buildings: pd.DataFrame,
    seed: int = 0,
    max_single_house_floors: int = 2,
) -> pd.DataFrame:
    """Assign URBEM `building_type`, `building_subtype`, `catalogue_period`, and `archetype_code`."""
    rng = np.random.default_rng(seed)
    out = pd.DataFrame(index=buildings.index)
    out["building_id"] = buildings["building_id"]
    out["building_type"] = buildings["landuse_category"].map(_building_type)

    floors = buildings["floor_count_raw"].map(_leading_floor_count)
    residential = out["building_type"] == "residential"
    out["building_subtype"] = None
    out.loc[residential & (floors <= max_single_house_floors), "building_subtype"] = "single_house"
    out.loc[residential & (floors > max_single_house_floors), "building_subtype"] = "apartment_block"

    out["catalogue_period"] = None
    out["catalogue_period_method"] = None
    for label, index in buildings.groupby("construction_period", dropna=False).groups.items():
        weights = _period_weights(label)
        if not weights:
            continue
        periods = list(weights)
        if len(periods) == 1:
            out.loc[index, "catalogue_period"] = periods[0]
            out.loc[index, "catalogue_period_method"] = "bdtre_period_inside"
        else:
            out.loc[index, "catalogue_period"] = rng.choice(
                periods, size=len(index), p=list(weights.values())
            )
            out.loc[index, "catalogue_period_method"] = "bdtre_period_split_by_years"

    def _code(row):
        subtype = row["building_subtype"] if row["building_type"] == "residential" else None
        prefix = CODE_PREFIX.get((row["building_type"], subtype))
        if prefix is None or row["catalogue_period"] is None:
            return None
        return f"{prefix}_{row['catalogue_period']}_E_PIE"

    out["archetype_code"] = out.apply(_code, axis=1)
    return out
