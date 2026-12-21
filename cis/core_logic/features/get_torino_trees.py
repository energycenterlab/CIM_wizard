import json
from typing import Any

import geopandas as gpd
import requests
from shapely.geometry import shape
from shapely.ops import unary_union

ALBERATE_WFS_URL = (
    "https://geomap.reteunitaria.piemonte.it/ws/siccms/"
    "coto-01/wfsg01/wfs_sicc11_alberate"
)


def get_torino_trees(
    boundary_geojson: dict[str, Any],
    timeout_seconds: int = 180,
) -> gpd.GeoDataFrame:
    """Download Torino street/park trees (`AlberatePt`) intersecting an EPSG:4326 GeoJSON boundary."""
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
    min_x, min_y, max_x, max_y = boundary.to_crs("EPSG:3003").total_bounds

    response = requests.get(
        ALBERATE_WFS_URL,
        params={
            "service": "WFS",
            "version": "1.0.0",
            "request": "GetFeature",
            "typeName": "AlberatePt",
            "BBOX": f"{min_x},{min_y},{max_x},{max_y}",
            "outputFormat": "geojson",
        },
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    payload = json.loads(response.content.decode("utf-8"))
    features = payload.get("features", [])
    if not features:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

    trees = gpd.GeoDataFrame.from_features(features, crs="EPSG:3003").to_crs("EPSG:4326")
    trees = gpd.sjoin(trees, boundary, how="inner", predicate="intersects").drop(columns="index_right")
    return trees.reset_index(drop=True)
