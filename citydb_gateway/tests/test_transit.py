"""Offline checks of the transit helpers: GTFS-RT wire decoding, the shared feed cache, snapping to
a shape and heights along it, and the choice of vehicle prototype."""

import struct

import numpy as np
import pytest

from app.transit import gtfsrt
from app.transit.live import vehicle_model
from app.transit.shapes import Shape, to_local, to_wgs84


# ---------------------------------------------------------------- a minimal protobuf writer
def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n & 0x7F, n >> 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _f(field: int, value) -> bytes:
    if isinstance(value, int):
        return _varint(field << 3) + _varint(value)
    if isinstance(value, float):
        return _varint(field << 3 | 5) + struct.pack("<f", value)
    if isinstance(value, str):
        value = value.encode()
    return _varint(field << 3 | 2) + _varint(len(value)) + value


def _feed() -> bytes:
    vp = (_f(1, _f(1, "28556793U") + _f(3, "20261201") + _f(5, "10U"))
          + _f(2, _f(1, 45.0234) + _f(2, 7.6349) + _f(3, 207.0))
          + _f(5, 1796130565) + _f(8, _f(1, "6008U") + _f(2, "6008")))
    no_trip = _f(2, _f(1, 0.0) + _f(2, 0.0)) + _f(5, 1796130500) + _f(8, _f(1, "8017U"))
    return (_f(1, _f(1, "2.0") + _f(3, 1796130585))
            + _f(2, _f(1, "e1") + _f(4, vp))
            + _f(2, _f(1, "e2") + _f(4, no_trip))
            + _f(2, _f(1, "alert-only") + _f(5, b"\x0a\x00")))


def test_decoder_reads_the_fields_the_gateway_uses():
    header, fixes = gtfsrt.decode_vehicle_positions(_feed())
    assert header == 1796130585
    assert len(fixes) == 2                     # the alert entity has no vehicle
    a, b = fixes
    assert (a.vehicle_id, a.label, a.trip_id, a.route_id, a.start_date) == ("6008U", "6008", "28556793U", "10U", "20261201")
    assert a.lat == pytest.approx(45.0234, abs=1e-5) and a.lon == pytest.approx(7.6349, abs=1e-5)
    assert a.bearing == 207.0 and a.timestamp == 1796130565
    assert (b.vehicle_id, b.trip_id, b.lat, b.lon) == ("8017U", "", 0.0, 0.0)


def test_feed_is_fetched_once_per_interval_and_served_stale_on_failure(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(gtfsrt, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(gtfsrt, "_download", lambda url: calls.append(url) or _feed())
    data, t0, stale, _ = gtfsrt.fetch_raw()
    again, t1, _, _ = gtfsrt.fetch_raw()
    assert len(calls) == 1 and again == data and t1 == t0 and not stale

    def down(url):
        raise OSError("timeout")
    monkeypatch.setattr(gtfsrt, "_download", down)
    _, _, stale, error = gtfsrt.fetch_raw(now=t0 + 30)
    assert stale and "timeout" in error
    with pytest.raises(gtfsrt.FeedError):
        gtfsrt.fetch_raw(now=t0 + gtfsrt.MAX_STALE_S + 1)


# ---------------------------------------------------------------- shapes
def _lonlat(xy):
    lon, lat = to_wgs84(np.asarray(xy)[:, 0], np.asarray(xy)[:, 1])
    return np.column_stack([lon, lat])


def _loop_shape(curves=None, fallback=None):
    """North along x=0 for 500 m, east 20 m, back south along x=20: the two passes are 20 m apart."""
    return Shape("loop", _lonlat([(0, 0), (0, 500), (20, 500), (20, 0)]), curves or [], fallback)


def test_snap_prefers_the_pass_that_agrees_with_the_bearing():
    shape = _loop_shape()
    x, y = 8.0, 200.0                                  # nearer the northbound pass (8 m vs 12 m)
    assert shape.snap(x, y).d == pytest.approx(200.0, abs=0.5)
    south = shape.snap(x, y, bearing=180.0)
    assert south.d == pytest.approx(500 + 20 + 300, abs=0.5) and south.offset == pytest.approx(12.0, abs=0.1)
    assert shape.heading(south.d) == pytest.approx(180.0, abs=0.5)
    north = shape.snap(x, y, bearing=0.0)
    assert north.d == pytest.approx(200.0, abs=0.5)


def test_heights_come_from_the_curve_and_are_carried_past_its_end():
    # the curve covers only the first 300 m of the northbound pass, rising from 240 to 243 m
    xy = np.array([(0, 0, 240.0), (0, 300, 243.0)])
    lon, lat = to_wgs84(xy[:, 0], xy[:, 1])
    shape = _loop_shape(curves=[np.column_stack([lon, lat, xy[:, 2]])])
    assert shape.at(150.0)[2:] == (pytest.approx(241.5, abs=0.01), "route")
    # past the curve: the height of its last vertex (densified at 9.8 m: 294 m along, 242.94 m)
    assert shape.at(700.0)[2:] == (pytest.approx(243.0, abs=0.1), "extended")
    path = shape.for_client()
    assert np.all(np.diff(path["d"]) > 0) and len(path["coords"]) == 3 * len(path["d"])
    assert set(path["h_source_m"]) == {"route", "extended"}
    assert sum(path["h_source_m"].values()) == pytest.approx(1020.0, abs=1.0)


def test_a_shape_without_curve_takes_the_fallback_height():
    shape = _loop_shape(fallback=251.0)
    assert shape.at(10.0)[2:] == (251.0, "nearest_route")


def test_local_plane_round_trips():
    x, y = to_local(7.65, 45.10)
    lon, lat = to_wgs84(x, y)
    assert (float(lon), float(lat)) == (pytest.approx(7.65), pytest.approx(45.10))


@pytest.mark.parametrize("mode,length,model", [
    ("bus", 7.0, "bus_8m"), ("bus", 12.0, "bus_12m"), ("bus", 18.0, "bus_18m"), ("bus", 50.0, "bus_12m"),
    ("bus", 1.0, "bus_12m"), ("bus", None, "bus_12m"), ("tram", 20.0, "tram_22m"), ("tram", 22.0, "tram_22m"),
    ("tram", 28.0, "tram_28m"), ("tram", 34.0, "tram_34m"), ("tram", 14.0, "tram_22m"), ("metro", None, "metro_2car"),
])
def test_vehicle_model_by_length(mode, length, model):
    assert vehicle_model(mode, length) == model
