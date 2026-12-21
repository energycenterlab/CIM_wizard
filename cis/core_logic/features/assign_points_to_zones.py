import geopandas as gpd
import pandas as pd


def assign_points_to_zones(
    points: gpd.GeoDataFrame,
    zones: gpd.GeoDataFrame,
    zone_id_column: str = "SEZ2011",
) -> pd.DataFrame:
    """Assign each address point to the census section that contains it (EPSG:32632)."""
    hits = gpd.sjoin(
        points.to_crs("EPSG:32632")[["address_id", "geometry"]],
        zones[[zone_id_column, "geometry"]].to_crs("EPSG:32632"),
        predicate="intersects",
        how="left",
    )
    hits = hits.sort_values(zone_id_column).drop_duplicates("address_id")
    return points.drop(columns=points.geometry.name).merge(
        hits[["address_id", zone_id_column]], on="address_id", how="left"
    )
