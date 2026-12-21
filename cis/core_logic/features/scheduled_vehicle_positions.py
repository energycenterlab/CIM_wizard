import math

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.ops import substring

from ._transit import LIFT_ROUTE, METRO_DEPTH, VEHICLE_LENGTH_M
from .drape_transit_network import surface_z


def _stop_distances(shape, stop_points) -> np.ndarray:
    """Distance of each stop along the shape, never going back (loops and both-ways streets project right)."""
    out, done = [], 0.0
    for point in stop_points:
        rest = substring(shape, done, shape.length) if done < shape.length else shape
        d = done + rest.project(point) if done < shape.length else shape.length
        out.append(d)
        done = d
    return np.array(out)


def scheduled_vehicle_positions(feed: dict, network: dict, when: pd.Timestamp, mesh=None, dtm=None,
                                area_only: bool = True) -> gpd.GeoDataFrame:
    """Where every bus, tram and metro train of the network is at `when`, according to the timetable.

    For each of the day's trips running at that moment (between its first departure and last
    arrival; times are seconds after the service day's midnight, Europe/Rome), the vehicle is between
    two stops: it waits at a stop between arrival and departure, and moves along the GTFS shape between
    stops at constant speed. Stops are placed on the shape by projection (GTT leaves
    `shape_dist_traveled` empty). Height from the relief (+0.35 m; metro at relief - 18 m) when `mesh` is
    given. `when` must fall on `network['day']` (Torino clock time). The metro has no GPS, so this
    timetable is its only source; for trams and buses it fills the gaps of the live feed.
    Columns: trip_id, route_id, short_name, mode, headsign, shape_id, dist_m, x, y, z, heading_deg
    (clockwise from north), length_m, source = 'schedule', geometry.
    """
    moment = pd.Timestamp(when)
    moment = moment.tz_localize("Europe/Rome") if moment.tzinfo is None else moment.tz_convert("Europe/Rome")
    if moment.date() != network["day"]:
        raise ValueError(f"`when` must be on the network's day {network['day']}, got {moment.date()}")
    seconds = moment.hour * 3600 + moment.minute * 60 + moment.second

    trips = network["trips"]
    times = feed["stop_times"].loc[feed["stop_times"]["trip_id"].isin(trips["trip_id"])]
    span = times.groupby("trip_id").agg(first=("departure_s", "min"), last=("arrival_s", "max"))
    running = span.index[(span["first"] <= seconds) & (span["last"] >= seconds)]
    times = times.loc[times["trip_id"].isin(running)]
    shapes = network["routes"].set_index("shape_id").geometry
    stop_xy = feed["stops"].set_index("stop_id").geometry
    lines = network["lines"].set_index("route_id")
    trip_info = trips.set_index("trip_id")

    cache, rows = {}, []
    for trip_id, stops in times.groupby("trip_id", sort=False):
        info = trip_info.loc[trip_id]
        shape = shapes.get(info["shape_id"])
        if shape is None:
            continue
        pattern = (info["shape_id"], tuple(stops["stop_id"]))
        if pattern not in cache:
            cache[pattern] = _stop_distances(shape, stop_xy.reindex(stops["stop_id"]).to_numpy())
        dist = cache[pattern]
        arrive, depart = stops["arrival_s"].to_numpy(), stops["departure_s"].to_numpy()
        k = int(np.searchsorted(arrive, seconds, side="right")) - 1     # last stop reached
        if k < 0:
            continue
        if seconds <= depart[k] or k == len(dist) - 1:
            d = dist[k]
        else:
            share = (seconds - depart[k]) / max(arrive[k + 1] - depart[k], 1.0)
            d = dist[k] + (dist[k + 1] - dist[k]) * share
        point = shape.interpolate(d)
        a, b = shape.interpolate(max(d - 5, 0)), shape.interpolate(min(d + 5, shape.length))
        heading = math.degrees(math.atan2(b.x - a.x, b.y - a.y)) % 360
        mode = info["mode"]
        rows.append({"trip_id": trip_id, "route_id": info["route_id"], "short_name": lines.loc[info["route_id"], "short_name"],
                     "mode": mode, "headsign": info["trip_headsign"], "shape_id": info["shape_id"], "dist_m": round(d, 1),
                     "x": point.x, "y": point.y, "heading_deg": round(heading, 1),
                     "length_m": VEHICLE_LENGTH_M.get(mode, 12.0), "source": "schedule"})
    vehicles = pd.DataFrame(rows)
    if vehicles.empty:
        return gpd.GeoDataFrame(vehicles, geometry=[], crs="EPSG:32632")
    vehicles = gpd.GeoDataFrame(vehicles, geometry=gpd.points_from_xy(vehicles["x"], vehicles["y"]), crs="EPSG:32632")
    if area_only:
        vehicles = vehicles.loc[vehicles.within(network["area"])].reset_index(drop=True)
    offset = np.where(vehicles["mode"].eq("metro"), -METRO_DEPTH, LIFT_ROUTE)
    vehicles["z"] = surface_z(mesh, dtm, vehicles["x"], vehicles["y"]) + offset if mesh is not None else np.nan
    return vehicles
