"""The generated mapping, without a database."""

from __future__ import annotations

import typing
import warnings

from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import configure_mappers

from citydb_orm.models import (
    POLYMORPHIC_TABLES,
    TABLE_CLASSES,
    Base,
    Building,
    CityObject,
    DymAtomicTimeseries,
    DymTimeseries,
    Ng3Device,
    Ng3SolarCollector,
    Opening,
    ThematicSurface,
)
from citydb_orm.schemas._generated import SCHEMAS
from citydb_orm.schemas.building import BoundarySurfaceClass, OpeningClass
from citydb_orm.snapshot import load


def test_every_table_is_mapped_without_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        configure_mappers()
    assert set(TABLE_CLASSES) == set(load()["tables"]) == set(SCHEMAS)


def test_inheritance_chains():
    assert Building.__mro__[1] is CityObject
    assert issubclass(Ng3SolarCollector, Ng3Device) and issubclass(Ng3Device, CityObject)
    assert issubclass(DymAtomicTimeseries, DymTimeseries) and issubclass(DymTimeseries, CityObject)
    assert {"building", "thematic_surface", "ng3_building_partition", "dym_dynamizer"} <= POLYMORPHIC_TABLES
    assert "ng3_building" not in POLYMORPHIC_TABLES  # a hook, not a class


def test_objectclass_id_is_one_attribute_across_tables():
    cols = Building.__mapper__.attrs["objectclass_id"].columns
    assert {c.table.name for c in cols} == {"building", "cityobject"}
    assert {c.table.name for c in Ng3SolarCollector.__mapper__.attrs["objectclass_id"].columns} == {
        "ng3_solar_collector", "ng3_device", "cityobject"}


def test_subclass_column_with_an_inherited_name_is_kept_apart():
    assert Ng3SolarCollector.__mapper__.attrs["solar_collector_type"].columns[0].table.name == "ng3_solar_collector"
    assert Ng3SolarCollector.__mapper__.attrs["type"].columns[0].table.name == "ng3_device"


def test_ade_hooks_are_one_to_one():
    assert Building.ng3_building.property.uselist is False
    assert "delete-orphan" in Building.ng3_building.property.cascade
    assert CityObject.ng3_cityobject.property.uselist is False
    assert CityObject.dym_cityobject.property.uselist is False


def test_discriminator_reads_objectclass_tablename():
    sql = str(select(CityObject).compile(dialect=postgresql.dialect()))
    assert "citydb.objectclass.tablename" in sql


def test_python_types():
    b = Building(storeys_above_ground=3, class_="residential")
    assert b.class_ == "residential"
    assert Building.__table__.c.class_.name == "class"
    assert type(Building.__table__.c.storeys_above_ground.type).__name__ == "IntNumeric"


def test_literals_match_the_object_classes():
    concrete = lambda cls: {c for c in cls.__citydb_classes__ if not c.startswith(("_", "Abstract"))}  # noqa: E731
    assert set(typing.get_args(BoundarySurfaceClass)) == concrete(ThematicSurface)
    assert set(typing.get_args(OpeningClass)) == concrete(Opening)


def test_default_object_classes():
    assert Building.__citydb_default_class__ == "Building"
    assert ThematicSurface.__citydb_default_class__ is None  # many concrete classes: must be named
    assert CityObject.__citydb_default_class__ is None


def test_metadata_schema():
    assert {t.schema for t in Base.metadata.tables.values()} == {"citydb"}
