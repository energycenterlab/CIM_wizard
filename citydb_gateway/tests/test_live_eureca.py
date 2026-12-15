"""Live checks of the EuReCa contract routes (run: pytest -m live)."""

import pytest

from app.settings import get_settings

pytestmark = pytest.mark.live


def test_page_envelope_and_links(live_client):
    r = live_client.get("/api/v1/eureca/contracts", params={"limit": 3, "offset": 3})
    assert r.status_code == 200
    page = r.json()
    assert page["limit"] == 3 and page["offset"] == 3 and page["numberReturned"] == 3
    assert page["numberMatched"] > 50000
    assert len(page["contracts"]) + len(page["refused"]) == 3
    assert "offset=6" in page["next"] and "offset=0" in page["prev"]
    assert page["pagination"]["max_limit"] == get_settings().EURECA_PAGE_SIZE_MAX


def test_default_and_maximum_page_size(live_client):
    page = live_client.get("/api/v1/eureca/contracts", params={"gmlid": "b_83"}).json()
    assert page["limit"] == get_settings().EURECA_PAGE_SIZE_DEFAULT
    assert page["next"] is None and page["prev"] is None
    too_big = get_settings().EURECA_PAGE_SIZE_MAX + 1
    assert live_client.get("/api/v1/eureca/contracts", params={"limit": too_big}).status_code == 422


def test_one_contract_follows_the_spec(live_client):
    contract = live_client.get("/api/v1/eureca/contracts/b_0").json()
    assert set(contract) == {"source_file", "site", "building", "zones"}
    assert -90 <= contract["site"]["latitude"] <= 90 and -180 <= contract["site"]["longitude"] <= 180
    zone = contract["zones"][0]
    assert zone["volume"] > 0 and zone["number_of_units"] >= 1
    outer = [s for s in zone["surfaces"] if s["type"] in ("ExtWall", "Roof", "GroundFloor")]
    inner = [s for s in zone["surfaces"] if s["type"] in ("IntWall", "IntCeiling")]
    assert outer and inner
    for s in outer:
        assert "area" not in s and len(s["vertices"]) >= 3 and 0 <= s["wwr"] <= 0.999
        assert ("window" in s) == (s["wwr"] > 0)
        assert set(s["construction"]) == {"layers", "u_value"}
    for s in inner:
        assert "vertices" not in s and s["area"] > 0 and s["wwr"] is None


def test_unknown_building_is_404(live_client):
    assert live_client.get("/api/v1/eureca/contracts/nope").status_code == 404


def test_citymodel_selects_its_buildings(live_client):
    page = live_client.get("/api/v1/eureca/contracts", params={"citymodel": "torino_dt_v2.5", "limit": 2}).json()
    assert page["citymodel"] == "torino_dt_v2.5" and page["numberMatched"] == 52003
    assert "citymodel=torino_dt_v2.5" in page["next"]
    one = live_client.get("/api/v1/eureca/contracts", params={"citymodel": "torino_dt_v2.5", "gmlid": "b_83"}).json()
    assert [c["building"]["id"] for c in one["contracts"]] == ["b_83"]
    assert live_client.get("/api/v1/eureca/contracts", params={"citymodel": "no_such_model"}).status_code == 404
    models = {m["gmlid"]: m["buildings"] for m in live_client.get("/api/v1/meta").json()["citymodels"]}
    assert models["torino_dt_v2.5"] == 52003


def test_post_a_list_of_buildings(live_client):
    body = {"buildings": ["b_83", "b_0", "no_such_building", "b_83"], "citymodel": "torino_dt_v2.5"}
    page = live_client.post("/api/v1/eureca/contracts", json=body).json()
    assert page["requested"] == 3 and page["numberMatched"] == 2
    assert page["not_found"] == ["no_such_building"]
    assert sorted(c["building"]["id"] for c in page["contracts"]) == ["b_0", "b_83"]
    first = live_client.post("/api/v1/eureca/contracts", params={"limit": 1}, json={"buildings": ["b_83", "b_0"]}).json()
    assert first["numberReturned"] == 1 and "offset=1" in first["next"]
    assert live_client.get("/api/v1/eureca/contracts", params={"gmlid": "b_83,b_0"}).json()["numberMatched"] == 2
