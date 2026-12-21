from pathlib import Path

import geopandas as gpd


def read_geojson_bbox(geojson_path: str | Path) -> dict:
    """Read a GeoJSON and return its EPSG:4326 bounding box as a GeoJSON Polygon."""
    boundary = gpd.read_file(geojson_path).to_crs("EPSG:4326")
    min_x, min_y, max_x, max_y = boundary.total_bounds
    return {
        "type": "Polygon",
        "coordinates": [[
            [min_x, min_y],
            [max_x, min_y],
            [max_x, max_y],
            [min_x, max_y],
            [min_x, min_y],
        ]],
    }
