"""Offline checks of the EnergyPlus IDF contract builder (the converter's middle layer)."""

import math

import pytest
from pydantic import ValidationError

from app.citydb.idf import (
    StoredBuilding,
    StoredConstruction,
    StoredLayer,
    StoredMaterial,
    StoredPolygon,
    StoredSurface,
    StoredWindow,
    StoredZone,
)
from app.idf.contract import build_model, contract
from app.idf.rings import normal_vector
from app.settings import Settings

CRS = {"srsName": "EPSG:32632", "epsg": 32632, "units": "metre"}
GROUND_Z = 240.0


def _ring(points, z0=GROUND_Z):
    shifted = [(x, y, z + z0) for x, y, z in points]
    return tuple(shifted + [shifted[0]])


def _box(x0=0.0, y0=0.0, size=10.0, bottom=0.0, top=3.0):
    """Outward-wound faces of a box: ground, roof and four walls."""
    x1, y1 = x0 + size, y0 + size
    return {
        "ground": (35, [(x0, y0, bottom), (x0, y1, bottom), (x1, y1, bottom), (x1, y0, bottom)]),
        "roof": (33, [(x0, y0, top), (x1, y0, top), (x1, y1, top), (x0, y1, top)]),
        "south": (34, [(x0, y0, bottom), (x1, y0, bottom), (x1, y0, top), (x0, y0, top)]),
        "east": (34, [(x1, y0, bottom), (x1, y1, bottom), (x1, y1, top), (x1, y0, top)]),
        "north": (34, [(x1, y1, bottom), (x0, y1, bottom), (x0, y1, top), (x1, y1, top)]),
        "west": (34, [(x0, y1, bottom), (x0, y0, bottom), (x0, y0, top), (x0, y1, top)]),
    }


class Factory:
    def __init__(self):
        self.next_id = 1000

    def id(self):
        self.next_id += 1
        return self.next_id

    def surface(self, gmlid, cls, points, **values):
        return StoredSurface(id=self.id(), gmlid=gmlid, objectclass_id=cls, lod_roots={2: self.id()},
                             polygons={2: (StoredPolygon(gmlid=f"{gmlid}_poly", is_xlink=False, ring=_ring(points)),)},
                             **values)

    def building(self, gmlid, zones_faces, building_id=None, construction_id=None, zone_values=None):
        """zones_faces: zone gml:id -> {name: (class, points, values)}."""
        building = StoredBuilding(id=building_id or self.id(), gmlid=gmlid, construction_id=construction_id, lod1_root=None)
        for zone_gmlid, faces in zones_faces.items():
            values = {"coincides_lod2": False, "coincides_lod3": False, "infiltration_rate": None,
                      "infiltration_uom": None, "construction_id": None, "lod1_root": None} | (zone_values or {})
            zone = StoredZone(id=self.id(), gmlid=zone_gmlid, **values)
            for name, (cls, points, values) in faces.items():
                surface = self.surface(f"{zone_gmlid}_{name}", cls, points, **values)
                building.surfaces[surface.id] = surface
                zone.boundary_ids.append(surface.id)
            building.zones.append(zone)
        return building


U_ONLY = StoredConstruction(id=1, gmlid="wall_u", objectclass_id=11051, u_value=0.5, u_value_uom="W/(K*m^2)",
                            g_value=None, g_value_uom=None, base_id=None)


def _one_zone(factory, gmlid="b_1", ratio=0.2, construction_id=1, **zone_values):
    faces = {}
    for name, (cls, points) in _box().items():
        values = {"construction_id": None if cls == 35 else construction_id}
        if cls in (33, 34):
            values.update(opening_ratio=ratio if name in ("south", "roof") else 0.0, opening_ratio_uom="unit interval")
        if name == "west":
            values["is_adiabatic"] = True
        faces[name] = (cls, points, values)
    return factory.building(gmlid, {f"{gmlid}_zone_0": faces}, zone_values=zone_values)


def _run(buildings, constructions=None, **options):
    stored = {b.id: b for b in buildings}
    model, log = build_model(stored, constructions or {}, CRS, order=list(stored), **options)
    return model, log


