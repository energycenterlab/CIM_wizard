"""citydb_orm: SQLAlchemy 2.0 + GeoAlchemy2 models and Pydantic v2 schemas for 3DCityDB 4.x with the
CityGML Energy ADE 3.0 and the Dynamizer ADE.

    from citydb_orm import connect, session_factory
    from citydb_orm.models import Building
    from citydb_orm.repository import BuildingRepository

    engine = connect("postgresql://user:pw@host:5432/citydb", read_only=True)
    with session_factory(engine)() as s:
        print(BuildingRepository(s).read(42))
"""

from citydb_orm.db import citydb_version, connect, raw_connection, session_factory
from citydb_orm.models import extras as _extras  # noqa: F401
from citydb_orm.snapshot import CITYDB_VERSION, SRID

__version__ = "0.1.0.dev0"
__all__ = ["CITYDB_VERSION", "SRID", "citydb_version", "connect", "raw_connection", "session_factory"]
