import io
import urllib.request
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from ._transit import GTFS_URL, MODES, USER_AGENT, gtfs_seconds

TABLES = ["agency", "routes", "trips", "stops", "calendar", "calendar_dates", "feed_info", "vehicles", "vehicle_categories"]


def load_gtfs_feed(zip_path: str | Path, download: bool = False) -> dict:
    """GTT's static GTFS feed as pandas tables (all text ids), shapes and stops in EPSG:32632.

    `zip_path` is the cached `gtt_gtfs.zip` (cim-database/transit/data/gtfs_raw/); `download=True`
    fetches GTT's nightly build first (https://www.gtt.to.it/open_data/gtt_gtfs.zip, ~16 MB).
    Adds `mode` to routes (route_type 0 tram, 1 metro, 3 bus, 7 funicular), seconds after the service
    day's midnight to stop_times (`arrival_s`, `departure_s`; may pass 86,400), and builds `shapes`
    (GeoDataFrame: shape_id, length_m, geometry LineString) from shapes.txt. `stops` is a GeoDataFrame.
    Returns {table name: DataFrame}. GTT data is for non-commercial use, with attribution.
    """
    path = Path(zip_path)
    if download or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(GTFS_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            path.write_bytes(response.read())

    feed = {}
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        read = lambda name, **kw: pd.read_csv(io.BytesIO(archive.read(f"{name}.txt")), dtype=str, keep_default_na=False, **kw)
        for table in TABLES:
            if f"{table}.txt" in names:
                feed[table] = read(table)
        times = read("stop_times", usecols=["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"])
        shape_points = pd.read_csv(io.BytesIO(archive.read("shapes.txt")),
                                   dtype={"shape_id": str, "shape_pt_lat": float, "shape_pt_lon": float, "shape_pt_sequence": int})

    routes = feed["routes"]
    routes["mode"] = routes["route_type"].astype(int).map(MODES).fillna("other")
    times["stop_sequence"] = times["stop_sequence"].astype(int)
    unique_times = pd.unique(pd.concat([times["arrival_time"], times["departure_time"]]))
    seconds = {t: gtfs_seconds(t) for t in unique_times}
    times["arrival_s"] = times.pop("arrival_time").map(seconds).astype(float)
    times["departure_s"] = times.pop("departure_time").map(seconds).astype(float)
    feed["stop_times"] = times.sort_values(["trip_id", "stop_sequence"]).reset_index(drop=True)

    stops = feed["stops"]
    feed["stops"] = gpd.GeoDataFrame(
        stops, geometry=gpd.points_from_xy(stops["stop_lon"].astype(float), stops["stop_lat"].astype(float)), crs="EPSG:4326"
    ).to_crs("EPSG:32632")

    shape_points = shape_points.sort_values(["shape_id", "shape_pt_sequence"])
    xy = gpd.GeoSeries(gpd.points_from_xy(shape_points["shape_pt_lon"], shape_points["shape_pt_lat"]), crs="EPSG:4326").to_crs("EPSG:32632")
    coords = np.column_stack([xy.x, xy.y])
    ids, starts = np.unique(shape_points["shape_id"].to_numpy(), return_index=True)
    order = np.argsort(starts)
    ids, starts = ids[order], starts[order]
    ends = np.r_[starts[1:], len(coords)]
    lines = [shapely.LineString(coords[a:b]) for a, b in zip(starts, ends)]
    feed["shapes"] = gpd.GeoDataFrame({"shape_id": ids, "length_m": [line.length for line in lines]},
                                      geometry=lines, crs="EPSG:32632")
    return feed
