"""Dynamizer ADE endpoints: the Dynamizers of a city object, one series, value frames
(zones x times) for colouring a building's thermal zones in the 3D viewer over time, and the
appearance Dynamizers (e.g. the seasonal crown colours of the street trees)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import Connection

from app.api_docs import errors
from app.citydb.dynamizer import (
    building_series,
    read_appearance_dynamizers,
    read_object_dynamizers,
    read_series_meta,
    read_values,
    rgb_hex,
    series_span,
    value_at,
)
from app.db import get_conn

router = APIRouter(tags=["dynamizer"])

EXAMPLE_BUILDING = "bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6"  # Energy Center
EXAMPLE_ZONE = "TZ_LAB"
EXAMPLE_TREE_LINEAGE = "dyn_tree_phenology_torino"
MAX_VALUES = 500_000
_DURATION = re.compile(r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?)?$")


def _every_seconds(every: str | None) -> int | None:
    """ISO 8601 duration (PT15M, PT1H, P1D, ...) -> seconds; None = no aggregation."""
    if every is None:
        return None
    m = _DURATION.match(every.upper())
    if not m or not any(m.groupdict().values()):
        raise HTTPException(400, detail=f"every={every!r} is not an ISO 8601 duration such as PT15M, PT1H or P1D")
    seconds = int(m["d"] or 0) * 86400 + int(m["h"] or 0) * 3600 + int(m["m"] or 0) * 60
    if seconds <= 0:
        raise HTTPException(400, detail="every must be positive")
    return seconds


def _iso(seconds: int) -> str:
    d, rest = divmod(seconds, 86400)
    h, rest = divmod(rest, 3600)
    m = rest // 60
    t = "".join(f"{v}{u}" for v, u in ((h, "H"), (m, "M")) if v)
    return "P" + (f"{d}D" if d else "") + (f"T{t}" if t else "")


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _z(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/dynamizer/objects/{gmlid}", summary="Dynamizers of a city object", responses=errors(404))
def get_object_dynamizers(
    gmlid: str = Path(..., description="gml:id of the city object, e.g. a thermal zone", examples=[EXAMPLE_ZONE]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The Dynamizer ADE objects nested in one city object: which attribute each one overrides
    (`attributeRef`), for which time span, and where its values come from (`sensorConnection`)."""
    dynamizers = read_object_dynamizers(conn, gmlid)
    if dynamizers is None:
        raise HTTPException(404, detail=f"No city object with gml:id {gmlid!r}")
    return {"gmlid": gmlid, "count": len(dynamizers), "dynamizers": dynamizers}


