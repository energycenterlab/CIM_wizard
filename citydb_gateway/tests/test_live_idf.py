"""Live checks of the EnergyPlus IDF contract routes (run: pytest -m live)."""

import pytest

from app.settings import get_settings

pytestmark = pytest.mark.live

CONTRACT_KEYS = ["crs", "buildings", "constructions", "materials", "window_constructions"]


def test_one_contract_is_the_converters_middle_layer(live_client):
    r = live_client.get("/api/v1/idf/contracts/b_83")
    assert r.status_code == 200
    doc = r.json()
    assert list(doc) == CONTRACT_KEYS and doc["crs"]["epsg"] == 32632
    (building,) = doc["buildings"]
    assert building["id"] == "b_83" and building["lod"] == 2 and building["surface_path"] == "energy_ade_boundaries"
    assert min(p[2] for s in building["surfaces"] for p in s["points"]) == 0.0
    for surface in building["surfaces"]:
        assert surface["construction"] in doc["constructions"] and surface["zone"] == "b_83_zone_0"
        for window in surface["windows"]:
            assert window["construction"] in doc["window_constructions"] and len(window["points"]) <= 4
    for construction in doc["constructions"].values():
        assert all(layer in doc["materials"] for layer in construction["layers"])


def test_stacked_zones_get_a_ceiling_and_a_floor(live_client):
    fast = live_client.get("/api/v1/idf/contracts/b_6586").json()["buildings"][0]
    slabs = {s["zone"]: s for s in fast["surfaces"] if "zonefloor" in s["source_id"]}
    assert slabs["b_6586_zone_0"]["surface_type"] == "Ceiling" and slabs["b_6586_zone_1"]["surface_type"] == "Floor"
    assert {s["boundary"] for s in slabs.values()} == {"Adiabatic"}
    detailed = live_client.get("/api/v1/idf/contracts/b_6586", params={"mode": "detailed"}).json()["buildings"][0]
    paired = {s["zone"]: s for s in detailed["surfaces"] if "zonefloor" in s["source_id"]}
    assert paired["b_6586_zone_0"]["boundary_object"] == paired["b_6586_zone_1"]["source_id"]


def test_neighbours_add_shading(live_client):
    building = live_client.get("/api/v1/idf/contracts/b_0", params={"neighbours": 30}).json()["buildings"][0]
    assert building["shading"] and {face["neighbour"] for face in building["shading"]} == {"b_15826", "b_44679"}
    too_far = get_settings().IDF_NEIGHBOURS_MAX_M + 1
    assert live_client.get("/api/v1/idf/contracts/b_0", params={"neighbours": too_far}).status_code == 422


def test_page_envelope_refusals_and_not_found(live_client):
    r = live_client.get("/api/v1/idf/contracts", params={
        "gmlid": ["b_83", "b_21", "bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6", "nope"], "limit": 2})
    page = r.json()
    assert r.status_code == 200 and page["numberMatched"] == 3 and page["numberReturned"] == 2
    assert page["not_found"] == ["nope"] and "offset=2" in page["next"]
    assert len(page["contracts"]) + len(page["refused"]) == 2
    assert any("triangulation" in line for line in page["warnings"].get("b_21", []))
    assert live_client.get("/api/v1/idf/contracts", params={"limit": get_settings().IDF_PAGE_SIZE_MAX + 1}).status_code == 422


def test_post_list_and_unknown_building(live_client):
    r = live_client.post("/api/v1/idf/contracts", json={"buildings": ["b_83", "b_0", "zzz"], "citymodel": "torino_dt_v2.5"})
    page = r.json()
    assert r.status_code == 200 and page["not_found"] == ["zzz"] and len(page["contracts"]) == 2
    assert live_client.get("/api/v1/idf/contracts/nope").status_code == 404
    assert live_client.get("/api/v1/idf/contracts/bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6").status_code == 422
