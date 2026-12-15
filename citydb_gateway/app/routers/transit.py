"""GTT public transport: live trams and buses from the GTFS-Realtime feed, snapped to their routes,
and the 3D paths (GTFS shapes with heights) that the viewer moves them along."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import Connection

from app.api_docs import errors
from app.db import get_conn
from app.selection import parse_bbox
from app.transit import gtfsrt
from app.transit.live import ATTRIBUTION, LICENCE, METRO_NOTE, MODELS, MODES, get_store, iso
from app.transit.shapes import SNAP_MAX

router = APIRouter(tags=["transit"])

EXAMPLE_SHAPE = "4UAs04AL05"     # tram 4 towards Lepanto (GTFS 20261201)
EXAMPLE_TORINO_BBOX = "7.57,45.00,7.78,45.14"
MAX_SHAPES = 100


def _modes(raw: str | None) -> set[str] | None:
    if raw is None or not raw.strip():
        return None
    modes = {m.strip().lower() for m in raw.split(",") if m.strip()}
    unknown = modes - set(MODES)
    if unknown:
        raise HTTPException(400, detail=f"Unknown mode(s) {sorted(unknown)}; use {', '.join(MODES)}")
    return modes


@router.get("/transit/vehicles/live", summary="Trams and buses now (GTT GPS, snapped to their routes)",
            responses=errors(400, 502))
def get_live_vehicles(
    request: Request,
    response: Response,
    mode: str | None = Query(None, description="Comma list of tram, bus, metro, funicular; default all",
                             examples=["tram,bus"]),
    bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat in EPSG:4326 (snapped position)",
                             examples=[EXAMPLE_TORINO_BBOX]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Every vehicle in GTT's GTFS-Realtime VehiclePositions feed, at most 10 s old on the server
    (GTT is polled at most every 10 s for all clients), joined with the static GTFS in `cim_transit`
    (trip, line, headsign, shape) and the fleet (`vehicles.txt` + `vehicle_categories.txt`).

    - **Snapping:** each GPS fix is moved to the nearest point of its trip's shape when it lies
      within 50 m (GPS sits a median 4 m off). Where the shape passes twice (loops, two-way
      streets), the pass that agrees with the GPS bearing wins. `dist_m` is the distance along the
      shape; `heading` is the shape's direction there. A fix without a trip is matched to the
      nearest shape of its route (`shape_guessed`). Unsnapped fixes keep the GPS position.
    - **Height `h`** (same z as the 3DCityDB objects): from the draped route curve
      `route_<shape_id>` (`h_source` = `route`); outside the Comune, where the curves are clipped,
      the curve's height carried along the shape (`extended`); otherwise the nearest route curve
      (`shape_nearest`, `nearest_route`).
    - **Dropped:** fixes at 0,0, more than ~5 km outside the GTT network, more than 5 km from
      their trip's shape (GPS errors), or older than 15 minutes; `dropped` counts them.
    - **Metro line 1** sends no GPS (driverless VAL), so it never appears here.
    - `fleet.model` names the generic 3D prototype for the vehicle's length
      (`/data/torino_transit/vehicles/<model>.glb` on the web map).

    Data: GTT S.p.A. open data, non-commercial use only, with attribution."""
    modes = _modes(mode)
    box = parse_bbox(bbox)
    store = get_store(request.app)
    try:
        snap = store.live(conn)
    except gtfsrt.FeedError as error:
        raise HTTPException(502, detail=str(error)) from error
    now = time.time()
    vehicles = []
    for v in snap.vehicles:
        if modes is not None and v["mode"] not in modes:
            continue
        if box is not None and not (box[0] <= v["lon"] <= box[2] and box[1] <= v["lat"] <= box[3]):
            continue
        vehicles.append({**v, "age_s": None if v["fix_epoch"] is None else max(0, round(now - v["fix_epoch"]))})
    counts: dict[str, int] = {}
    for v in vehicles:
        counts[v["mode"]] = counts.get(v["mode"], 0) + 1
    response.headers["Cache-Control"] = "no-store"
    return {
        "server_time": iso(now),
        "server_epoch": round(now, 3),
        "feed": {
            "url": gtfsrt.VP_URL,
            "header_time": iso(snap.header_ts),
            "fetched_at": iso(snap.fetched_at),
            "fetched_age_s": round(now - snap.fetched_at, 1),
            "poll_interval_s": gtfsrt.MIN_INTERVAL_S,
            "stale": snap.stale,
            "error": snap.error,
            "vehicles_in_feed": len(snap.vehicles) + sum(snap.dropped.values()),
        },
        "count": len(vehicles),
        "counts": counts,
        "snapped": sum(v["snapped"] for v in vehicles),
        "snap_max_m": SNAP_MAX,
        "dropped": snap.dropped,
        "models": MODELS,
        "metro": METRO_NOTE,
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
        "vehicles": vehicles,
    }


@router.get("/transit/shapes", summary="Route paths in 3D (GTFS shapes with heights)", responses=errors(400, 404))
def get_shapes(
    request: Request,
    response: Response,
    shape_id: list[str] = Query(..., description=f"GTFS shape_id; repeat it or give a comma list (up to {MAX_SHAPES})",
                                examples=[EXAMPLE_SHAPE]),
    tol: float = Query(0.25, ge=0.0, le=5.0, description="Simplification tolerance in metres (3D Douglas-Peucker)"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The path a vehicle moves along: the GTFS shape, densified to 10 m, with the height of the
    draped route curve `route_<shape_id>` in 3DCityDB (extended along the shape outside the Comune),
    then simplified to `tol`. `coords` is flat `[lon, lat, h, ...]`; `d[i]` is the distance along
    the shape at vertex i, in the same metres as `dist_m` of /transit/vehicles/live, so a viewer
    can interpolate a vehicle between two fixes along the road. `h_source_m` says how many metres
    of the shape have each height source."""
    ids = [s.strip() for raw in shape_id for s in raw.split(",") if s.strip()]
    if not ids:
        raise HTTPException(400, detail="shape_id is empty")
    if len(set(ids)) > MAX_SHAPES:
        raise HTTPException(400, detail=f"At most {MAX_SHAPES} shapes per request")
    shapes = get_store(request.app).get_shapes(conn, ids)
    if not shapes:
        raise HTTPException(404, detail=f"No GTFS shape {ids[0]!r}" if len(ids) == 1 else "None of these GTFS shapes exist")
    response.headers["Cache-Control"] = "public, max-age=3600"
    return {
        "count": len(shapes),
        "missing": sorted(set(ids) - set(shapes)),
        "attribution": ATTRIBUTION,
        "shapes": [shapes[s].for_client(tol) for s in sorted(shapes)],
    }
