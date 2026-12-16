"""SQLAlchemy 2.0 + GeoAlchemy2 models of the 3DCityDB 4.x schema with Energy ADE 3.0 and Dynamizer ADE.

One mapped class per table (generated, see tools/generate.py). CityObject subclasses use joined-table
inheritance, so `session.get(CityObject, id)` returns a Building, a ThematicSurface, a DymDynamizer, ...
"""

from citydb_orm.models import objectclass as _objectclass  # noqa: F401  (registers the flush hook)
from citydb_orm.models._generated import *  # noqa: F403
from citydb_orm.models._generated import __all__ as _generated_all
from citydb_orm.models.base import SCHEMA, Base
from citydb_orm.models.objectclass import objectclass_id

__all__ = [*_generated_all, "Base", "SCHEMA", "objectclass_id"]
