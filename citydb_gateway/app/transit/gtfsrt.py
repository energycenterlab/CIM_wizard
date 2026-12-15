"""GTT GTFS-Realtime VehiclePositions: fetch with a shared 10 s cache, and decode without bindings.

The feed is a protobuf `FeedMessage` (https://gtfs.org/realtime/reference/). Only the fields the
gateway uses are decoded, straight from the wire format, so the image needs no protobuf package:

    FeedMessage   1 header {3 timestamp}   2 entity (repeated)
    FeedEntity    1 id   4 vehicle (VehiclePosition)
    VehiclePosition  1 trip {1 trip_id, 3 start_date, 5 route_id, 6 direction_id}
                     2 position {1 latitude f32, 2 longitude f32, 3 bearing f32, 5 speed f32}
                     3 current_stop_sequence   5 timestamp   7 stop_id   8 vehicle {1 id, 2 label}

GTT is polled at most once per `MIN_INTERVAL_S` for the whole container: the raw feed is cached
in a file under the temp directory, behind an flock, so the uvicorn workers share one fetch.
GTT answers over https only (plain http times out) and needs no key. Use is non-commercial only.
"""

from __future__ import annotations

import fcntl
import os
import struct
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

VP_URL = "https://percorsieorari.gtt.to.it/das_gtfsrt/vehicle_position.aspx"
USER_AGENT = "citydb-gateway/0.1 (Torino digital twin, research, non-commercial)"
MIN_INTERVAL_S = 10.0     # never ask GTT more often than this
MAX_STALE_S = 120.0       # serve the last good feed this long when GTT fails
CACHE_DIR = Path(os.environ.get("TRANSIT_CACHE_DIR", tempfile.gettempdir()))


class FeedError(RuntimeError):
    """GTT unreachable and no cached feed young enough."""


@dataclass
class VehicleFix:
    vehicle_id: str
    label: str = ""
    trip_id: str = ""
    route_id: str = ""
    start_date: str = ""
    direction_id: int | None = None
    lat: float | None = None
    lon: float | None = None
    bearing: float | None = None
    speed: float | None = None
    timestamp: int | None = None
    stop_id: str = ""
    stop_sequence: int | None = None


@dataclass
class Feed:
    header_timestamp: int | None
    fixes: list[VehicleFix]
    fetched_at: float            # epoch s when GTT answered
    stale: bool = False
    error: str | None = None
    raw_bytes: int = 0
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- wire format

def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def _fields(b: bytes):
    """(field number, wire type, value) of one message; value is int, bytes or a 4/8-byte slice."""
    i, n = 0, len(b)
    while i < n:
        key, i = _varint(b, i)
        f, t = key >> 3, key & 7
        if t == 0:
            v, i = _varint(b, i)
        elif t == 1:
            v, i = b[i:i + 8], i + 8
        elif t == 2:
            ln, i = _varint(b, i)
            v, i = b[i:i + ln], i + ln
        elif t == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {t}")
        yield f, t, v


def _text(v) -> str:
    return bytes(v).decode("utf-8", "replace")


def _f32(v) -> float:
    return struct.unpack("<f", bytes(v))[0]


def decode_vehicle_positions(data: bytes) -> tuple[int | None, list[VehicleFix]]:
    """FeedMessage bytes -> (header timestamp, one VehicleFix per entity with a vehicle)."""
    header_ts, fixes = None, []
    for f, _, v in _fields(data):
        if f == 1:
            header_ts = next((w for g, _, w in _fields(v) if g == 3), None)
        elif f == 2:
            entity_id = ""
            for g, _, w in _fields(v):
                if g == 1:
                    entity_id = _text(w)
                if g != 4:
                    continue
                fix = VehicleFix(vehicle_id="")
                for h, t, x in _fields(w):
                    if h == 1:
                        for k, _, y in _fields(x):
                            if k == 1:
                                fix.trip_id = _text(y)
                            elif k == 3:
                                fix.start_date = _text(y)
                            elif k == 5:
                                fix.route_id = _text(y)
                            elif k == 6:
                                fix.direction_id = int(y)
                    elif h == 2:
                        for k, tt, y in _fields(x):
                            if tt != 5:
                                continue
                            if k == 1:
                                fix.lat = _f32(y)
                            elif k == 2:
                                fix.lon = _f32(y)
                            elif k == 3:
                                fix.bearing = _f32(y)
                            elif k == 5:
                                fix.speed = _f32(y)
                    elif h == 3 and t == 0:
                        fix.stop_sequence = int(x)
                    elif h == 5 and t == 0:
                        fix.timestamp = int(x)
                    elif h == 7:
                        fix.stop_id = _text(x)
                    elif h == 8:
                        for k, _, y in _fields(x):
                            if k == 1:
                                fix.vehicle_id = _text(y)
                            elif k == 2:
                                fix.label = _text(y)
                if not fix.vehicle_id:
                    fix.vehicle_id = entity_id
                fixes.append(fix)
    return header_ts, fixes


# ---------------------------------------------------------------- shared fetch cache

def _paths() -> tuple[Path, Path]:
    return CACHE_DIR / "gtt_vehicle_position.pb", CACHE_DIR / "gtt_vehicle_position.lock"


def _download(url: str, attempts: int = 2) -> bytes:
    """GET the feed; one retry, since a TLS handshake to GTT now and then times out once."""
    for attempt in range(attempts):
        try:
            r = httpx.get(url, timeout=httpx.Timeout(8.0, connect=5.0), headers={"User-Agent": USER_AGENT},
                          follow_redirects=True)
            r.raise_for_status()
            if not r.content:
                raise FeedError("GTT returned an empty feed")
            return r.content
        except (httpx.HTTPError, FeedError):
            if attempt == attempts - 1:
                raise
    raise AssertionError("unreachable")


def fetch_raw(url: str = VP_URL, now: float | None = None) -> tuple[bytes, float, bool, str | None]:
    """(feed bytes, fetch time, stale, error). GTT is asked only when the cached copy is older than
    MIN_INTERVAL_S; on failure the cached copy is served for up to MAX_STALE_S, marked stale."""
    data_path, lock_path = _paths()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            now = time.time() if now is None else now
            cached = data_path.stat().st_mtime if data_path.exists() else None
            if cached is not None and now - cached < MIN_INTERVAL_S:
                return data_path.read_bytes(), cached, False, None
            try:
                data = _download(url)
            except Exception as error:  # noqa: BLE001 - any failure: fall back to the cache
                if cached is not None and now - cached < MAX_STALE_S:
                    return data_path.read_bytes(), cached, True, str(error)
                raise FeedError(f"GTT VehiclePositions unreachable: {error}") from error
            tmp = data_path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, data_path)
            return data, data_path.stat().st_mtime, False, None
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def get_feed(url: str = VP_URL) -> Feed:
    data, fetched_at, stale, error = fetch_raw(url)
    header_ts, fixes = decode_vehicle_positions(data)
    return Feed(header_ts, fixes, fetched_at, stale, error, len(data))
