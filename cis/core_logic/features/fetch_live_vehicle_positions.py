import time
import urllib.request

import geopandas as gpd
import numpy as np
import pandas as pd

from ._gtfs_realtime import decode_vehicle_positions
from ._transit import LIFT_ROUTE, USER_AGENT, VEHICLE_POSITIONS_URL
from .drape_transit_network import surface_z

SNAP_M = 50.0


def fetch_live_vehicle_positions(feed: dict, network: dict, mesh=None, dtm=None, url: str = VEHICLE_POSITIONS_URL,
                                 area_only: bool = True) -> gpd.GeoDataFrame:
    """One snapshot of GTT's live GPS positions (GTFS-Realtime VehiclePositions), joined to the static feed.

    One request over https (GTT answers no plain http; no key needed; poll at most every 10 s).
    Fixes at 0,0 are dropped. Each fix is joined to its trip (line, mode, headsign, shape) and, when it is
    within 50 m of the trip's shape, moved onto it (`snapped`). The metro sends no GPS (driverless), so it
    never appears here: use `scheduled_vehicle_positions` for it. Height from the relief + 0.35 m when
    `mesh` is given. Columns: vehicle_id, label, trip_id, route_id, short_name, mode, headsign, shape_id,
    fix_age_s, snapped, snap_m, x, y, z, heading_deg, source = 'gps', geometry.
    GTT data: non-commercial use, with attribution.
    """
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(2):   # a TLS handshake to GTT now and then times out once
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = response.read()
            break
        except OSError:
            if attempt:
                raise
    header_ts, fixes = decode_vehicle_positions(payload)
    rows = [vars(f) for f in fixes if f.lat and f.lon and abs(f.lat) > 1 and abs(f.lon) > 1]
    vehicles = pd.DataFrame(rows)
    if vehicles.empty:
        return gpd.GeoDataFrame(vehicles, geometry=[], crs="EPSG:32632")
    vehicles = gpd.GeoDataFrame(vehicles, geometry=gpd.points_from_xy(vehicles["lon"], vehicles["lat"]), crs="EPSG:4326").to_crs("EPSG:32632")
    trips = feed["trips"].set_index("trip_id")
    routes = feed["routes"].set_index("route_id")
    vehicles["shape_id"] = vehicles["trip_id"].map(trips["shape_id"])
    vehicles["headsign"] = vehicles["trip_id"].map(trips["trip_headsign"])
    vehicles["route_id"] = vehicles["trip_id"].map(trips["route_id"]).fillna(vehicles["route_id"])
    vehicles["short_name"] = vehicles["route_id"].map(routes["route_short_name"])
    vehicles["mode"] = vehicles["route_id"].map(routes["mode"])
    vehicles["fix_age_s"] = (header_ts or time.time()) - vehicles["timestamp"].astype(float)

    shapes = feed["shapes"].set_index("shape_id").geometry
    snapped, snap_m, points = [], [], []
    for point, shape_id in zip(vehicles.geometry, vehicles["shape_id"]):
        shape = shapes.get(shape_id) if isinstance(shape_id, str) else None
        if shape is not None and shape.distance(point) <= SNAP_M:
            points.append(shape.interpolate(shape.project(point)))
            snapped.append(True)
            snap_m.append(round(shape.distance(point), 1))
        else:
            points.append(point)
            snapped.append(False)
            snap_m.append(np.nan)
    vehicles = vehicles.set_geometry(gpd.GeoSeries(points, crs="EPSG:32632"))
    vehicles["snapped"], vehicles["snap_m"] = snapped, snap_m
    vehicles["x"], vehicles["y"] = vehicles.geometry.x, vehicles.geometry.y
    vehicles["heading_deg"] = vehicles["bearing"]
    vehicles["source"] = "gps"
    if area_only:
        vehicles = vehicles.loc[vehicles.within(network["area"])].reset_index(drop=True)
    vehicles["z"] = surface_z(mesh, dtm, vehicles["x"], vehicles["y"]) + LIFT_ROUTE if mesh is not None else np.nan
    columns = ["vehicle_id", "label", "trip_id", "route_id", "short_name", "mode", "headsign", "shape_id", "fix_age_s",
               "snapped", "snap_m", "x", "y", "z", "heading_deg", "source", "geometry"]
    return vehicles[columns]
