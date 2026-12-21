import geopandas as gpd
import pandas as pd


def retrieve_torino_addresses(
    csv_url: str,
    longitude_column: str = "COORDINATA_X",
    latitude_column: str = "COORDINATA_Y",
) -> gpd.GeoDataFrame:
    """Torino civic-number points from the official CSV, EPSG:4326."""
    addresses = pd.read_csv(csv_url, sep=None, engine="python")
    addresses[longitude_column] = pd.to_numeric(addresses[longitude_column], errors="coerce")
    addresses[latitude_column] = pd.to_numeric(addresses[latitude_column], errors="coerce")
    addresses = addresses.dropna(subset=[longitude_column, latitude_column])
    return gpd.GeoDataFrame(
        addresses,
        geometry=gpd.points_from_xy(addresses[longitude_column], addresses[latitude_column]),
        crs="EPSG:4326",
    )