def test_contract_has_the_converter_shape():
    factory = Factory()
    building = _one_zone(factory, infiltration_rate=0.5, infiltration_uom="1/h")
    model, log = _run([building], {1: U_ONLY})
    doc = contract(model, "b_1")
    assert list(doc) == ["crs", "buildings", "constructions", "materials", "window_constructions"]
    b = doc["buildings"][0]
    assert b["id"] == "b_1" and b["lod"] == 2 and b["surface_path"] == "energy_ade_boundaries"
    assert b["ground_height"] == GROUND_Z
    assert b["zones"][0]["name"] == "b_1_zone_0" and b["zones"][0]["infiltration_ach"] == 0.5
    surfaces = {s["source_id"]: s for s in b["surfaces"]}
    ground = surfaces["b_1_zone_0_ground"]
    assert (ground["surface_type"], ground["boundary"], ground["construction"]) == ("Floor", "Ground", "DEFAULT_CONSTRUCTION")
    assert min(p[2] for s in b["surfaces"] for p in s["points"]) == 0.0  # lowered to the ground
    assert len(ground["points"]) == 4 and ground["area"] == 100.0
    west = surfaces["b_1_zone_0_west"]
    assert west["boundary"] == "Adiabatic" and west["is_adiabatic"] is True and west["windows"] == []
    assert surfaces["b_1_zone_0_south"]["construction"] == "wall_u"
    assert doc["materials"]["wall_u"] == {
        "name": "wall_u", "eplus": "Material:NoMass", "roughness": "MediumRough", "thermal_resistance": 2.0,
        "provenance": doc["materials"]["wall_u"]["provenance"]}
    assert doc["constructions"]["wall_u"]["layers"] == ["wall_u"]
    assert doc["constructions"]["DEFAULT_CONSTRUCTION"]["layers"] == ["DEFAULT_OPAQUE"]
    assert doc["materials"]["DEFAULT_OPAQUE"]["thickness"] == 0.1
    assert set(doc["window_constructions"]) == {"DEFAULT_WINDOW"}
    assert "is_adiabatic" not in surfaces["b_1_zone_0_roof"]  # None fields are dropped, as in the converter
    assert log.lines("b_1") == []


def test_lod2_window_is_the_surface_shrunk_to_the_ratio():
    factory = Factory()
    model, _ = _run([_one_zone(factory, ratio=0.25)], {1: U_ONLY})
    surfaces = {s.source_id: s for s in model.buildings[0].surfaces}
    south = surfaces["b_1_zone_0_south"]
    (window,) = south.windows
    assert window.source_id == "b_1_zone_0_south_win" and window.source == "wwr" and window.wwr == 0.25
    assert math.isclose(window.area, 0.25 * south.area)
    assert window.construction == "DEFAULT_WINDOW"
    assert surfaces["b_1_zone_0_roof"].windows  # a roof ratio gives a skylight
    assert surfaces["b_1_zone_0_north"].windows == []  # ratio 0: opaque


def test_ratio_above_the_cap_is_drawn_at_095_with_a_warning():
    factory = Factory()
    model, log = _run([_one_zone(factory, ratio=0.99)], {1: U_ONLY})
    south = next(s for s in model.buildings[0].surfaces if s.source_id == "b_1_zone_0_south")
    assert math.isclose(south.windows[0].area, round(0.95 * south.area, 3), rel_tol=1e-3)
    assert south.windows[0].wwr == 0.99
    assert any("above 0.95" in line for line in log.lines("b_1"))


def _stacked(factory, gmlid="b_2"):
    """Two zones one above the other; both copies of the slab wound upward, as Torino stores them."""
    low = _box(bottom=0.0, top=3.0)
    high = _box(bottom=3.0, top=6.0)
    slab_up = [(0, 0, 3.0), (10, 0, 3.0), (10, 10, 3.0), (0, 10, 3.0)]
    lower = {name: (cls, pts, {}) for name, (cls, pts) in low.items() if name != "roof"}
    lower["slab"] = (32, slab_up, {})
    upper = {name: (cls, pts, {}) for name, (cls, pts) in high.items() if name != "ground"}
    upper["slab"] = (32, slab_up, {})
    return factory.building(gmlid, {f"{gmlid}_zone_0": lower, f"{gmlid}_zone_1": upper})


@pytest.mark.parametrize("mode", ["fast", "detailed"])
def test_stacked_zones_slab_is_rewound_and_typed_per_zone(mode):
    factory = Factory()
    model, log = _run([_stacked(factory)], detailed_interior=mode == "detailed")
    surfaces = {s.source_id: s for s in model.buildings[0].surfaces}
    lower, upper = surfaces["b_2_zone_0_slab"], surfaces["b_2_zone_1_slab"]
    assert lower.surface_type == "Ceiling" and upper.surface_type == "Floor"
    assert normal_vector(upper.points)[2] < 0 < normal_vector(lower.points)[2]
    assert lower.zone == "b_2_zone_0" and upper.zone == "b_2_zone_1"
    if mode == "fast":
        assert lower.boundary == upper.boundary == "Adiabatic"
    else:
        assert (lower.boundary, lower.boundary_object) == ("Surface", "b_2_zone_1_slab")
        assert (upper.boundary, upper.boundary_object) == ("Surface", "b_2_zone_0_slab")
    assert [line for line in log.lines("b_2") if "re-wound" in line] == [
        "surface b_2_zone_1_slab: stored winding points into zone b_2_zone_1; re-wound to point out of it (INPUT_GUIDE A7)"]


