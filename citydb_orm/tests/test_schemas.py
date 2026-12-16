"""Pydantic input contract and domain rules, without a database."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from citydb_orm.schemas._generated import (
    DymTimeseriesComponentCreate,
    Ng3BuildingPartitionCreate,
    Ng3LayeredConstructionCreate,
    Ng3ScheduleComponentCreate,
    Ng3ThematicSurfaceCreate,
)
from citydb_orm.schemas.building import BuildingIn, DynamizerIn, GenericAttributeIn
from citydb_orm.schemas.geometry import to_ewkt

SQUARE = "POLYGON Z ((0 0 0, 10 0 0, 10 0 10, 0 0 10, 0 0 0))"


def building(**kw):
    doc = {
        "gmlid": "B_TEST_1",
        "function": "1010",
        "year_of_construction": "1965-01-01",
        "measured_height": 18.5,
        "storeys_above_ground": 6,
        "energy": {"is_protected": False, "constr_weight": "heavy"},
        "boundary_surfaces": [{
            "objectclass_name": "BuildingWallSurface",
            "lod2_polygons": [SQUARE],
            "energy": {"total_surf_area": 100.0, "total_surf_area_uom": "m2", "azimuth": 180, "azimuth_uom": "deg",
                       "inclination": 90, "inclination_uom": "deg", "is_adiabatic": False},
            "openings": [{"objectclass_name": "BuildingWindow", "energy": {"area": 2.4, "area_uom": "m2"}}],
        }],
        "generic_attributes": [{"name": "height_source", "value": "lidar"}, {"name": "floors", "value": 6},
                               {"name": "volume", "value": 1800.0, "unit": "m3"}],
        "dynamizers": [{"attributeref": "//energy:demands/energy:EnergyDemand/energy:amount",
                        "starttime": "2025-01-01T00:00:00Z", "endtime": "2025-12-31T23:00:00Z",
                        "sensor": {"sensorid": "42", "servicetype": "CIM-TS EnergyPlus"}}],
    }
    doc.update(kw)
    return doc


def test_a_full_building_document_validates():
    b = BuildingIn.model_validate(building())
    assert b.objectclass_name == "Building"
    assert b.boundary_surfaces[0].lod2_polygons[0] == "SRID=32632;" + SQUARE
    assert [g.kind for g in b.generic_attributes] == ["string", "integer", "measure"]


def test_unknown_keys_are_refused():
    with pytest.raises(ValidationError, match="extra_forbidden"):
        BuildingIn.model_validate(building(height=3))


def test_column_lengths():
    with pytest.raises(ValidationError, match="at most 256"):
        BuildingIn.model_validate(building(gmlid="x" * 300))


def test_unknown_boundary_surface_class():
    doc = building()
    doc["boundary_surfaces"][0]["objectclass_name"] = "WallSurface"
    with pytest.raises(ValidationError, match="BuildingWallSurface"):
        BuildingIn.model_validate(doc)


@pytest.mark.parametrize("energy, message", [
    ({"total_surf_area": 100.0}, "needs its unit"),
    ({"total_surf_area": -1.0, "total_surf_area_uom": "m2"}, ">= 0"),
    ({"azimuth": 400, "azimuth_uom": "deg"}, "0..360"),
    ({"inclination": 190, "inclination_uom": "deg"}, "0..180"),
    ({"sky_view_factor": 1.4, "sky_view_factor_uom": "1"}, "0..1"),
])
def test_energy_ade_surface_rules(energy, message):
    with pytest.raises(ValidationError, match=message):
        Ng3ThematicSurfaceCreate.model_validate(energy)


def test_percent_ratio():
    Ng3LayeredConstructionCreate.model_validate({"glazing_ratio": 40, "glazing_ratio_uom": "%"})
    with pytest.raises(ValidationError, match="0..100"):
        Ng3LayeredConstructionCreate.model_validate({"glazing_ratio": 140, "glazing_ratio_uom": "%"})


def test_counts_and_repetitions():
    with pytest.raises(ValidationError, match=">= 0"):
        Ng3BuildingPartitionCreate.model_validate({"num_of_building_units": -2})
    with pytest.raises(ValidationError, match="at least 1"):
        Ng3ScheduleComponentCreate.model_validate({"repetitions": 0})


def test_time_order():
    with pytest.raises(ValidationError, match="year_of_construction must not be after year_of_demolition"):
        BuildingIn.model_validate(building(year_of_demolition="1950-01-01"))


def test_dynamizer_rules():
    ok = {"attributeref": "//x", "starttime": "2025-01-01", "endtime": "2025-02-01"}
    DynamizerIn.model_validate({**ok, "linktosensor_id": 5})
    with pytest.raises(ValidationError, match="exactly one data source"):
        DynamizerIn.model_validate(ok)
    with pytest.raises(ValidationError, match="exactly one data source"):
        DynamizerIn.model_validate({**ok, "linktosensor_id": 5, "dynamicdata_id": 7})
    with pytest.raises(ValidationError, match="must not be after"):
        DynamizerIn.model_validate({**ok, "linktosensor_id": 5, "endtime": "2024-01-01"})
    with pytest.raises(ValidationError, match="ISO 8601"):
        DynamizerIn.model_validate({**ok, "linktosensor_id": 5, "starttime": "January"})
    with pytest.raises(ValidationError, match="attributeref"):
        DynamizerIn.model_validate({"linktosensor_id": 5})


def test_timeseries_component_gap():
    DymTimeseriesComponentCreate.model_validate({"repetitions": 2, "additionalgap": "PT1H"})
    with pytest.raises(ValidationError, match="duration"):
        DymTimeseriesComponentCreate.model_validate({"repetitions": 2, "additionalgap": "1 hour"})


def test_generic_measure_needs_unit():
    with pytest.raises(ValidationError, match="unit"):
        GenericAttributeIn.model_validate({"name": "v", "value": 3.0, "kind": "measure"})


def test_geometry_inputs():
    assert to_ewkt("SRID=4326;POINT (7 45)") == "SRID=4326;POINT (7 45)"
    assert to_ewkt({"type": "Point", "coordinates": [1, 2, 3]}) == "SRID=32632;POINT Z (1 2 3)"
    import shapely

    wkb = shapely.to_wkb(shapely.Point(1, 2, 3), hex=True)
    assert to_ewkt(wkb) == "SRID=32632;POINT Z (1 2 3)"
    with pytest.raises(ValueError):
        to_ewkt("not a geometry")
