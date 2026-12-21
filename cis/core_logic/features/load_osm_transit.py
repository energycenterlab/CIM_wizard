import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import LineString

_TO_32632 = Transformer.from_crs(4326, 32632, always_xy=True)


def _line(element) -> LineString:
    x, y = _TO_32632.transform([p["lon"] for p in element["geometry"]], [p["lat"] for p in element["geometry"]])
    return LineString(zip(x, y))


def load_osm_transit(overpass_json: str | Path, area, metro_line=None, metro_stops=None) -> dict:
    """Tram tracks, metro tracks, metro entrances and stop details from OpenStreetMap, in EPSG:32632.

    Reads the Overpass answer cached by cim-database/transit/osm_transit.py (`overpass_transit.json`).
    - `tram_tracks`: `railway=tram` ways (not inspection pits), clipped to `area`.
    - `metro_tracks`: `railway=subway` ways that follow line 1 (half within 60 m of `metro_line`, so
      depot and extension tracks are left out); clipped to `area`.
    - `entrances`: `railway=subway_entrance` nodes in `area` within 300 m of a metro stop (`metro_stops`).
    - `platforms`: {GTT stop_code: shelter, bench, departures board, OSM node} from bus/tram stop nodes
      whose `ref` is the GTT stop code (decides shelter or pole for each stop).
    OSM data © OpenStreetMap contributors (ODbL).
    """
    elements = json.loads(Path(overpass_json).read_text())["elements"]
    corridor = metro_line.buffer(60.0) if metro_line is not None else None
    tram, metro, entrances, platforms = [], [], [], {}
    for e in elements:
        tags = e.get("tags", {})
        if e["type"] == "way" and tags.get("railway") == "tram" and tags.get("service") != "inspection" and e.get("geometry"):
            clipped = _line(e).intersection(area)
            for k, part in enumerate(shapely.get_parts(clipped)):
                if part.geom_type == "LineString" and part.length > 1:
                    tram.append({"osm_way_id": e["id"], "part": k, "service": tags.get("service", ""),
                                 "name": tags.get("name", ""), "gauge": tags.get("gauge", ""), "geometry": part})
        elif e["type"] == "way" and tags.get("railway") == "subway" and e.get("geometry"):
            line = _line(e)
            if corridor is not None and line.intersection(corridor).length < 0.5 * line.length:
                continue
            clipped = line.intersection(area)
            for k, part in enumerate(shapely.get_parts(clipped)):
                if part.geom_type == "LineString" and part.length > 1:
                    metro.append({"osm_way_id": e["id"], "part": k, "layer": tags.get("layer", ""), "geometry": part})
        elif e["type"] == "node" and tags.get("railway") == "subway_entrance":
            x, y = _TO_32632.transform(e["lon"], e["lat"])
            if not area.contains(shapely.Point(x, y)):
                continue
            station = ""
            if metro_stops is not None and len(metro_stops):
                distance = np.hypot(metro_stops.geometry.x - x, metro_stops.geometry.y - y)
                if distance.min() > 300:
                    continue
                station = metro_stops["stop_id"].iloc[int(np.argmin(distance))]
            entrances.append({"osm_node_id": e["id"], "name": tags.get("name", ""), "wheelchair": tags.get("wheelchair", ""),
                              "station_stop_id": station, "geometry": shapely.Point(x, y)})
        elif e["type"] == "node" and tags.get("ref") and (tags.get("public_transport") == "platform" or tags.get("highway") == "bus_stop"):
            platforms.setdefault(tags["ref"], {"osm_node_id": e["id"], "shelter": tags.get("shelter", ""),
                                               "bench": tags.get("bench", ""), "departures_board": tags.get("departures_board", "")})
    frame = lambda rows: gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:32632") if rows else \
        gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs="EPSG:32632")
    return {"tram_tracks": frame(tram), "metro_tracks": frame(metro), "entrances": frame(entrances), "platforms": platforms}
