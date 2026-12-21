import geopandas as gpd


def assign_buildings_to_addresses(
    addresses: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    maximum_distance_m: float = 30,
    clear_margin_m: float = 5,
) -> gpd.GeoDataFrame:
    """Give each civic point its nearest footprint and score the match.

    Nearest point-to-polygon join (truncated Voronoi assignment of polygonal
    sites, Okabe et al. 2000). Distance is 0 inside the footprint, otherwise the
    distance to its boundary. Candidates beyond maximum_distance_m stay unmatched.
    The civic point is the reference location (Zandbergen 2008); a numero civico
    is the external access, so it often sits a few metres outside the DBGT
    footprint (ANNCSU 2022). assignment_confidence is a local distance-and-margin
    score; the papers do not define this number.

    `buildings` must already carry `building_id`.
    """
    addresses_out = addresses.copy().reset_index(drop=True)
    addresses_out["address_id"] = addresses_out.index

    # Distances in metres.
    address_points = gpd.GeoDataFrame(
        {"address_id": addresses_out["address_id"].to_numpy()},
        geometry=addresses_out.geometry.to_crs("EPSG:32632").to_numpy(),
        crs="EPSG:32632",
    )
    footprints = gpd.GeoDataFrame(
        {"building_id": buildings["building_id"].to_numpy()},
        geometry=buildings.geometry.to_crs("EPSG:32632").to_numpy(),
        crs="EPSG:32632",
    )

    # 1. Every footprint within the search radius of an address.
    search_area = address_points.copy()
    search_area["geometry"] = address_points.geometry.buffer(maximum_distance_m)
    candidates = gpd.sjoin(search_area, footprints, how="inner", predicate="intersects")
    candidates = candidates.drop(columns="index_right")

    # 2. Distance from the civic point to each candidate footprint.
    point_of = address_points.set_index("address_id").geometry
    footprint_of = footprints.set_index("building_id").geometry
    candidates["distance_to_building_m"] = gpd.GeoSeries(
        candidates["address_id"].map(point_of), crs="EPSG:32632"
    ).distance(gpd.GeoSeries(candidates["building_id"].map(footprint_of), crs="EPSG:32632"))

    # Equal distances stay deterministic: lower building_id wins.
    candidates = candidates.sort_values(["address_id", "distance_to_building_m", "building_id"])
    candidates["candidate_rank"] = candidates.groupby("address_id").cumcount()
    nearest = candidates[candidates["candidate_rank"] == 0].copy()
    second = candidates.loc[
        candidates["candidate_rank"] == 1, ["address_id", "distance_to_building_m"]
    ].rename(columns={"distance_to_building_m": "second_distance_to_building_m"})
    nearest = nearest.merge(second, on="address_id", how="left")

    # 3. Confidence from distance and from the gap to the next footprint.
    #   inside, one footprint 1.0 | inside, two 0.5
    #   0-5 m clear 0.9 | tight 0.6 ; 5-15 m clear 0.7 | tight 0.4
    #   15 m to cap clear 0.4 | tight 0.2 ; nothing inside the cap 0.0
    gap_m = (nearest["second_distance_to_building_m"] - nearest["distance_to_building_m"]).fillna(clear_margin_m)
    clear = gap_m >= clear_margin_m
    distance = nearest["distance_to_building_m"]
    inside = distance <= 1e-6
    near = (distance > 1e-6) & (distance <= 5)
    mid = (distance > 5) & (distance <= 15)
    far = distance > 15
    nearest["assignment_confidence"] = 0.0
    nearest.loc[inside & clear, "assignment_confidence"] = 1.0
    nearest.loc[inside & ~clear, "assignment_confidence"] = 0.5
    nearest.loc[near & clear, "assignment_confidence"] = 0.9
    nearest.loc[near & ~clear, "assignment_confidence"] = 0.6
    nearest.loc[mid & clear, "assignment_confidence"] = 0.7
    nearest.loc[mid & ~clear, "assignment_confidence"] = 0.4
    nearest.loc[far & clear, "assignment_confidence"] = 0.4
    nearest.loc[far & ~clear, "assignment_confidence"] = 0.2
    nearest["assignment_method"] = "nearest_point_to_polygon"

    # 4. One row per address. Unmatched addresses stay, with confidence 0.
    result = addresses_out.merge(
        nearest[[
            "address_id", "building_id", "distance_to_building_m",
            "second_distance_to_building_m", "assignment_confidence", "assignment_method",
        ]],
        on="address_id",
        how="left",
    )
    result["assignment_confidence"] = result["assignment_confidence"].fillna(0.0)
    result["assignment_method"] = result["assignment_method"].fillna("unmatched")
    return result
