"""objectclass_id of new objects, resolved by class name at flush.

Object class ids of the CityGML core are fixed in 3DCityDB 4.x, but ADE classes get their ids when the ADE
is registered, so they differ between databases. New objects therefore name their class
(`obj.objectclass_name`, or the mapped class's `__citydb_default_class__`), and the id is looked up in the
target database's `objectclass` table, once per engine.
"""

from __future__ import annotations

import weakref

from sqlalchemy import Connection, Engine, event, select
from sqlalchemy.orm import Session

from citydb_orm.models._generated import t_objectclass

_cache: weakref.WeakKeyDictionary[Engine, dict[tuple[str, str | None], int]] = weakref.WeakKeyDictionary()


def objectclass_id(conn: Connection | Session, classname: str, table: str | None = None) -> int:
    """Id of the object class `classname` (stored in `table`, when given) in the connected database."""
    if isinstance(conn, Session):
        conn = conn.connection()
    ids = _cache.setdefault(conn.engine, {})
    key = (classname, table)
    if key not in ids:
        q = select(t_objectclass.c.id).where(t_objectclass.c.classname == classname)
        if table:
            q = q.where(t_objectclass.c.tablename == table)
        found = conn.execute(q).scalars().all()
        if len(found) != 1:
            where = f" in table {table}" if table else ""
            raise LookupError(f"object class {classname!r}{where}: {len(found)} matches in this database")
        ids[key] = found[0]
    return ids[key]


@event.listens_for(Session, "before_flush")
def _fill_objectclass_ids(session: Session, flush_context, instances) -> None:
    for obj in session.new:
        cls = type(obj)
        if not hasattr(cls, "__citydb_classes__") or "objectclass_id" not in cls.__mapper__.attrs:
            continue
        if obj.objectclass_id is not None:
            continue
        name = obj.objectclass_name or cls.__citydb_default_class__
        if name is None:
            raise ValueError(f"{cls.__name__}: set objectclass_id or objectclass_name, one of "
                             f"{[c for c in cls.__citydb_classes__ if not c.startswith(('_', 'Abstract'))]}")
        obj.objectclass_id = objectclass_id(session.connection(), name, cls.__table__.name)
