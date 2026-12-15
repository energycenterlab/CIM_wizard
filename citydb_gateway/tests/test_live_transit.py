"""Live checks of the transit routes (run: pytest -m live). They read GTT's realtime feed over the
internet and the GTFS loaded in cim_transit (cim-database/transit/load_gtfs.py, feed 20261201),
so they expect GTT service to be running (trams run 05:00-01:00)."""

import pytest

pytestmark = pytest.mark.live

TORINO = (7.57, 45.00, 7.78, 45.14)


@pytest.fixture(scope="module")
def live(live_client):
    r = live_client.get("/api/v1/transit/vehicles/live", headers={"Origin": "http://130.192.238.11:28000"})
    assert r.status_code == 200, r.text
    assert r.headers["access-control-allow-origin"] == "*"
    return r.json()


def test_trams_and_buses_are_live_and_snapped(live):
    assert live["count"] >= 50 and live["counts"].get("tram", 0) >= 5
    assert "metro" not in live["counts"]
    assert live["snapped"] >= 0.85 * live["count"]
    assert live["feed"]["fetched_age_s"] <= 3 * live["feed"]["poll_interval_s"]
    assert "GTT" in live["attribution"]


def test_vehicle_records_are_complete(live):
    for v in live["vehicles"]:
        assert v["vehicle_id"] and v["mode"] in ("tram", "bus") and v["fleet"]["model"] in live["models"]
        if v["snapped"]:
            assert v["snap_offset_m"] <= live["snap_max_m"] and v["dist_m"] >= 0 and v["shape_id"]
            assert 0 <= v["heading"] < 360
        if v["h_source"] == "route":
            assert 180 < v["h"] < 320          # the relief of Torino, + 0.35 m
    trams = [v for v in live["vehicles"] if v["mode"] == "tram"]
    assert all(v["fleet"]["model"].startswith("tram_") for v in trams)
    assert sum(v["fleet"]["length_m"] is not None for v in live["vehicles"]) >= 0.95 * live["count"]


def test_mode_and_bbox_filter(live_client):
    body = live_client.get("/api/v1/transit/vehicles/live",
                           params={"mode": "tram", "bbox": ",".join(map(str, TORINO))}).json()
    assert body["count"] > 0 and set(body["counts"]) == {"tram"}
    assert all(TORINO[0] <= v["lon"] <= TORINO[2] and TORINO[1] <= v["lat"] <= TORINO[3] for v in body["vehicles"])
    assert live_client.get("/api/v1/transit/vehicles/live", params={"mode": "plane"}).status_code == 400


def test_shape_path_matches_the_route_curve(live_client):
    r = live_client.get("/api/v1/transit/shapes", params={"shape_id": "4UAs04AL05"})
    assert r.status_code == 200
    s = r.json()["shapes"][0]
    assert s["length_m"] == pytest.approx(10702, abs=5)        # tram 4 towards Lepanto, wholly in the Comune
    assert set(s["h_source_m"]) == {"route"}
    assert len(s["coords"]) == 3 * len(s["d"]) and all(b > a for a, b in zip(s["d"], s["d"][1:]))
    assert all(200 < h < 300 for h in s["coords"][2::3])
    assert live_client.get("/api/v1/transit/shapes", params={"shape_id": "no_such_shape"}).status_code == 404


def test_vehicles_sit_on_their_shape_path(live, live_client):
    v = next(v for v in live["vehicles"] if v["snapped"] and v["h_source"] == "route")
    s = live_client.get("/api/v1/transit/shapes", params={"shape_id": v["shape_id"]}).json()["shapes"][0]
    import numpy as np
    d, c = np.array(s["d"]), np.array(s["coords"]).reshape(-1, 3)
    assert np.interp(v["dist_m"], d, c[:, 2]) == pytest.approx(v["h"], abs=0.3)
    assert np.interp(v["dist_m"], d, c[:, 0]) == pytest.approx(v["lon"], abs=2e-5)
    assert np.interp(v["dist_m"], d, c[:, 1]) == pytest.approx(v["lat"], abs=2e-5)
