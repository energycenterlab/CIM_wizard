"""GTFS-Realtime VehiclePositions decoder, straight from the protobuf wire format (no bindings needed).

Copied from citydb_gateway/app/transit/gtfsrt.py. Fields decoded:
    FeedMessage   1 header {3 timestamp}   2 entity (repeated)
    FeedEntity    1 id   4 vehicle (VehiclePosition)
    VehiclePosition  1 trip {1 trip_id, 3 start_date, 5 route_id, 6 direction_id}
                     2 position {1 latitude f32, 2 longitude f32, 3 bearing f32, 5 speed f32}
                     3 current_stop_sequence   5 timestamp   7 stop_id   8 vehicle {1 id, 2 label}
"""
from __future__ import annotations

import struct
from dataclasses import dataclass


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
