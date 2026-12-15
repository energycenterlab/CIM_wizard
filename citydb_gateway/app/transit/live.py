"""Live GTT vehicles: the GTFS-RT VehiclePositions snapshot joined with the static GTFS and the fleet,
snapped to the trip's shape, with heights from the draped route curves.

One `TransitStore` per worker process keeps the shapes it has built and the last processed
snapshot; a snapshot is rebuilt only when a new feed has been fetched (at most every 10 s).
"""

from __future__ import annotations

import math
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection

from app.citydb import transit as db
from app.transit import gtfsrt
from app.transit.shapes import SNAP_MAX, Shape, to_local

MODES = ("tram", "bus", "metro", "funicular")
TYPE_MODE = {0: "tram", 1: "metro", 3: "bus", 7: "funicular"}
EXTENT_PAD_DEG = 0.05      # ~5 km around the GTFS stops: farther fixes are GPS errors
OFF_ROUTE_DROP_M = 5000.0  # a fix this far from its trip's shape is a GPS error, not a detour
MAX_AGE_S = 900            # fixes older than this are not shown
STATIC_TTL_S = 600         # re-read routes / extent / feed version this often

ATTRIBUTION = "Data source: GTT S.p.A. – Gruppo Torinese Trasporti (https://www.gtt.to.it)"
LICENCE = "GTT open data: non-commercial use only, with attribution"
METRO_NOTE = ("Metro line 1 sends no GPS to the GTT feed (driverless VAL); its trains will come from "
              "the timetable (phase 3).")

# Generic low-poly prototypes (cim-database/transit/transit_vehicle_models.py) and their length (m).
MODELS = {"bus_8m": 8.0, "bus_12m": 12.0, "bus_18m": 18.0,
          "tram_22m": 22.0, "tram_28m": 28.0, "tram_34m": 34.0, "metro_2car": 26.0}


def vehicle_model(mode: str | None, length_m: float | None) -> str:
    """Prototype for a vehicle, from its fleet category length. Categories with no real length
    (a 1 m test bench, 50 m placeholders) take the common size of their mode."""
    if mode == "metro":
        return "metro_2car"
    if mode in ("tram", "funicular"):
        if length_m is None or length_m < 5 or length_m > 45:
            return "tram_28m"
        return "tram_22m" if length_m <= 24 else "tram_28m" if length_m <= 31 else "tram_34m"
    if length_m is None or length_m < 4 or length_m > 25:
        return "bus_12m"
    return "bus_8m" if length_m <= 9.5 else "bus_12m" if length_m <= 14.5 else "bus_18m"


def iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Snapshot:
    fetched_at: float
    header_ts: int | None
    stale: bool
    error: str | None
    feed_bytes: int
    built_at: float
    vehicles: list[dict[str, Any]]
    dropped: dict[str, int] = field(default_factory=dict)


class TransitStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.shapes: dict[str, Shape] = {}
        self.routes: dict[str, dict[str, Any]] = {}
        self.extent: tuple[float, float, float, float] | None = None
        self.feed_version: str | None = None
        self.static_at = 0.0
        self.snapshot: Snapshot | None = None
        self.fallback_z: dict[tuple[int, int], float | None] = {}

    # ------------------------------------------------------------------ static GTFS
    def _static(self, conn: Connection) -> None:
        if time.monotonic() - self.static_at < STATIC_TTL_S and self.routes:
            return
        version = db.read_feed_version(conn)
        if version != self.feed_version:
            self.shapes.clear()
            self.fallback_z.clear()
        self.feed_version = version
        self.routes = db.read_routes(conn)
        self.extent = db.read_network_extent(conn)
        self.static_at = time.monotonic()

    def _fallback_height(self, conn: Connection, lon: float, lat: float) -> float | None:
        key = (round(lon * 200), round(lat * 200))          # 0.005 deg cells
        if key not in self.fallback_z:
            self.fallback_z[key] = db.nearest_route_height(conn, lon, lat)
        return self.fallback_z[key]

    def get_shapes(self, conn: Connection, shape_ids) -> dict[str, Shape]:
        with self.lock:
            self._static(conn)
            want = sorted({s for s in shape_ids if s})
            missing = [s for s in want if s not in self.shapes]
            for sid, row in db.read_shapes(conn, missing).items():
                fallback = None
                if not row["curves"]:   # never enters the Comune: height of the nearest route curve
                    ll = row["lonlat"]
                    x, y = to_local(ll[:, 0], ll[:, 1])
                    i = int((x * x + y * y).argmin())
                    fallback = self._fallback_height(conn, float(ll[i, 0]), float(ll[i, 1]))
                self.shapes[sid] = Shape(sid, row["lonlat"], row["curves"], fallback)
            return {s: self.shapes[s] for s in want if s in self.shapes}

    # ------------------------------------------------------------------ live snapshot
    def live(self, conn: Connection) -> Snapshot:
        data, fetched_at, stale, error = gtfsrt.fetch_raw()
        with self.lock:
            snap = self.snapshot
            if snap is not None and snap.fetched_at == fetched_at:
                snap.stale, snap.error = stale, error
                return snap
            header_ts, fixes = gtfsrt.decode_vehicle_positions(data)
            self._static(conn)
            vehicles, dropped = self._build(conn, fixes, header_ts)
            self.snapshot = Snapshot(fetched_at, header_ts, stale, error, len(data), time.time(), vehicles, dropped)
            return self.snapshot

    def _build(self, conn: Connection, fixes: list[gtfsrt.VehicleFix], header_ts: int | None):
        trips = db.read_trips(conn, sorted({f.trip_id for f in fixes if f.trip_id}))
        fleet = db.read_fleet(conn, sorted({f.vehicle_id for f in fixes if f.vehicle_id}))
        no_trip = sorted({f.route_id for f in fixes if f.trip_id not in trips and f.route_id})
        route_shapes = db.read_route_shapes(conn, no_trip)
        shapes = self.get_shapes(conn, [t["shape_id"] for t in trips.values()]
                                 + [s["shape_id"] for rs in route_shapes.values() for s in rs])
        lo0, la0, lo1, la1 = self.extent or (-180.0, -90.0, 180.0, 90.0)
        dropped: Counter[str] = Counter()
        out = []
        for f in fixes:
            if f.lat is None or f.lon is None or (abs(f.lat) < 1e-6 and abs(f.lon) < 1e-6):
                dropped["no_position"] += 1
                continue
            if not (lo0 - EXTENT_PAD_DEG <= f.lon <= lo1 + EXTENT_PAD_DEG and la0 - EXTENT_PAD_DEG <= f.lat <= la1 + EXTENT_PAD_DEG):
                dropped["outside_network"] += 1
                continue
            fix_ts = f.timestamp or header_ts
            age = None if fix_ts is None else (header_ts or time.time()) - fix_ts
            if age is not None and age > MAX_AGE_S:
                dropped["stale_fix"] += 1
                continue
            x, y = (float(v) for v in to_local(f.lon, f.lat))
            bearing = f.bearing if f.bearing else None        # GTT sends 0 when it has no bearing
            trip = trips.get(f.trip_id)
            route_id = trip["route_id"] if trip else f.route_id
            route = self.routes.get(route_id, {})
            veh = fleet.get(f.vehicle_id, {})
            mode = route.get("mode") or TYPE_MODE.get(veh.get("vehicle_type_code"), "bus")

            shape, sn, guessed, headsign, direction = None, None, False, None, f.direction_id
            if trip:
                headsign, direction = trip["headsign"], trip["direction_id"]
                shape = shapes.get(trip["shape_id"])
                if shape is not None:
                    sn = shape.snap(x, y, bearing)
                    if sn.offset > OFF_ROUTE_DROP_M:
                        dropped["off_route"] += 1
                        continue
            elif route_id in route_shapes:   # no trip: the route's shape that the fix lies on
                best = None
                for cand in route_shapes[route_id]:
                    s = shapes.get(cand["shape_id"])
                    if s is None:
                        continue
                    c = s.snap(x, y, bearing)
                    if c.offset <= SNAP_MAX and (best is None or c.offset < best[1].offset):
                        best = (s, c, cand)
                if best is not None:
                    shape, sn, cand = best
                    guessed, headsign, direction = True, cand["headsign"], cand["direction_id"]

            snapped = sn is not None and sn.offset <= SNAP_MAX
            if snapped:
                lon, lat, h, h_source = shape.at(sn.d)
                heading = shape.heading(sn.d)
            else:
                lon, lat, heading = float(f.lon), float(f.lat), bearing
                if shape is not None:
                    h, h_source = shape.nearest_height(x, y), "shape_nearest"
                else:
                    h, h_source = self._fallback_height(conn, lon, lat), "nearest_route"
            length = veh.get("length_m")
            out.append({
                "vehicle_id": f.vehicle_id,
                "label": veh.get("label") or f.label or None,
                "line": route.get("short_name") or route_id or None,
                "route_id": route_id or None,
                "mode": mode,
                "colour": "#" + route["color"] if route.get("color") else None,
                "text_colour": "#" + route["text_color"] if route.get("text_color") else None,
                "trip_id": f.trip_id or None,
                "headsign": headsign,
                "direction_id": direction,
                "shape_id": shape.shape_id if shape is not None else None,
                "shape_guessed": guessed,
                "lon": round(lon, 7), "lat": round(lat, 7),
                "h": None if h is None or math.isnan(h) else round(h, 2),
                "h_source": h_source if h is not None else None,
                "heading": None if heading is None else round(heading, 1),
                "gps_bearing": bearing,
                "dist_m": round(sn.d, 1) if snapped else None,
                "snapped": snapped,
                "snap_offset_m": round(sn.offset, 1) if sn is not None else None,
                "gps_lon": round(float(f.lon), 6), "gps_lat": round(float(f.lat), 6),
                "fix_time": iso(fix_ts),
                "fix_epoch": fix_ts,
                "age_s": age,
                "fleet": {
                    "category_id": veh.get("category_id"),
                    "category": veh.get("category"),
                    "length_m": length,
                    "capacity": veh.get("capacity"),
                    "model": vehicle_model(mode, length),
                },
            })
        out.sort(key=lambda v: (MODES.index(v["mode"]) if v["mode"] in MODES else 9, v["line"] or "", v["vehicle_id"]))
        return out, dict(dropped)


_STORE_LOCK = threading.Lock()


def get_store(app) -> TransitStore:  # noqa: ANN001 - FastAPI app
    with _STORE_LOCK:
        store = getattr(app.state, "transit", None)
        if store is None:
            store = TransitStore()
            app.state.transit = store
        return store
