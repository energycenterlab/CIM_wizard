import json
from pathlib import Path

import geopandas as gpd
from pyproj import Transformer

_TO_32632 = Transformer.from_crs(4326, 32632, always_xy=True)
TAGS = ["lamp_mount", "height", "support", "lamp_type", "light:count", "ref"]


def load_osm_street_lamps(
    overpass_json: str | Path,
    bbox_32632: tuple[float, float, float, float] | None = None,
) -> gpd.GeoDataFrame:
    """The street lamps mapped in OpenStreetMap (`highway=street_lamp` nodes) as EPSG:32632 points.

    Reads the Overpass answer cached by cim-database/public_lighting/osm_street_lamps.py
    (`overpass_raw.json`, 833 lamps in the Comune di Torino on 30 Nov 2026). Keeps the tags
    that describe the lamp (`osm_lamp_mount`, `osm_height`, `osm_support`, ...).
    """
    payload = json.loads(Path(overpass_json).read_text())
    rows = []
    for element in payload.get("elements", []):
        if element.get("type") != "node":
            continue
        x, y = _TO_32632.transform(element["lon"], element["lat"])
        tags = element.get("tags", {})
        rows.append({"osm_node_id": element["id"], "x_32632": x, "y_32632": y,
                     **{f"osm_{k.replace(':', '_')}": tags.get(k) for k in TAGS}})
    lamps = gpd.GeoDataFrame(rows, geometry=gpd.points_from_xy([r["x_32632"] for r in rows],
                                                              [r["y_32632"] for r in rows]), crs="EPSG:32632")
    if bbox_32632 is not None:
        x0, y0, x1, y1 = bbox_32632
        lamps = lamps.cx[x0:x1, y0:y1]
    return lamps.reset_index(drop=True)
