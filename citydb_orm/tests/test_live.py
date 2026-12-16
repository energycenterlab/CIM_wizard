"""Read-only checks against a real 3DCityDB 4.x (CITYDB_LIVE_URL): the models match the stored data."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from citydb_orm import citydb_version
from citydb_orm.models import CityObject, Ng3Building
from citydb_orm.repository import BuildingRepository
from citydb_orm.schemas.building import BuildingOut

pytestmark = pytest.mark.live


def test_version(live_engine):
    assert citydb_version(live_engine).startswith("4.")


def test_read_buildings_with_energy_data(live_engine):
    from citydb_orm import session_factory

    with session_factory(live_engine)() as s:
        ids = s.scalars(select(Ng3Building.id).order_by(Ng3Building.id).limit(5)).all()
        if not ids:
            pytest.skip("no Energy ADE buildings")
        repo = BuildingRepository(s)
        for i in ids:
            out = repo.read(i)
            assert isinstance(out, BuildingOut) and out.ng3_building is not None
            assert out.boundary_surfaces, "buildings with energy data have boundary surfaces"


def test_polymorphic_sample(live_engine):
    """Each loaded object is the class of its objectclass.tablename (CityObject for unmapped ones)."""
    from citydb_orm import session_factory
    from citydb_orm.models import POLYMORPHIC_TABLES, ObjectClass

    with session_factory(live_engine)() as s:
        tables = dict(s.execute(select(ObjectClass.id, ObjectClass.tablename)).all())
        objs = s.scalars(select(CityObject).order_by(CityObject.id.desc()).limit(300)).all()
        assert objs
        for o in objs:
            want = tables[o.objectclass_id] if tables[o.objectclass_id] in POLYMORPHIC_TABLES else "cityobject"
            assert type(o).__table__.name == want, (o.id, o.objectclass_id)
