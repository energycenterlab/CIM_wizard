"""Declarative base and column types shared by the generated models.

All tables live in the schema named by SCHEMA ("citydb", the 3DCityDB 4.x default). A database that uses
another schema is reached with `citydb_orm.connect(..., schema="other")`, which installs a
`schema_translate_map`; the models themselves never change.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import MetaData, Numeric, TypeDecorator
from sqlalchemy.orm import DeclarativeBase

SCHEMA = "citydb"

NAMING = {"pk": "%(table_name)s_pk", "fk": "%(table_name)s_%(column_0_name)s_fk", "uq": "%(table_name)s_%(column_0_name)s_uq"}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING)

    objectclass_name = None  # type: str | None
    """Not a column. Class name (objectclass.classname) to store a new object as, e.g. "BuildingWallSurface";
    resolved to objectclass_id at flush. Needed when the table stores several classes and has no default."""


class NumericFlag(TypeDecorator):
    """3DCityDB 4.x stores booleans as NUMERIC 0/1 (is_solid, is_heated, ...). Python sees bool."""

    impl = Numeric
    cache_ok = True

    def process_bind_param(self, value: Any, dialect) -> int | None:
        return None if value is None else int(bool(value))

    def process_result_value(self, value: Any, dialect) -> bool | None:
        return None if value is None else bool(value)


class IntNumeric(TypeDecorator):
    """NUMERIC(p, 0) (building.storeys_above_ground, ...). Python sees int."""

    impl = Numeric
    cache_ok = True

    def process_bind_param(self, value: Any, dialect) -> int | None:
        return None if value is None else int(value)

    def process_result_value(self, value: Any, dialect) -> int | None:
        return None if value is None else int(value)


class FloatNumeric(TypeDecorator):
    """NUMERIC without scale (measures, ratios). Python sees float, not Decimal."""

    impl = Numeric
    cache_ok = True

    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, asdecimal=False, **kw)
