from pathlib import Path

import geopandas as gpd
import pandas as pd


def load_building_footprints(csv_path: str | Path, building_ids) -> gpd.GeoDataFrame:
    """Footprints of some project buildings (CityGML gml:id b_<building_id>) in EPSG:32632.

    Reads an env_info_modeler building CSV (e.g. principal_buildings.csv: `building_id`,
    `lod0_footprint_4326` WKT, heights) and keeps `building_ids`, e.g. the Energy Center's
    b_42145 + b_42410 -> [42145, 42410]. Columns: building_id, ground_elevation_m, building_height_m, geometry.
    """
    wanted = {int(str(i).removeprefix("b_")) for i in building_ids}
    table = pd.read_csv(csv_path, usecols=["building_id", "lod0_footprint_4326", "ground_elevation_m", "building_height_m"])
    table = table.loc[table["building_id"].isin(wanted)]
    footprints = gpd.GeoDataFrame(
        table.drop(columns=["lod0_footprint_4326"]),
        geometry=gpd.GeoSeries.from_wkt(table["lod0_footprint_4326"]), crs="EPSG:4326",
    ).to_crs("EPSG:32632")
    missing = wanted - set(footprints["building_id"])
    if missing:
        raise KeyError(f"buildings not in {Path(csv_path).name}: {sorted(missing)}")
    return footprints.reset_index(drop=True)
