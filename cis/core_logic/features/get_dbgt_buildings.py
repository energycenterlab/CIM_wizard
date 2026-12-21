from typing import Any

import geopandas as gpd
import requests
from shapely.geometry import shape
from shapely.ops import unary_union

DBGT_WFS_URL = (
    "https://geomap.reteunitaria.piemonte.it/ws/siccms/"
    "coto-01/wfsg01/wfs_sicc140_edificato_dbgt"
)


def get_dbgt_buildings(
    boundary_geojson: dict[str, Any],
    principal_only: bool = True,
    timeout_seconds: int = 180,
) -> gpd.GeoDataFrame:
    """Download DBGT buildings intersecting an EPSG:4326 GeoJSON boundary."""
    kind = boundary_geojson.get("type")
    if kind == "Feature":
        boundary_geometry = shape(boundary_geojson["geometry"])
    elif kind == "FeatureCollection":
        boundary_geometry = unary_union(
            [shape(feature["geometry"]) for feature in boundary_geojson["features"]]
        )
    else:
        boundary_geometry = shape(boundary_geojson)
    boundary = gpd.GeoDataFrame(geometry=[boundary_geometry], crs="EPSG:4326")

    # DBGT expects its bounding box in EPSG:3003.
    min_x, min_y, max_x, max_y = boundary.to_crs("EPSG:3003").total_bounds
    response = requests.get(
        DBGT_WFS_URL,
        params={
            "service": "WFS",
            "version": "1.0.0",
            "request": "GetFeature",
            "typeName": "Edificato",
            "BBOX": f"{min_x},{min_y},{max_x},{max_y}",
            "outputFormat": "geojson",
        },
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    features = response.json().get("features", [])
    if not features:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    buildings = gpd.GeoDataFrame.from_features(features, crs="EPSG:3003").to_crs("EPSG:4326")
    # Keep buildings intersecting the exact boundary, not only its bbox.
    buildings = gpd.sjoin(buildings, boundary, how="inner", predicate="intersects")
    buildings = buildings.drop(columns="index_right")

    # Garages, sheds and other minor structures carry no use or height.
    if principal_only and "gruppo" in buildings.columns:
        is_minor = buildings["gruppo"].str.contains("MINORI", case=False, na=False)
        buildings = buildings[~is_minor]
    return buildings.reset_index(drop=True)
