"""Live checks of the Dynamizer endpoints (run: pytest -m live).

Expected values were loaded on 2026-11-27 by cim-database/dynamizer/load_ec_idealloads.py
(Energy Center, run ec_idealloads_2025: 41 zones, 255 Dynamizers, 15-minute steps).
"""

import pytest

pytestmark = pytest.mark.live

EC = "bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6"


def test_zone_lists_its_dynamizers(live_client):
    body = live_client.get("/api/v1/dynamizer/objects/TZ_LAB").json()
    assert body["count"] == 7  # 3 temperatures + 4 ideal-load rates
    air = next(d for d in body["dynamizers"] if d["attributes"]["observationProperty"] == "air_temperature")
    assert "airTemperature" in air["attributeRef"]
    assert air["sensorConnection"]["serviceType"].startswith("CIM-TS")
    assert air["sensorConnection"]["linkToObservation"].endswith(f"/dynamizer/series/{air['cim_ts_series_id']}")


def test_frames_match_the_csv_value(live_client):
    body = live_client.get("/api/v1/dynamizer/frames", params={
        "building": EC, "property": "air_temperature",
        "from": "2025-07-21T12:00:00Z", "to": "2025-07-21T14:00:00Z"}).json()
    assert len(body["zones"]) == 41
    assert body["times"][0] == "2025-07-21T12:15:00Z" and body["times"][-1] == "2025-07-21T14:00:00Z"
    k = body["times"].index("2025-07-21T13:00:00Z")
    assert body["values"][body["zones"].index("TZ_LAB")][k] == pytest.approx(32.380, abs=1e-3)


def test_hourly_frames_are_bin_means(live_client):
    raw = live_client.get("/api/v1/dynamizer/frames", params={
        "building": EC, "from": "2025-01-15T00:00:00Z", "to": "2025-01-15T01:00:00Z"}).json()
    hourly = live_client.get("/api/v1/dynamizer/frames", params={
        "building": EC, "from": "2025-01-15T00:00:00Z", "to": "2025-01-15T01:00:00Z", "every": "PT1H"}).json()
    i = raw["zones"].index("TZ_HALL")
    assert hourly["times"] == ["2025-01-15T01:00:00Z"]
    assert hourly["values"][i][0] == pytest.approx(sum(raw["values"][i]) / 4, abs=2e-3)


def test_options_list_seven_properties(live_client):
    body = live_client.get("/api/v1/dynamizer/frames/options", params={"building": EC}).json()
    assert {o["property"] for o in body["options"]} == {
        "air_temperature", "heating_setpoint", "cooling_setpoint",
        "ideal_supply_sensible_heating", "ideal_supply_total_cooling",
        "ideal_zone_sensible_heating", "ideal_zone_sensible_cooling"}
    air = next(o for o in body["options"] if o["property"] == "air_temperature")
    assert air["zones"] == 41 and air["step"] == "PT15M" and air["first"] == "2024-12-31T23:15:00Z"


TREES = "dyn_tree_phenology_torino"  # cim-database/dynamizer/trees/load_tree_phenology.py, 2026-11-27


def test_tree_colour_dynamizers_target_their_class_material(live_client):
    body = live_client.get("/api/v1/dynamizer/appearance", params={"lineage": TREES}).json()
    assert body["count"] == 36
    linden = next(d for d in body["dynamizers"] if d["gmlid"] == "DYN_tree_leaf_linden")
    assert linden["target"] == {"type": "X3DMaterial", "gmlid": "mat_leaf_linden", "attribute": "diffuseColor"}
    assert linden["attributes"]["cycle"] == "P1Y" and int(linden["attributes"]["treeCount"]) > 15000
    pts = linden["dynamicData"]["points"]
    assert pts[0]["time"] == "2025-01-01T00:00:00+01:00" and pts[-1]["time"] == "2026-01-01T00:00:00+01:00"
    assert linden["dynamicData"]["interpolation"] == "Continuous"
    assert all(len(p["value"]) == 3 and p["hex"].startswith("#") for p in pts)


def test_tree_colours_follow_the_season_in_any_year(live_client):
    def colour(at):
        body = live_client.get("/api/v1/dynamizer/appearance", params={"lineage": TREES, "at": at}).json()
        return {d["attributes"]["colourClass"]: d["valueAt"] for d in body["dynamizers"]}
    summer, autumn, winter = colour("2025-07-15T12:00:00+01:00"), colour("2026-11-01T12:00:00+01:00"), colour("2027-01-20T12:00:00Z")
    assert summer["linden"]["comment"] == "summer" and winter["linden"]["comment"] == "bare"
    r, g, b = summer["linden"]["value"]
    assert g > r and g > b                                   # green in July
    r, g, b = autumn["ginkgo"]["value"]
    assert autumn["ginkgo"]["comment"] == "summer"            # ginkgo colours late (from 25 Oct)
    assert autumn["sweetgum"]["comment"] == "autumn colour"
    assert winter["pine"]["hex"] == summer["pine"]["hex"]     # evergreen
    assert winter["oak_brown"]["comment"] == "dry leaves kept"


WINDOWS = "dyn_window_lights_torino"  # cim-database/dynamizer/windows/load_window_lights.py, 2026-11-30


def test_window_lights_follow_the_epw_and_eureca(live_client):
    def states(at):
        body = live_client.get("/api/v1/dynamizer/appearance", params={"lineage": WINDOWS, "at": at}).json()
        assert body["count"] == 12
        return {d["attributes"]["colourClass"]: d["valueAt"]["comment"] for d in body["dynamizers"]}
    noon = states("2026-11-30T12:00:00+01:00")
    assert set(noon.values()) == {"day"}
    late = states("2026-11-30T22:30:00+01:00")                    # Monday: residential share 0.75
    assert late["residential_g1"] == "lit" and late["residential_g4"] == "dark"
    assert set(states("2026-12-01T02:00:00+01:00").values()) == {"dark"}
    sunday = states("2026-12-06T19:00:00+01:00")                  # offices closed on Sunday
    assert sunday["services_g1"] == "dark" and sunday["residential_g1"] == "lit"


LAMPS = "dyn_street_lamps_torino"  # cim-database/public_lighting/load_street_lamps.py, 2026-11-30


def test_street_lamps_light_from_dusk_to_dawn(live_client):
    def light(at):
        body = live_client.get("/api/v1/dynamizer/appearance", params={"lineage": LAMPS, "at": at}).json()
        assert body["count"] == 1
        return body["dynamizers"][0]
    night = light("2026-12-01T02:00:00+01:00")
    assert night["target"] == {"type": "X3DMaterial", "gmlid": "mat_lamp_head", "attribute": "emissiveColor"}
    assert night["valueAt"]["comment"] == "on" and int(night["attributes"]["lampCount"]) > 50000
    assert light("2026-06-21T13:00:00+02:00")["valueAt"]["comment"] == "off"
    assert light("2026-06-21T22:30:00+02:00")["valueAt"]["comment"] == "on"   # after the summer sunset
