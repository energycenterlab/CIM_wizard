"""DB -> ORM -> Pydantic -> DB round trips on a throwaway 3DCityDB 4.x (CITYDB_TEST_URL)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from citydb_orm.bulk import copy_rows, reserve_ids
from citydb_orm.models import (
    Building,
    CityObject,
    CityObjectGenericAttrib,
    DymDynamizer,
    Ng3Building,
    ThematicSurface,
    objectclass_id,
)
from citydb_orm.repository import BuildingRepository, CityObjectRepository
from citydb_orm.schemas.building import BuildingIn, BuildingOut

pytestmark = pytest.mark.db

SQUARE = "POLYGON Z ((395000 4990000 240, 395010 4990000 240, 395010 4990000 250, 395000 4990000 250, 395000 4990000 240))"


def doc(**kw) -> BuildingIn:
    d = {
        "gmlid": "B_RT_1", "name": "round trip", "function": "1010", "measured_height": 10.0,
        "measured_height_unit": "m", "storeys_above_ground": 3,
        "energy": {"is_protected": True, "constr_weight": "heavy", "attic_thm_status": "heated"},
        "boundary_surfaces": [{
            "objectclass_name": "BuildingWallSurface", "lod2_polygons": [SQUARE],
            "energy": {"total_surf_area": 100.0, "total_surf_area_uom": "m2", "azimuth": 180.0,
                       "azimuth_uom": "deg", "is_adiabatic": False},
            "openings": [{"objectclass_name": "BuildingWindow", "energy": {"area": 2.4, "area_uom": "m2"}}],
        }, {"objectclass_name": "PartyWallSurface"}],
        "generic_attributes": [{"name": "source", "value": "test"}, {"name": "floors", "value": 3},
                               {"name": "volume", "value": 900.5, "unit": "m3"}],
        "dynamizers": [{"attributeref": "//bldg:measuredHeight", "starttime": "2025-01-01",
                        "endtime": "2025-12-31", "sensor": {"sensorid": "7", "servicetype": "CIM-TS test"}}],
        "building_parts": [{"gmlid": "B_RT_1_P1", "objectclass_name": "BuildingPart", "storeys_above_ground": 2}],
    }
    d.update(kw)
    return BuildingIn.model_validate(d)


def test_building_document_round_trip(session):
    repo = BuildingRepository(session)
    bid = repo.add(doc()).id
    session.expunge_all()

    out = repo.read(bid)
    assert isinstance(out, BuildingOut)
    assert out.gmlid == "B_RT_1" and out.storeys_above_ground == 3 and out.measured_height == 10.0
    assert out.objectclass_id == objectclass_id(session, "Building", "building")
    assert out.ng3_building.is_protected is True and out.ng3_building.constr_weight == "heavy"
    wall, party = sorted(out.boundary_surfaces, key=lambda s: s.id)
    assert wall.objectclass_id == objectclass_id(session, "BuildingWallSurface")
    assert party.objectclass_id == objectclass_id(session, "PartyWallSurface")      # an Energy ADE class
    assert wall.ng3_thematic_surface.total_surf_area == 100.0
    assert wall.lod2_polygons == ["SRID=32632;" + SQUARE]
    assert wall.openings[0].ng3_opening.area == 2.4
    assert {g.name: g.value for g in out.generic_attributes} == {"source": "test", "floors": 3, "volume": 900.5}
    assert out.dynamizers[0].linktosensor.sensorid == "7"
    assert out.dynamizers[0].attributeref == "//bldg:measuredHeight"
    assert [p.gmlid for p in out.building_parts] == ["B_RT_1_P1"]
    assert out.envelope is not None and out.envelope.startswith("SRID=32632;POLYGON")

    # ... and back into the database through the output document
    again = out.model_dump(include={"name", "function", "measured_height", "measured_height_unit",
                                    "storeys_above_ground"})
    b2 = repo.add(BuildingIn.model_validate({**again, "gmlid": "B_RT_2"}), envelope=False)
    assert session.get(Building, b2.id).measured_height == 10.0


def test_polymorphic_loading(session):
    bid = BuildingRepository(session).add(doc()).id
    session.expunge_all()
    obj = session.get(CityObject, bid)
    assert type(obj) is Building
    kinds = {type(o).__name__ for o in session.scalars(
        select(CityObject).where(CityObject.gmlid.is_(None) | CityObject.gmlid.like("B_RT_%")))}
    assert {"Building", "ThematicSurface", "Opening", "DymDynamizer"} <= kinds


def test_spatial_query_and_gmlid(session):
    repo = BuildingRepository(session)
    b = repo.add(doc())
    hits = repo.within((394990, 4989990, 395020, 4990010))
    assert b.id in {h.id for h in hits}
    assert repo.within((0, 0, 1, 1)) == []
    # the same box in WGS 84 (UTM 32N -> lon/lat)
    lonlat = session.execute(select(func.ST_AsText(func.ST_Transform(
        func.ST_SetSRID(func.ST_MakePoint(395005, 4990005), 32632), 4326)))).scalar_one()
    lon, lat = map(float, lonlat[6:-1].split())
    assert b.id in {h.id for h in repo.within((lon - 1e-3, lat - 1e-3, lon + 1e-3, lat + 1e-3), srid=4326)}
    assert repo.by_gmlid("B_RT_1").id == b.id


def test_upsert_and_delete(session):
    repo = BuildingRepository(session)
    plain = doc(energy=None, dynamizers=[], boundary_surfaces=[], building_parts=[])  # core rows only
    b1 = repo.add(plain)
    b2 = repo.upsert(plain.model_copy(update={"name": "replaced"}))
    assert b2.id != b1.id and session.get(Building, b1.id) is None
    assert repo.by_gmlid("B_RT_1").name == "replaced"
    assert repo.delete(b2.id) == [b2.id]
    assert session.scalar(select(func.count()).select_from(CityObjectGenericAttrib)
                          .where(CityObjectGenericAttrib.cityobject_id == b2.id)) == 0


def test_hook_cascade_in_the_orm(session):
    b = BuildingRepository(session).add(doc())
    session.delete(b.ng3_building)
    session.flush()
    assert session.get(Ng3Building, b.id) is None


def test_thematic_surface_needs_a_class_name(session):
    session.add(ThematicSurface())
    with pytest.raises(ValueError, match="BuildingWallSurface"):
        session.flush()


def test_dynamizer_attached_to_any_cityobject(session):
    from citydb_orm.repository import add_dynamizer
    from citydb_orm.schemas.building import DynamizerIn

    b = BuildingRepository(session).add(doc(dynamizers=[]))
    add_dynamizer(b, DynamizerIn(attributeref="//x", linktosensor_id=None, sensor={"sensorid": "9"}))
    session.flush()
    session.expire_all()
    assert [d.linktosensor.sensorid for d in session.get(Building, b.id).dynamizer_list] == ["9"]
    assert CityObjectRepository(session, DymDynamizer).get(session.get(Building, b.id).dynamizer_list[0].id)


def test_bulk_copy(engine):
    from citydb_orm import session_factory
    from citydb_orm.models import GenericCityObject

    with session_factory(engine)() as s:              # committed: COPY runs on another connection
        co = GenericCityObject(gmlid="BULK_TEST")
        s.add(co)
        s.commit()
        co_id = co.id
    try:
        ids = reserve_ids(engine, "cityobject_genericatt_seq", 3)
        assert len(set(ids)) == 3
        n = copy_rows(engine, "cityobject_genericattrib",
                      ["id", "attrname", "datatype", "realval", "cityobject_id"],
                      [(i, "bulk", 3, 1.5 * k, co_id) for k, i in enumerate(ids)])
        assert n == 3
        with session_factory(engine)() as s:
            vals = s.scalars(select(CityObjectGenericAttrib.realval).where(CityObjectGenericAttrib.id.in_(ids))
                             .order_by(CityObjectGenericAttrib.id)).all()
            assert vals == [0.0, 1.5, 3.0]
    finally:
        with session_factory(engine)() as s:
            CityObjectRepository(s).delete(co_id)
            s.commit()
