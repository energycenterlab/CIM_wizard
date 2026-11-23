"""Live checks against the 3DCityDB in .env (run: pytest -m live).

Expected values were measured on 2026-11-18 against citydb-v4-4.4.0 (port 65432).
"""

import pytest

pytestmark = pytest.mark.live


def test_meta_reports_torino_database(live_client):
    meta = live_client.get("/api/v1/meta").json()
    assert meta["srs"]["srid"] == 32632
    assert meta["ades"][0]["version"].startswith("3.0 beta 7")
    assert meta["building_count"] == 52003


def test_bbox_returns_footprint_feature_collection(live_client):
    body = live_client.get("/api/v1/buildings", params={"bbox": "7.680,45.065,7.685,45.070", "limit": 10}).json()
    assert body["type"] == "FeatureCollection"
    assert body["numberReturned"] == 10
    assert all(feature["geometry"]["type"] in ("Polygon", "MultiPolygon") for feature in body["features"])


def test_building_detail_has_walls(live_client):
    detail = live_client.get("/api/v1/buildings/b_83").json()
    assert detail["attributes"]["function"] == "residential building"
    assert detail["surfaces"]["by_class"]["WallSurface"]["area_m2"] > 0
