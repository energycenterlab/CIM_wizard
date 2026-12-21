import numpy as np
import pandas as pd

from ._transit import VEHICLE_POSITIONS_URL


def transit_line_dynamizers(feed: dict, network: dict, step_min: int = 10) -> list[dict]:
    """One Dynamizer per line: how many of its vehicles are in service through the day (timetable).

    Every `step_min` minutes of `network['day']` (04:00 to 02:00 next day, Torino time) it counts the
    line's trips between their first departure and last arrival. `DYN_line_<route_id>_vehicles` targets
    the line group's generic attribute `vehicles_in_service` (step series, ConstSucc), and its
    `SensorConnection` points at the GTFS-Realtime VehiclePositions feed with the GTT route id, the
    semantic link to the live data. For `write_dynamizers_citygml`.
    """
    day = pd.Timestamp(network["day"]).tz_localize("Europe/Rome")
    grid = np.arange(4 * 3600, 26 * 3600 + 1, step_min * 60)
    times = feed["stop_times"].loc[feed["stop_times"]["trip_id"].isin(network["trips"]["trip_id"])]
    span = times.groupby("trip_id").agg(first=("departure_s", "min"), last=("arrival_s", "max"))
    span = span.join(network["trips"].set_index("trip_id")["route_id"])
    dynamizers = []
    for line in network["lines"].itertuples(index=False):
        own = span.loc[span["route_id"].eq(line.route_id)]
        if own.empty:
            continue
        first, last = own["first"].to_numpy()[:, None], own["last"].to_numpy()[:, None]
        counts = ((first <= grid) & (last >= grid)).sum(axis=0)
        keep = np.r_[True, counts[1:] != counts[:-1]]
        keep[-1] = True
        points = [(day + pd.Timedelta(seconds=int(s)), int(c), "") for s, c in zip(grid[keep], counts[keep])]
        dynamizers.append({
            "gml_id": f"DYN_line_{line.route_id}_vehicles",
            "name": f"{line.mode} {line.short_name}: vehicles in service ({network['day']:%a %d %b %Y}, timetable)",
            "attribute_ref": (f"//grp:CityObjectGroup[@gml:id='line_{line.route_id}']"
                              "/gen:intAttribute[@name='vehicles_in_service']/gen:value"),
            "interpolation": "ConstSucc",
            "uom": "vehicles",
            "points": points,
            "attributes": {"observationProperty": "vehicles_in_service", "routeId": line.route_id,
                           "line": line.short_name, "mode": line.mode, "peakVehicles": int(counts.max()),
                           "tripsDay": int(len(own)), "source": "GTT GTFS timetable"},
            "sensor": {"sensorID": line.route_id, "serviceType": "GTFS-RT VehiclePositions",
                       "linkToObservation": VEHICLE_POSITIONS_URL},
        })
    return dynamizers
