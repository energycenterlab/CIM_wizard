"""Engines and sessions (psycopg 3 driver), and the raw-connection escape hatch."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from sqlalchemy import URL, Engine, create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from citydb_orm.models.base import SCHEMA


def connect(url: str | URL, *, schema: str = SCHEMA, read_only: bool = False,
            statement_timeout_ms: int | None = None, application_name: str = "citydb_orm",
            **engine_kw: Any) -> Engine:
    """Engine for a 3DCityDB 4.x database.

    url: "postgresql://user:password@host:port/db" (the psycopg 3 driver is selected).
    schema: the citydb schema; any other name than "citydb" is reached through a schema_translate_map.
    read_only: every transaction is READ ONLY, at the server.
    """
    url = make_url(url)
    if url.drivername in ("postgresql", "postgres"):
        url = url.set(drivername="postgresql+psycopg")
    options = [f"-c search_path={schema},citydb_pkg,public"]
    if read_only:
        options.append("-c default_transaction_read_only=on")
    if statement_timeout_ms:
        options.append(f"-c statement_timeout={statement_timeout_ms}")
    connect_args = {"options": " ".join(options), "application_name": application_name,
                    **engine_kw.pop("connect_args", {})}
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True, **engine_kw)
    if schema != SCHEMA:
        engine = engine.execution_options(schema_translate_map={SCHEMA: schema})
    return engine


def session_factory(engine: Engine, **kw: Any) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False, **kw)


@contextmanager
def raw_connection(engine: Engine) -> Iterator[psycopg.Connection]:
    """The pooled psycopg 3 connection under an engine, for COPY and other bulk work.

    Commits when the block ends without error, rolls back otherwise."""
    pooled = engine.raw_connection()
    try:
        conn: psycopg.Connection = pooled.driver_connection  # type: ignore[assignment]
        yield conn
        conn.commit()
    except BaseException:
        pooled.driver_connection.rollback()
        raise
    finally:
        pooled.close()


def citydb_version(engine: Engine) -> str:
    with engine.connect() as conn:
        return conn.exec_driver_sql("select version from citydb_pkg.citydb_version()").scalar_one()
