import math

import numpy as np
import pandas as pd
import shapely

from ._transit import LIFT_ROUTE, LIFT_TRACK, METRO_DEPTH, STEP_M, STOP_LIFT, TRACK_WIDTH
from .load_dtm import sample_dtm


def surface_z(mesh, dtm, x, y) -> np.ndarray:
    """Height of the relief surface (the terrain-mesh triangle planes; the DTM outside the mesh)."""
    x, y = np.atleast_1d(np.asarray(x, dtype=float)), np.atleast_1d(np.asarray(y, dtype=float))
    z = np.full(len(x), np.nan)
    index, triangle = mesh.tree.query(shapely.points(x, y), predicate="intersects")
    first = pd.Series(triangle, index=index).groupby(level=0).first()
    hit, t = first.index.to_numpy(), first.to_numpy()
    z[hit] = mesh.a[t] * x[hit] + mesh.b[t] * y[hit] + mesh.c[t]
    missing = ~np.isfinite(z)
    if missing.any() and dtm is not None:
        z[missing] = sample_dtm(dtm, x[missing], y[missing])
    return z


def _densify(line, step: float = STEP_M) -> np.ndarray:
    n = max(int(math.ceil(line.length / step)), 1)
    return np.array([line.interpolate(d).coords[0][:2] for d in np.linspace(0, line.length, n + 1)])


def _draped(geometry, mesh, dtm, offset: float) -> list[np.ndarray]:
    parts = []
    for part in shapely.get_parts(geometry):
        if part.geom_type != "LineString" or part.length < 0.5:
            continue
        xy = _densify(part)
        parts.append(np.column_stack([xy, surface_z(mesh, dtm, xy[:, 0], xy[:, 1]) + offset]))
    return parts


def _facing_road(point, lines, tree) -> float | None:
    """Rotation (deg) that turns a prototype's -y side (where the road is) towards the nearest route."""
    if not len(lines):
        return None
    line = lines[tree.nearest(point)]
    foot = line.interpolate(line.project(point))
    vx, vy = foot.x - point.x, foot.y - point.y
    if math.hypot(vx, vy) < 0.3:   # on the line: face across it
        a, b = line.interpolate(max(line.project(point) - 3, 0)), line.interpolate(min(line.project(point) + 3, line.length))
        vx, vy = b.y - a.y, -(b.x - a.x)
    return math.degrees(math.atan2(vx, -vy))


def drape_transit_network(network: dict, osm: dict, mesh, dtm=None) -> dict:
    """Give the transit network its heights on the relief (the same surface as the relief and road layers).

    - route curves (`routes.curve_3d`, the part in the area, 10 m vertices): relief + 0.35 m, just above
      the roads (+0.30 m); the metro's at rail level, relief - 18 m (assumed depth);
    - stops: on the road surface (+0.30 m), turned to face their nearest route (`azimuth_deg`), with a
      shelter where OSM says `shelter=yes` for the stop's code, else a pole (`prototype`, `shelter_source`);
      metro stops become station halls at rail level along the track;
    - tram tracks: centre line at relief + 0.32 m and a 1.6 m track-bed strip of quads (`bed_quads`);
    - metro tracks at rail level; metro entrances on the ground.
    Returns a new dict with the same keys plus `stations`, `tram_tracks`, `metro_tracks`, `entrances`.
    """
    out = dict(network)
    routes = network["routes"].copy()
    routes["curve_3d"] = [
        _draped(g, mesh, dtm, -METRO_DEPTH if mode == "metro" else LIFT_ROUTE)
        for g, mode in zip(routes["clipped"], routes["mode"])
    ]
    out["routes"] = routes

    street = routes.loc[routes["mode"] != "metro"]
    lines = street["clipped"].to_numpy()
    tree = shapely.STRtree(lines) if len(lines) else None
    stops = network["stops"].copy()
    is_metro = stops["modes"].eq("metro")
    stops["ground_z"] = surface_z(mesh, dtm, stops.geometry.x, stops.geometry.y) + STOP_LIFT
    stops["azimuth_deg"] = [_facing_road(p, lines, tree) for p in stops.geometry]
    shelter = stops["stop_code"].map(lambda code: osm["platforms"].get(code, {}).get("shelter", ""))
    stops["prototype"] = np.where(shelter.eq("yes"), "proto_stop_shelter", "proto_stop_pole")
    stops["shelter_source"] = np.where(shelter.isin(["yes", "no"]), "osm", "assumed")
    out["stops"] = stops.loc[~is_metro].reset_index(drop=True)

    metro_shapes = routes.loc[routes["mode"] == "metro", "geometry"]
    stations = stops.loc[is_metro].copy()
    if len(stations) and len(metro_shapes):
        track = metro_shapes.iloc[0]
        heading = []
        for p in stations.geometry:
            d = track.project(p)
            a, b = track.interpolate(max(d - 5, 0)), track.interpolate(min(d + 5, track.length))
            heading.append(math.degrees(math.atan2(b.y - a.y, b.x - a.x)))
        stations["rotation_deg"] = heading
        stations["rail_z"] = stations["ground_z"] - STOP_LIFT - METRO_DEPTH
    out["stations"] = stations.reset_index(drop=True)

    tram = osm["tram_tracks"].copy()
    centre, beds = [], []
    for line in tram.geometry:
        xy = _densify(line)
        z = surface_z(mesh, dtm, xy[:, 0], xy[:, 1]) + LIFT_TRACK
        centre.append(np.column_stack([xy, z]))
        direction = np.diff(xy, axis=0)
        normal = np.column_stack([-direction[:, 1], direction[:, 0]]) / np.linalg.norm(direction, axis=1, keepdims=True)
        half = TRACK_WIDTH / 2
        quads = []
        for k in range(len(direction)):
            a, b, n = xy[k], xy[k + 1], normal[k] * half
            corners = np.array([a - n, b - n, b + n, a + n])   # counter-clockwise from above: faces up
            quads.append(np.column_stack([corners, surface_z(mesh, dtm, corners[:, 0], corners[:, 1]) + LIFT_TRACK]))
        beds.append(quads)
    tram["centre_3d"] = centre
    tram["bed_quads"] = beds
    out["tram_tracks"] = tram

    metro = osm["metro_tracks"].copy()
    metro["centre_3d"] = [_draped(g, mesh, dtm, -METRO_DEPTH)[0] if g.length >= 0.5 else None for g in metro.geometry]
    out["metro_tracks"] = metro.loc[metro["centre_3d"].notna()].reset_index(drop=True)

    entrances = osm["entrances"].copy()
    entrances["ground_z"] = surface_z(mesh, dtm, entrances.geometry.x, entrances.geometry.y) if len(entrances) else []
    out["entrances"] = entrances
    return out
