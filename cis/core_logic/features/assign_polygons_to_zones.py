import geopandas as gpd
import pandas as pd


def assign_polygons_to_zones(
    features: gpd.GeoDataFrame,
    zones: gpd.GeoDataFrame,
    zone_id_column: str = "SEZ2011",
) -> pd.DataFrame:
    """Assign each building polygon to the census section with the largest overlap (m2, EPSG:32632)."""
    metric_features = features.to_crs("EPSG:32632")
    metric_zones = zones[[zone_id_column, "geometry"]].to_crs("EPSG:32632")
    hits = gpd.sjoin(
        metric_features[["building_id", "geometry"]],
        metric_zones,
        predicate="intersects",
        how="left",
    )
    straddles = hits["building_id"].duplicated(keep=False) & hits[zone_id_column].notna()
    singles = hits.loc[~straddles, ["building_id", zone_id_column]]
    shared = hits.loc[straddles].copy()
    if len(shared):
        zone_geometry = metric_zones.set_index(zone_id_column).geometry
        shared["overlap_m2"] = shared.geometry.intersection(
            shared[zone_id_column].map(zone_geometry)
        ).area
        shared = (
            shared.sort_values(["building_id", "overlap_m2"], ascending=[True, False])
            .drop_duplicates("building_id")
        )
    assigned = pd.concat([singles, shared[["building_id", zone_id_column]]], ignore_index=True)
    return features.drop(columns=features.geometry.name).merge(assigned, on="building_id", how="left")
