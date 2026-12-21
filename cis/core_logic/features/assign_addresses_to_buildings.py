import geopandas as gpd


def assign_addresses_to_buildings(
    buildings: gpd.GeoDataFrame,
    addresses: gpd.GeoDataFrame,
    street_column: str = "VIA",
    number_column: str = "CIVICO",
    maximum_distance_m: float = 30,
) -> gpd.GeoDataFrame:
    """Add `addresses` (list of 'street number') and `number_of_addresses` per building.

    Each address point goes to its nearest footprint within maximum_distance_m.
    `buildings` must already carry `building_id`.
    """
    footprints = gpd.GeoDataFrame(
        {"building_id": buildings["building_id"].to_numpy()},
        geometry=buildings.geometry.to_crs("EPSG:32632").to_numpy(),
        crs="EPSG:32632",
    )
    points = addresses.to_crs("EPSG:32632").reset_index(drop=True)
    points["address_id"] = points.index

    matched = gpd.sjoin_nearest(
        points,
        footprints,
        how="inner",
        max_distance=maximum_distance_m,
        distance_col="distance_to_building_m",
    )
    # One address equally close to two buildings keeps the first.
    matched = matched.sort_values(["address_id", "distance_to_building_m"])
    matched = matched.drop_duplicates(subset="address_id", keep="first")
    matched["full_address"] = (
        matched[street_column].fillna("").astype(str).str.strip()
        + " "
        + matched[number_column].fillna("").astype(str).str.strip()
    ).str.strip()
    matched = matched[matched["full_address"] != ""]

    per_building = (
        matched.groupby("building_id")["full_address"]
        .agg(lambda values: list(dict.fromkeys(values)))
        .rename("addresses")
    )
    result = buildings.merge(per_building, on="building_id", how="left")
    result["addresses"] = result["addresses"].apply(lambda value: value if isinstance(value, list) else [])
    result["number_of_addresses"] = result["addresses"].map(len)
    return result
