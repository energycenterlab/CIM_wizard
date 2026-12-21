import collections
import json
from pathlib import Path

import geopandas as gpd
import shapely
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.ops import polygonize, unary_union

from ._street_lamps import why_skipped

_TO_32632 = Transformer.from_crs(4326, 32632, always_xy=True)


def load_lit_roads(
    overpass_json: str | Path,
    bbox_32632: tuple[float, float, float, float] | None = None,
) -> tuple[gpd.GeoDataFrame, shapely.Geometry, collections.Counter]:
    """OpenStreetMap ways tagged lit (not 'no') in Torino, in EPSG:32632, and the city boundary.

    Reads the Overpass answer cached by cim-database/public_lighting/place_lamps_on_lit_roads.py
    (`overpass_lit_roads_geom.json`: the municipality relation + every lit highway way with geometry;
    `--refresh` there downloads it again). Ways that get no street lamps are left out (tunnels, covered
    or indoor ways, platforms, sidewalks and crossings, construction) and counted in `skipped`.
    `bbox_32632` keeps the ways that touch the box (whole, so lamp spacing along them is unchanged).
    Returns (roads: osm_way_id, highway, road_name, width, lanes, area, geometry; boundary; skipped).
    """
    payload = json.loads(Path(overpass_json).read_text())
    relation = next(e for e in payload["elements"] if e["type"] == "relation")
    outer = []
    for member in relation["members"]:
        if member.get("type") == "way" and member.get("role") == "outer" and member.get("geometry"):
            xs, ys = _TO_32632.transform([p["lon"] for p in member["geometry"]], [p["lat"] for p in member["geometry"]])
            outer.append(LineString(zip(xs, ys)))
    boundary = unary_union(list(polygonize(unary_union(outer))))

    rows, skipped = [], collections.Counter()
    box = shapely.box(*bbox_32632) if bbox_32632 is not None else None
    for element in payload["elements"]:
        if element["type"] != "way" or len(element.get("geometry", [])) < 2:
            continue
        tags = element.get("tags", {})
        reason = why_skipped(tags)
        if reason:
            skipped[reason] += 1
            continue
        xs, ys = _TO_32632.transform([p["lon"] for p in element["geometry"]], [p["lat"] for p in element["geometry"]])
        line = LineString(zip(xs, ys))
        if line.length == 0 or (box is not None and not line.intersects(box)):
            continue
        rows.append({
            "osm_way_id": element["id"], "highway": tags["highway"], "lit": tags.get("lit"),
            "road_name": tags.get("name", ""), "width": tags.get("width"), "lanes": tags.get("lanes"),
            "area": tags.get("area") == "yes", "geometry": line,
        })
    roads = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:32632")
    return roads, boundary, skipped
