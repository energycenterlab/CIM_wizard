"""Fixtures.

db tests: CITYDB_TEST_URL points at a THROWAWAY 3DCityDB 4.x (e.g. the 3dcitydb/3dcitydb-pg:4.4.2 image,
SRID 32632). The fixture adds the Energy ADE and Dynamizer ADE tables from the models (not with the ADE
Manager, so there are no ADE-aware delete functions) and registers their object classes from the snapshot.
live tests: CITYDB_LIVE_URL, read-only.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import insert, select

from citydb_orm import connect, session_factory
from citydb_orm.models import Base, t_ade, t_objectclass
from citydb_orm.snapshot import load

ADE_PREFIXES = ("ng3_", "dym_")


@pytest.fixture(scope="session")
def engine():
    url = os.environ.get("CITYDB_TEST_URL")
    if not url:
        pytest.skip("CITYDB_TEST_URL not set")
    eng = connect(url)
    snap = load()
    with eng.begin() as conn:
        if conn.execute(select(t_ade.c.id).limit(1)).first() is None:
            for a in snap["ade"]:
                conn.execute(insert(t_ade).values(id=a["id"], adeid=a["adeid"], name=a["name"],
                                                  version=a["version"], db_prefix=a["db_prefix"]))
            have = set(conn.execute(select(t_objectclass.c.id)).scalars())
            rows = [o for o in snap["objectclass"] if o["id"] not in have]
            while rows:  # superclasses (and base classes) first
                ready = [o for o in rows if {o["superclass_id"], o["baseclass_id"]} <= have | {None}]
                if not ready:
                    raise RuntimeError(f"object classes with missing superclasses: {[o['id'] for o in rows]}")
                for o in ready:
                    conn.execute(insert(t_objectclass).values(**o))
                    have.add(o["id"])
                rows = [o for o in rows if o["id"] not in have]
        tables = [t for name, t in Base.metadata.tables.items() if t.name.startswith(ADE_PREFIXES)]
        Base.metadata.create_all(conn, tables=tables)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    """A session whose work is rolled back at the end of the test."""
    with engine.connect() as conn:
        trans = conn.begin()
        s = session_factory(engine)(bind=conn, join_transaction_mode="create_savepoint")
        try:
            yield s
        finally:
            s.close()
            trans.rollback()


@pytest.fixture(scope="session")
def live_engine():
    url = os.environ.get("CITYDB_LIVE_URL")
    if not url:
        pytest.skip("CITYDB_LIVE_URL not set")
    eng = connect(url, read_only=True, statement_timeout_ms=30000)
    yield eng
    eng.dispose()
