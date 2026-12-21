from datetime import date, timedelta

import geopandas as gpd
import pandas as pd
import shapely


def service_trips(feed: dict, day: date) -> pd.DataFrame:
    """Trips that run on `day`: calendar.txt weekday + date range, then calendar_dates additions / removals."""
    stamp = day.strftime("%Y%m%d")
    calendar = feed["calendar"]
    running = calendar.loc[(calendar[day.strftime("%A").lower()] == "1")
                           & (calendar["start_date"] <= stamp) & (calendar["end_date"] >= stamp), "service_id"]
    exceptions = feed.get("calendar_dates", pd.DataFrame(columns=["service_id", "date", "exception_type"]))
    on_day = exceptions.loc[exceptions["date"] == stamp]
    services = (set(running) | set(on_day.loc[on_day["exception_type"] == "1", "service_id"])) \
        - set(on_day.loc[on_day["exception_type"] == "2", "service_id"])
    return feed["trips"].loc[feed["trips"]["service_id"].isin(services)]


def reference_weekday(feed: dict, weekday: int = 1) -> date:
    """The first day of the feed that falls on `weekday` (0 = Monday; default Tuesday, a normal working day)."""
    start = pd.Timestamp(feed["feed_info"]["feed_start_date"].iloc[0]).date()
    return next(start + timedelta(k) for k in range(7) if (start + timedelta(k)).weekday() == weekday)


def select_transit_network(feed: dict, area, day: date) -> dict:
    """The part of the GTT network that touches `area` (an EPSG:32632 polygon), with its service on `day`.

    - `lines`: GTT lines with a route variant in the area (route_id, short/long name, mode, GTFS
      colour, agency, `trips_day` = trips that day).
    - `routes`: route variants = GTFS shapes in the area (shape_id, line(s), mode, main direction and
      headsign, `trips_day`, length), with the full shape (`geometry`) and its part in the area (`clipped`).
    - `stops`: stops in the area served by those lines (stop_id, code, name, lines, modes, shapes,
      `departures_day`, wheelchair boarding).
    - `trips`: the day's trips on those route variants (for the timetable positions).
    Returns them in a dict with `day` and `area`.
    """
    trips_all = feed["trips"]
    trips_day = service_trips(feed, day)
    shapes = feed["shapes"]
    in_area = shapes.loc[shapes.intersects(area)].copy()
    variant_trips = trips_all.loc[trips_all["shape_id"].isin(in_area["shape_id"])]
    route_mode = feed["routes"].set_index("route_id")["mode"]

    per_shape = variant_trips.groupby("shape_id").agg(
        route_ids=("route_id", lambda s: ",".join(sorted(set(s)))),
        direction_id=("direction_id", lambda s: s.mode().iloc[0]),
        headsign=("trip_headsign", lambda s: s.mode().iloc[0]),
        trips=("trip_id", "size"),
    )
    per_shape["trips_day"] = trips_day.groupby("shape_id").size().reindex(per_shape.index).fillna(0).astype(int)
    routes = in_area.merge(per_shape, left_on="shape_id", right_index=True)
    routes["mode"] = routes["route_ids"].str.split(",").str[0].map(route_mode)
    routes["clipped"] = shapely.intersection(routes.geometry.to_numpy(), area)
    routes = routes.reset_index(drop=True)

    line_ids = sorted({r for ids in routes["route_ids"] for r in ids.split(",")})
    lines = feed["routes"].loc[feed["routes"]["route_id"].isin(line_ids)].merge(
        feed["agency"][["agency_id", "agency_name"]], on="agency_id", how="left")
    lines["trips_day"] = trips_day.groupby("route_id").size().reindex(lines["route_id"]).fillna(0).astype(int).to_numpy()
    lines = lines.rename(columns={"route_short_name": "short_name", "route_long_name": "long_name", "route_color": "color"})
    lines = lines[["route_id", "agency_id", "agency_name", "short_name", "long_name", "mode", "route_type", "color",
                   "route_sort_order", "trips_day"]].reset_index(drop=True)

    stops = feed["stops"]
    stops = stops.loc[stops.within(area)]
    served = feed["stop_times"].loc[feed["stop_times"]["stop_id"].isin(stops["stop_id"]), ["trip_id", "stop_id"]]
    served = served.merge(trips_all[["trip_id", "route_id", "shape_id"]], on="trip_id")
    served = served.loc[served["route_id"].isin(line_ids)]
    served["mode"] = served["route_id"].map(route_mode)
    per_stop = served.groupby("stop_id").agg(
        route_ids=("route_id", lambda s: ",".join(sorted(set(s)))),
        modes=("mode", lambda s: ",".join(sorted(set(s)))),
        shape_ids=("shape_id", lambda s: ",".join(sorted(set(s)))),
    )
    per_stop["departures_day"] = served.loc[served["trip_id"].isin(trips_day["trip_id"])].groupby("stop_id").size()
    per_stop["departures_day"] = per_stop["departures_day"].fillna(0).astype(int)
    stops = stops.merge(per_stop, left_on="stop_id", right_index=True)
    stops = stops[["stop_id", "stop_code", "stop_name", "stop_desc", "wheelchair_boarding", "route_ids", "modes",
                   "shape_ids", "departures_day", "geometry"]].reset_index(drop=True)

    trips = trips_day.loc[trips_day["shape_id"].isin(routes["shape_id"])].copy()
    trips["mode"] = trips["route_id"].map(route_mode)
    return {"day": day, "area": area, "lines": lines, "routes": gpd.GeoDataFrame(routes, geometry="geometry", crs="EPSG:32632"),
            "stops": gpd.GeoDataFrame(stops, geometry="geometry", crs="EPSG:32632"), "trips": trips.reset_index(drop=True)}
