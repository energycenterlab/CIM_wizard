"""Read-only SQLAlchemy engine for the 3DCityDB.

Every session runs with `default_transaction_read_only=on`, a statement
timeout, and `search_path=<CITYDB_SCHEMA>,public`. The SQL in app/citydb/
therefore names 3DCityDB tables without a schema prefix, and the gateway
cannot write even if the database role could.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import URL, Connection, Engine, create_engine

from app.settings import Settings


def build_engine(settings: Settings) -> Engine:
    url = URL.create(
        "postgresql+psycopg2",
        username=settings.CITYDB_USERNAME,
        password=settings.CITYDB_PASSWORD.get_secret_value(),
        host=settings.CITYDB_HOST,
        port=settings.CITYDB_PORT,
        database=settings.CITYDB_NAME,
    )
    session_options = " ".join(
        [
            "-c default_transaction_read_only=on",
            f"-c statement_timeout={settings.STATEMENT_TIMEOUT_MS}",
            f"-c search_path={settings.CITYDB_SCHEMA},public",
        ]
    )
    return create_engine(
        url,
        pool_size=settings.POOL_SIZE,
        max_overflow=settings.MAX_OVERFLOW,
        pool_pre_ping=True,
        pool_recycle=3600,
        connect_args={
            "options": session_options,
            "application_name": "citydb_gateway",
            "connect_timeout": settings.CONNECT_TIMEOUT_S,
        },
    )


def get_conn(request: Request) -> Iterator[Connection]:
    """FastAPI dependency: one pooled connection per request."""
    engine: Engine = request.app.state.engine
    with engine.connect() as conn:
        yield conn