def test_layers_materials_reverse_and_unit_conversion():
    factory = Factory()
    plaster = StoredMaterial(id=1, gmlid="plaster", objectclass_id=11055, conductivity=500.0, conductivity_uom="mW/(m*K)",
                             density=1.3, density_uom="g/cm3", specific_heat=50.0, specific_heat_uom="J/(kg*K)",
                             r_value=None, r_value_uom=None, is_ventilated=None)
    gap = StoredMaterial(id=2, gmlid="gap", objectclass_id=11056, conductivity=None, conductivity_uom=None,
                         density=None, density_uom=None, specific_heat=None, specific_heat_uom=None,
                         r_value=0.17, r_value_uom="m^2*K/W", is_ventilated=False)
    base = StoredConstruction(
        id=5, gmlid="slab", objectclass_id=11051, u_value=None, u_value_uom=None, g_value=None, g_value_uom=None,
        base_id=None, layers=(StoredLayer(id=1, gmlid="l1", thickness=25.0, thickness_uom="mm", material=plaster),
                              StoredLayer(id=2, gmlid=None, thickness=0.03, thickness_uom="m", material=gap)))
    reverse = StoredConstruction(id=6, gmlid="slab_rev", objectclass_id=11052, u_value=None, u_value_uom=None,
                                 g_value=None, g_value_uom=None, base_id=5)
    building = _one_zone(factory, construction_id=6)
    model, log = _run([building], {5: base, 6: reverse})
    doc = contract(model, "b_1")
    assert doc["constructions"]["slab_rev"]["layers"] == ["slab_Layer_2_gap", "l1_plaster"]
    assert doc["constructions"]["slab_rev"]["source"] == "citygml_layers"
    plaster_material = doc["materials"]["l1_plaster"]
    assert plaster_material["thickness"] == 0.025 and plaster_material["conductivity"] == 0.5
    assert plaster_material["density"] == 1300.0
    assert plaster_material["specific_heat"] == 900.0  # below the IDD minimum of 100: default
    assert plaster_material["provenance"]["specific_heat"]["status"] == "invalid"
    assert doc["materials"]["slab_Layer_2_gap"] == {
        "name": "slab_Layer_2_gap", "eplus": "Material:AirGap", "thermal_resistance": 0.17,
        "provenance": doc["materials"]["slab_Layer_2_gap"]["provenance"]}
    assert any("breaks the EnergyPlus minimum" in line for line in log.lines("b_1"))


def test_unknown_uom_falls_to_the_default_construction_with_a_warning():
    factory = Factory()
    bad = StoredConstruction(id=1, gmlid="bad", objectclass_id=11051, u_value=0.5, u_value_uom="BTU",
                             g_value=None, g_value_uom=None, base_id=None)
    model, log = _run([_one_zone(factory)], {1: bad})
    assert {s.construction for s in model.buildings[0].surfaces} == {"DEFAULT_CONSTRUCTION"}
    assert any("unit 'BTU' is not accepted" in line for line in log.lines("b_1"))


def test_dented_outdoor_wall_is_cut_into_convex_pieces():
    factory = Factory()
    faces = {name: (cls, pts, {}) for name, (cls, pts) in _box(size=12.0, top=5.0).items()}
    # an L-shaped south wall: 12 m wide, 5 m high on the left 7 m, 3 m on the right
    faces["south"] = (34, [(0, 0, 0), (12, 0, 0), (12, 0, 3), (7, 0, 3), (7, 0, 5), (0, 0, 5)],
                      {"opening_ratio": 0.2, "opening_ratio_uom": "unit interval"})
    building = factory.building("b_3", {"b_3_zone_0": faces})
    model, _ = _run([building])
    pieces = [s for s in model.buildings[0].surfaces if s.source_id == "b_3_zone_0_south"]
    assert [s.name for s in pieces] == ["b_3_zone_0_south_part1", "b_3_zone_0_south_part2"]
    assert math.isclose(sum(s.area for s in pieces), 50.0)
    assert all(len(s.windows) == 1 and s.windows[0].source_id == f"{s.name}_win" for s in pieces)