@router.get("/dynamizer/series/{series_id}", summary="One time series", responses=errors(400, 404, 413))
def get_series(
    series_id: int = Path(..., description="cim_ts series id (= SensorConnection.sensorID)", examples=[1]),
    start: datetime | None = Query(None, alias="from", description="Exclusive start (ISO 8601; UTC if no offset). Default: first value"),
    end: datetime | None = Query(None, alias="to", description="Inclusive end. Default: start + 7 days"),
    every: str | None = Query(None, description="Mean over bins of this ISO 8601 duration (PT1H, P1D); default: raw values"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Values of one series. This is the `linkToObservation` target of the Dynamizers' SensorConnections."""
    meta = read_series_meta(conn, series_id)
    if meta is None or meta["first_ts"] is None:
        raise HTTPException(404, detail=f"No cim_ts series {series_id} with values")
    every_s = _every_seconds(every)
    step = meta["step_s"] or 0
    start = _utc(start) or (meta["first_ts"] - timedelta(seconds=step))
    end = _utc(end) or (start + timedelta(days=7))
    if end <= start:
        raise HTTPException(400, detail="to must be after from")
    if step and (end - start).total_seconds() / (every_s or step) > MAX_VALUES:
        raise HTTPException(413, detail=f"More than {MAX_VALUES} values; narrow from/to or set every")
    rows = read_values(conn, [series_id], start, end, every_s)
    return {
        "series": {k: (_z(v) if isinstance(v, datetime) else v) for k, v in meta.items()},
        "from": _z(start), "to": _z(end), "every": every,
        "times": [_z(t) for _, t, _ in rows],
        "values": [None if v is None else round(float(v), 4) for _, _, v in rows],
    }


def _pick(request: Request, conn: Connection, building: str, prop: str | None, run: str | None):
    rows = building_series(conn, building)
    if not rows:
        raise HTTPException(404, detail=f"No Dynamizers with cim_ts series under the thermal zones of {building!r}")
    options: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        options.setdefault((r["property"], r["run"]), []).append(r)
    return rows, options


@router.get("/dynamizer/frames/options", summary="What can be coloured", responses=errors(404))
def get_frame_options(
    request: Request,
    building: str = Query(..., description="gml:id of the building whose thermal zones carry Dynamizers",
                          examples=[EXAMPLE_BUILDING]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Properties and runs available for /dynamizer/frames, with unit, zone count, step and time span."""
    _, options = _pick(request, conn, building, None, None)
    out = []
    for (prop, run), rs in sorted(options.items()):
        span = _span(request, conn, building, prop, run, [r["series_id"] for r in rs])
        out.append({
            "property": prop, "run": run, "uom": rs[0]["uom"], "zones": len(rs),
            "step": _iso(rs[0]["step_s"]) if rs[0]["step_s"] else None, "ts_meaning": rs[0]["ts_meaning"],
            "first": _z(span["first_ts"]), "last": _z(span["last_ts"]),
            "min": span["vmin"], "max": span["vmax"],
        })
    return {"building": building, "options": out}


def _span(request: Request, conn: Connection, building: str, prop: str, run: str, ids: list[int]) -> dict[str, Any]:
    """first/last time and min/max value of a property over the whole run, cached per process
    (a full scan of the zones' series, used for a stable colour legend)."""
    cache: dict[tuple[str, str, str], dict[str, Any]] | None = getattr(request.app.state, "dyn_span_cache", None)
    if cache is None:
        cache = {}
        request.app.state.dyn_span_cache = cache
    key = (building, prop, run)
    if key not in cache:
        cache[key] = series_span(conn, ids)
    return cache[key]


@router.get("/dynamizer/frames", summary="Zone values over time (for the 3D viewer)", responses=errors(400, 404, 413))
def get_frames(
    request: Request,
    building: str = Query(..., description="gml:id of the building whose thermal zones carry Dynamizers",
                          examples=[EXAMPLE_BUILDING]),
    prop: str = Query("air_temperature", alias="property", description="cim_ts property, see /dynamizer/frames/options"),
    run: str | None = Query(None, description="Run id; required when the property has several runs"),
    start: datetime | None = Query(None, alias="from", description="Exclusive start (ISO 8601; UTC if no offset). Default: start of the run"),
    end: datetime | None = Query(None, alias="to", description="Inclusive end. Default: from + 7 days"),
    every: str | None = Query(None, description="Mean over bins of this ISO 8601 duration (PT1H, P1D); default: the series step"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """A zones x times matrix of one property for a building's thermal zones, resolved through
    their Dynamizers (zone -> Dynamizer -> SensorConnection -> cim_ts). `values[i][k]` is zone
    `zones[i]` at `times[k]`; each time is the end of its interval. `run_range` is the min/max
    over the whole run, for a colour legend that does not change while the clock moves."""
    _, options = _pick(request, conn, building, prop, run)
    runs = sorted({r for (p, r) in options if p == prop})
    if not runs:
        raise HTTPException(404, detail=f"No property {prop!r} for {building!r}; available: "
                                        f"{sorted({p for p, _ in options})}")
    if run is None:
        if len(runs) > 1:
            raise HTTPException(400, detail=f"Property {prop!r} has several runs {runs}; set run")
        run = runs[0]
    if (prop, run) not in options:
        raise HTTPException(404, detail=f"No run {run!r} for {prop!r}; available: {runs}")
    chosen = options[(prop, run)]
    ids = [r["series_id"] for r in chosen]
    span = _span(request, conn, building, prop, run, ids)

    step = chosen[0]["step_s"] or 900
    every_s = _every_seconds(every)
    if every_s is not None and every_s % step:
        raise HTTPException(400, detail=f"every must be a multiple of the series step ({_iso(step)})")
    if every_s == step:
        every_s = None
    start = _utc(start) or (span["first_ts"] - timedelta(seconds=step))
    end = _utc(end) or (start + timedelta(days=7))
    if end <= start:
        raise HTTPException(400, detail="to must be after from")
    n_times = int((end - start).total_seconds() // (every_s or step)) + 1
    if n_times * len(ids) > MAX_VALUES:
        raise HTTPException(413, detail=f"{len(ids)} zones x {n_times} times exceeds {MAX_VALUES} values; "
                                        "narrow from/to or set every")

    rows = read_values(conn, ids, start, end, every_s)
    times = sorted({t for _, t, _ in rows})
    col = {t: k for k, t in enumerate(times)}
    row_of = {sid: i for i, sid in enumerate(ids)}
    values: list[list[float | None]] = [[None] * len(times) for _ in ids]
    for sid, t, v in rows:
        values[row_of[sid]][col[t]] = None if v is None else round(float(v), 3)
    flat = [v for line in values for v in line if v is not None]
    return {
        "building": building, "property": prop, "run": run, "uom": chosen[0]["uom"],
        "ts_meaning": chosen[0]["ts_meaning"], "step": _iso(step), "every": _iso(every_s or step),
        "from": _z(start), "to": _z(end),
        "zones": [r["zone"] for r in chosen],
        "series_ids": ids,
        "times": [_z(t) for t in times],
        "values": values,
        "window_range": [min(flat), max(flat)] if flat else None,
        "run_range": [span["vmin"], span["vmax"]],
        "run_span": [_z(span["first_ts"]), _z(span["last_ts"])],
        "resolved_via": "thermal zone -> dym_dynamizer -> dym_sensorconnection -> cim_ts",
    }


@router.get("/dynamizer/appearance", summary="Appearance Dynamizers (e.g. seasonal tree colours)",
            responses=errors(400))
def get_appearance_dynamizers(
    lineage: str | None = Query(None, description="Only Dynamizers with this lineage",
                                examples=[EXAMPLE_TREE_LINEAGE]),
    at: datetime | None = Query(None, description="Also give each value at this time (ISO 8601; UTC if no "
                                                  "offset). A series with attribute cycle=P1Y repeats every year.",
                                examples=["2025-10-28T12:00:00+01:00"]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Dynamizers that override an appearance attribute over time, such as the `diffuseColor` of
    an X3DMaterial, with their inline time series (`dynamicData`, a TimeseriesML TVP document in
    the database) parsed into points. The street trees have one per crown colour class: each
    tree's crown uses its class material (tree attribute `crown_colour_class`), so the class
    Dynamizer recolours all of its trees. The window lights (lineage `dyn_window_lights_torino`)
    have one per light class, a step series (interpolation `ConstSucc`) of day / lit / dark.
    With `at`, `valueAt` holds the value at that time (and `hex` for colours): linearly
    interpolated with the phase (`comment`) of the nearer keyframe, or for a step series the
    value and comment of the last point at or before `at`."""
    rows = read_appearance_dynamizers(conn, lineage)
    when = _utc(at)
    for d in rows:
        for p in d["dynamicData"].get("points", []):
            p["hex"] = rgb_hex(p["value"])
        if when is not None and d["dynamicData"].get("points"):
            cycle = 1 if d["attributes"].get("cycle") == "P1Y" else None
            v = value_at(d["dynamicData"], when, cycle)
            if v is not None:
                v["hex"] = rgb_hex(v["value"])
            d["valueAt"] = v
    return {"lineage": lineage, "at": _z(when) if when else None, "count": len(rows), "dynamizers": rows}
