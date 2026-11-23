import pytest
from fastapi import HTTPException
from shapely.geometry import Polygon

from app.citydb.geometry import BoundarySurface, BuildingOpening, GmlPolygon
from app.exporters.geojson import building_collection
from app.exporters.json_detail import surface_summary
from app.selection import parse_bbox


def _surface(surface_id: int, objectclass_id: int, lod: int, ring: list) -> BoundarySurface:
    polygon = GmlPolygon(id=surface_id * 10, gmlid=f"p{surface_id}_{lod}", polygon=Polygon(ring))
    return BoundarySurface(
        id=surface_id, gmlid=f"s{surface_id}", building_id=1, objectclass_id=objectclass_id, lod=lod, polygons=(polygon,)
    )


SOUTH_WALL = [(0, 0, 0), (10, 0, 0), (10, 0, 3), (0, 0, 3)]
SOUTH_WINDOW = [(2, 0, 1), (5, 0, 1), (5, 0, 2), (2, 0, 2)]


def test_wall_in_two_lods_is_counted_once_at_lowest_lod():
    surfaces = [_surface(1, 34, 2, SOUTH_WALL), _surface(1, 34, 3, SOUTH_WALL)]
    summary = surface_summary(surfaces, [])
    assert summary["by_class"]["WallSurface"] == {"count": 1, "area_m2": 30.0}


def test_window_to_wall_ratio_per_orientation():
    wall = _surface(1, 34, 2, SOUTH_WALL)
    window = BuildingOpening(
        id=7, gmlid="w7", building_id=1, surface_id=1, objectclass_id=38, lod=3,
        polygons=(GmlPolygon(id=70, gmlid="w7_p", polygon=Polygon(SOUTH_WINDOW)),),
    )
    summary = surface_summary([wall], [window])
    assert summary["walls_by_orientation"]["S"] == {"wall_area_m2": 30.0, "window_area_m2": 3.0, "wwr": 0.1}
    assert summary["wwr"] == 0.1


def test_building_without_walls_has_null_wwr():
    roof = _surface(2, 33, 2, [(0, 0, 3), (10, 0, 3), (10, 5, 3), (0, 5, 3)])
    summary = surface_summary([roof], [])
    assert summary["wwr"] is None
    assert summary["roof_mean_tilt_deg"] == 0.0


def test_building_without_footprint_gets_null_geometry():
    building = {"id": 5, "gmlid": "b_5", "function": "residential building", "year_of_construction": None}
    collection = building_collection([building], footprints={}, number_matched=1)
    feature = collection["features"][0]
    assert feature["geometry"] is None
    assert feature["properties"]["year_of_construction"] is None
    assert collection["numberMatched"] == 1


def test_bbox_is_parsed_as_lon_lat():
    assert parse_bbox("7.68,45.06,7.69,45.07") == (7.68, 45.06, 7.69, 45.07)
    assert parse_bbox(None) is None


def test_bbox_with_min_above_max_is_rejected():
    with pytest.raises(HTTPException) as error:
        parse_bbox("7.69,45.06,7.68,45.07")
    assert error.value.status_code == 400


def test_dominant_normal_uses_true_3d_area_for_multi_polygon_walls():
    tiny_east = [(10, 0, 0), (10, 0.1, 0), (10, 0.1, 0.1), (10, 0, 0.1)]
    big_south = SOUTH_WALL
    polygons = (
        GmlPolygon(id=1, gmlid="a", polygon=Polygon(tiny_east)),
        GmlPolygon(id=2, gmlid="b", polygon=Polygon(big_south)),
    )
    wall = BoundarySurface(id=1, gmlid="w", building_id=1, objectclass_id=34, lod=2, polygons=polygons)
    summary = surface_summary([wall], [])
    assert list(summary["walls_by_orientation"]) == ["S"]


def test_doors_and_openings_off_walls_stay_out_of_wwr():
    wall = _surface(1, 34, 2, SOUTH_WALL)
    roof = _surface(2, 33, 2, [(0, 0, 3), (10, 0, 3), (10, 5, 3), (0, 5, 3)])
    door = BuildingOpening(
        id=8, gmlid="d8", building_id=1, surface_id=1, objectclass_id=39, lod=3,
        polygons=(GmlPolygon(id=80, gmlid=None, polygon=Polygon(SOUTH_WINDOW)),),
    )
    skylight = BuildingOpening(
        id=9, gmlid="w9", building_id=1, surface_id=2, objectclass_id=38, lod=3,
        polygons=(GmlPolygon(id=90, gmlid=None, polygon=Polygon([(1, 1, 3), (2, 1, 3), (2, 2, 3), (1, 2, 3)])),),
    )
    summary = surface_summary([wall, roof], [door, skylight])
    assert summary["door_count"] == 1
    assert summary["window_count"] == 1
    assert summary["wwr"] == 0.0
    assert "unknown" not in summary["walls_by_orientation"]


def test_surface_features_get_lod_qualified_ids_and_none_is_omitted():
    from app.exporters.geojson import surface_collection

    with_id = _surface(1, 34, 2, SOUTH_WALL)
    without_id = BoundarySurface(id=3, gmlid=None, building_id=1, objectclass_id=34, lod=2, polygons=with_id.polygons)
    features = surface_collection([with_id, without_id], [])["features"]
    assert features[0]["id"] == "s1/lod2"
    assert "id" not in features[1]


def test_bbox_outside_the_crs_area_of_use_matches_nothing():
    from app.selection import clamp_bbox

    utm_32n = (6.0, 0.0, 12.0, 84.0)
    assert clamp_bbox((-170.0, -80.0, 170.0, 80.0), utm_32n) == (6.0, 0.0, 12.0, 80.0)
    assert clamp_bbox((100.0, 10.0, 110.0, 20.0), utm_32n) is None


def test_empty_gmlid_parameter_is_rejected():
    from app.selection import building_selection

    with pytest.raises(HTTPException) as error:
        building_selection(bbox=None, gmlid=[""], function=None)
    assert error.value.status_code == 400