def test_lod3_window_and_its_glazing():
    factory = Factory()
    building = _one_zone(factory, ratio=0.0)
    south = next(s for s in building.surfaces.values() if s.gmlid == "b_1_zone_0_south")
    for surface in building.surfaces.values():  # every boundary also has LoD3 geometry -> LoD3
        surface.lod_roots[3] = factory.id()
        surface.polygons[3] = surface.polygons[2]
    window_ring = _ring([(2, 0, 1), (2, 0, 2), (4, 0, 2), (4, 0, 1)])  # wound against the wall
    south.windows = (StoredWindow(id=1, gmlid="win_1", construction_id=9,
                                  polygons=(StoredPolygon(gmlid=None, is_xlink=False, ring=window_ring),)),)
    glass = StoredConstruction(id=9, gmlid="glass", objectclass_id=11051, u_value=1.3, u_value_uom="W/(K*m^2)",
                               g_value=None, g_value_uom=None, base_id=None,
                               transmittances=(("solar", 60.0, "%"), ("visible", 0.7, "unit interval")))
    model, log = _run([building], {9: glass})
    surface = next(s for s in model.buildings[0].surfaces if s.source_id == "b_1_zone_0_south")
    assert model.buildings[0].lod == 3
    (window,) = surface.windows
    assert window.source_id == "win_1" and window.source == "explicit" and window.area == 2.0
    assert normal_vector(window.points)[1] < 0  # re-wound to face south like its wall
    assert model.window_constructions["glass"].shgc == 0.6
    assert model.window_constructions["glass"].visible_transmittance == 0.7
    assert any("re-wound to face the same way" in line for line in log.lines("b_1"))


def test_lod1_sole_zone_owns_the_solid_and_its_construction():
    factory = Factory()
    polygons = tuple(StoredPolygon(gmlid=None, is_xlink=False, ring=_ring(points)) for _, points in _box().values())
    building = StoredBuilding(id=1, gmlid="b_7", construction_id=None, lod1_root=50, lod1_root_gmlid="b_7_solid",
                              lod1_polygons=polygons)
    building.zones.append(StoredZone(id=2, gmlid="b_7_zone", coincides_lod2=False, coincides_lod3=False,
                                     infiltration_rate=None, infiltration_uom=None, construction_id=1, lod1_root=None))
    model, log = _run([building], {1: U_ONLY})
    result = model.buildings[0]
    assert (result.lod, result.surface_path) == (1, "raw_solid_fallback")
    kinds = sorted((s.surface_type, s.boundary) for s in result.surfaces)
    assert kinds == [("Floor", "Ground"), ("Roof", "Outdoors")] + [("Wall", "Outdoors")] * 4
    assert {s.construction for s in result.surfaces} == {"wall_u"}  # from the zone (LoD1 faces own none)
    assert result.surfaces[0].source_id == "b_7_solid_Polygon_1" and result.surfaces[0].type_name == "classified"
    assert all(s.windows == [] for s in result.surfaces)  # LoD1 has no windows
    assert log.lines("b_7") == []


def test_building_without_zones_gets_no_contract():
    factory = Factory()
    building = factory.building("b_4", {})
    model, log = _run([building])
    assert model.buildings[0].surfaces == []
    assert model.buildings[0].provenance["skipped"] == "no readable surface (surface_path=none)"
    assert log.lines("b_4") == ["building b_4: no IDF written; no readable surface (surface_path=none)"]


def test_neighbour_faces_cast_shadow_on_the_receiver_only():
    factory = Factory()
    receiver = _one_zone(factory, gmlid="b_1")
    near = factory.building("b_5", {"b_5_zone_0": {n: (c, p, {}) for n, (c, p) in _box(x0=20.0).items()}})
    far = factory.building("b_6", {"b_6_zone_0": {n: (c, p, {}) for n, (c, p) in _box(x0=200.0).items()}})
    model, _ = _run([receiver, near, far], {1: U_ONLY}, receivers=["b_1"], neighbour_distance=30.0)
    shading = model.building("b_1").shading
    assert {face.neighbour for face in shading} == {"b_5"}
    assert len(shading) == 5  # walls and roof; the ground floor is not Outdoors
    assert model.building("b_5").shading is None
    assert "shading" in contract(model, "b_1")["buildings"][0]
    assert "shading" not in contract(model, "b_5")["buildings"][0]


def test_idf_page_size_default_must_fit_the_maximum():
    with pytest.raises(ValidationError):
        Settings(IDF_PAGE_SIZE_DEFAULT=300, IDF_PAGE_SIZE_MAX=200)
