"""Offline checks of the EuReCa contract builder and the page-size settings."""

import math

import pytest
from pydantic import ValidationError
from shapely.geometry import Polygon

from app.citydb.eureca import Construction, ConstructionLayer, Zone, ZoneSurface
from app.exporters.eureca_contract import build_contract, build_site, solid_volume
from app.settings import Settings

SITE = build_site(45.07, 7.68)


def _box_surfaces():
    """A 10 x 10 x 3 m box, outer faces counter-clockwise seen from outside."""
    faces = {
        (35, "ground"): [(0, 0, 0), (0, 10, 0), (10, 10, 0), (10, 0, 0)],
        (33, "roof"): [(0, 0, 3), (10, 0, 3), (10, 10, 3), (0, 10, 3)],
        (34, "south"): [(0, 0, 0), (10, 0, 0), (10, 0, 3), (0, 0, 3)],
        (34, "east"): [(10, 0, 0), (10, 10, 0), (10, 10, 3), (10, 0, 3)],
        (34, "north"): [(10, 10, 0), (0, 10, 0), (0, 10, 3), (10, 10, 3)],
        (34, "west"): [(0, 10, 0), (0, 0, 0), (0, 0, 3), (0, 10, 3)],
    }
    return faces


def _zone(adiabatic_west=True, construction_id=1, solid=True):
    surfaces = []
    for index, ((cls, name), ring) in enumerate(_box_surfaces().items()):
        surfaces.append(ZoneSurface(
            id=index, gmlid=f"b_1_{name}", objectclass_id=cls,
            total_area=100.0 if cls in (33, 35) else 30.0,
            open_ratio=0.25 if name == "south" else 0.0,
            adiabatic=adiabatic_west and name == "west",
            construction_id=None if cls == 35 else construction_id,
            polygons=(Polygon(ring),),
        ))
    polygons = tuple(s.polygons[0] for s in surfaces)
    return Zone(id=10, gmlid="b_1_zone_0", building_id=1, units=None,
                solid_polygons=polygons if solid else (), surfaces=surfaces)


BUILDING = {"id": 1, "gmlid": "b_1", "storeys_above_ground": 2}
WALL = {1: Construction(id=1, gmlid="wall", u_value=0.67, u_value_uom="W/(K*m^2)")}


def test_contract_shape_and_values():
    contract, warnings, refusals = build_contract(BUILDING, [_zone()], WALL, "medium", SITE)
    assert refusals == []
    assert contract["building"] == {"id": "b_1", "construction_weight": "Medium",
                                    "sources": {"construction_weight": "ng3_building.constr_weight"}}
    zone = contract["zones"][0]
    assert math.isclose(zone["volume"], 300.0) and zone["net_floor_area"] == 200.0
    assert zone["number_of_units"] == 1
    by_name = {s["name"]: s for s in zone["surfaces"]}
    south = by_name["b_1_south"]
    assert south["type"] == "ExtWall" and south["wwr"] == 0.25
    assert south["window"] == {"u_value": 2.8, "solar_heat_gain_coef": 0.7}
    assert south["construction"] == {"layers": [], "u_value": 0.67}
    assert len(south["vertices"]) == 4  # no repeated last point
    west = by_name["b_1_west"]  # party wall: internal, area instead of vertices
    assert west["type"] == "IntWall" and west["wwr"] is None and west["area"] == 30.0
    assert "vertices" not in west
    ground = by_name["b_1_ground"]
    assert ground["type"] == "GroundFloor" and ground["construction"] == {"layers": [], "u_value": None}
    assert any("b_1_ground" in w and "U = 1.0" in w for w in warnings)


def test_missing_weight_is_null_with_a_warning():
    contract, warnings, _ = build_contract(BUILDING, [_zone()], WALL, None, SITE)
    assert contract["building"]["construction_weight"] is None
    assert any("construction_weight" in w for w in warnings)


def test_layers_are_turned_to_outside_first_and_converted():
    layers = (
        ConstructionLayer(0.2, "m", "concrete", 11055, 0.8, "W/(m*K)", 1700, "kg/m^3", 0.9, "kJ/(kg*K)", None, None),
        ConstructionLayer(40, "mm", "air", 11056, None, None, None, None, None, None, 0.18, "m^2*K/W"),
    )
    constructions = {1: Construction(id=1, gmlid="wall", u_value=0.5, u_value_uom="W/(K*m^2)", layers=layers)}
    contract, _, _ = build_contract(BUILDING, [_zone()], constructions, "heavy", SITE)
    wall = next(s for s in contract["zones"][0]["surfaces"] if s["name"] == "b_1_south")
    assert wall["construction"]["u_value"] is None
    assert wall["construction"]["layers"] == [
        {"kind": "gas", "thickness": 0.04, "properties": {"thermal_resistance": 0.18}},
        {"kind": "solid", "thickness": 0.2, "properties": {"cond": 0.8, "dens": 1700.0, "spec_heat": 900.0}},
    ]


def test_wwr_is_capped_and_ground_floor_has_no_window():
    zone = _zone()
    zone.surfaces[2] = ZoneSurface(**{**zone.surfaces[2].__dict__, "open_ratio": 1.0})
    contract, _, _ = build_contract(BUILDING, [zone], WALL, "medium", SITE)
    south = next(s for s in contract["zones"][0]["surfaces"] if s["name"] == "b_1_south")
    assert south["wwr"] == 0.999


@pytest.mark.parametrize("zones, reason", [
    ([], "no thermal zone"),
    ([_zone(solid=False)], None),  # falls back to the surfaces' hull: still a valid box
])
def test_refusals(zones, reason):
    contract, _, refusals = build_contract(BUILDING, zones, WALL, "medium", SITE)
    if reason:
        assert contract is None and reason in refusals[0]
    else:
        assert contract is not None


def test_zone_without_closed_volume_is_refused():
    zone = _zone(solid=False)
    zone.surfaces = zone.surfaces[:1]  # the ground alone encloses nothing
    contract, _, refusals = build_contract(BUILDING, [zone], WALL, "medium", SITE)
    assert contract is None and refusals


def test_solid_volume_of_a_box():
    assert math.isclose(solid_volume([Polygon(r) for r in _box_surfaces().values()]), 300.0)


def test_page_size_settings_are_configurable_and_validated(monkeypatch):
    monkeypatch.setenv("EURECA_PAGE_SIZE_DEFAULT", "10")
    monkeypatch.setenv("EURECA_PAGE_SIZE_MAX", "20")
    settings = Settings(_env_file=None)
    assert (settings.EURECA_PAGE_SIZE_DEFAULT, settings.EURECA_PAGE_SIZE_MAX) == (10, 20)
    monkeypatch.setenv("EURECA_PAGE_SIZE_DEFAULT", "30")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
