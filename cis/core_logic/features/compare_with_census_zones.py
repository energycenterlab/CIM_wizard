import geopandas as gpd
import pandas as pd

from .assign_points_to_zones import assign_points_to_zones
from .assign_polygons_to_zones import assign_polygons_to_zones

NUMERIC_CENSUS_COLUMNS = [
    "P1", "PF1", "E3", "E4", "E8", "E9", "E10", "E11", "E12", "E13", "E14", "E15", "E16",
]


def _dbgt_use(category):
    if category == "residenziale":
        return "residential"
    if pd.isna(category) or category == "non conosciuto":
        return "unknown"
    return "other"


def compare_with_census_zones(
    buildings: gpd.GeoDataFrame,
    addresses: gpd.GeoDataFrame,
    census_zones: gpd.GeoDataFrame,
) -> gpd.GeoDataFrame:
    """Compare DBGT building footprints and civic addresses against ISTAT 2011 census sections."""
    use_col = "landuse_category" if "landuse_category" in buildings.columns else "categoria_uso"
    buildings_in = buildings.copy()
    buildings_in["dbgt_use"] = buildings_in[use_col].map(_dbgt_use)

    address_totals = (
        addresses.dropna(subset=["building_id"]).groupby("building_id").size().rename("n_addresses")
    )
    buildings_in = buildings_in.merge(address_totals, on="building_id", how="left")
    buildings_in["n_addresses"] = buildings_in["n_addresses"].fillna(0).astype(int)

    zones = census_zones.copy()
    zones["SEZ2011"] = zones["SEZ2011"].astype(str)
    for col in NUMERIC_CENSUS_COLUMNS:
        if col in zones.columns:
            zones[col] = pd.to_numeric(zones[col], errors="coerce")

    building_zones = assign_polygons_to_zones(buildings_in, zones)
    address_zones = assign_points_to_zones(addresses, zones)

    polygon_counts = building_zones.groupby("SEZ2011").agg(
        dbgt_polygons=("building_id", "size"),
        dbgt_residential=("dbgt_use", lambda values: int((values == "residential").sum())),
        dbgt_other=("dbgt_use", lambda values: int((values == "other").sum())),
        dbgt_unknown=("dbgt_use", lambda values: int((values == "unknown").sum())),
        dbgt_with_address=("n_addresses", lambda values: int((values > 0).sum())),
        dbgt_without_address=("n_addresses", lambda values: int((values == 0).sum())),
        addresses_on_zone_buildings=("n_addresses", "sum"),
    )
    point_counts = address_zones.groupby("SEZ2011").agg(addresses_in_zone=("address_id", "size"))

    result = zones.merge(polygon_counts, on="SEZ2011", how="left").merge(
        point_counts, on="SEZ2011", how="left"
    )
    count_cols = [
        "dbgt_polygons", "dbgt_residential", "dbgt_other", "dbgt_unknown",
        "dbgt_with_address", "dbgt_without_address", "addresses_on_zone_buildings",
        "addresses_in_zone",
    ]
    result[count_cols] = result[count_cols].fillna(0).astype(int)
    if "E3" in result.columns:
        result["residential_footprints_minus_e3"] = result["dbgt_residential"] - result["E3"]
    if "E4" in result.columns:
        result["other_footprints_minus_e4"] = result["dbgt_other"] - result["E4"]
    if "PF1" in result.columns:
        result["families_per_address"] = result["PF1"] / result["addresses_in_zone"].replace(0, pd.NA)
    if "P1" in result.columns:
        result["people_per_address"] = result["P1"] / result["addresses_in_zone"].replace(0, pd.NA)
    result["share_without_address"] = (
        result["dbgt_without_address"] / result["dbgt_polygons"].replace(0, pd.NA)
    )
    return result
