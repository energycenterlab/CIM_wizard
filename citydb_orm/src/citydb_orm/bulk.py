"""Bulk paths that skip the ORM: psycopg 3 COPY and id reservation.

    ids = reserve_ids(engine, "cityobject_seq", len(rows))
    copy_rows(engine, "cityobject_genericattrib", ["attrname", "datatype", "realval", "cityobject_id"], rows)

Values go through COPY's text format: geometry columns take EWKT or hex EWKB text, as PostGIS parses them.
No domain rules run here; validate with the Pydantic schemas first when the data is not trusted.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from psycopg import sql
from sqlalchemy import Engine

from citydb_orm.db import raw_connection
from citydb_orm.models.base import SCHEMA


def copy_rows(engine: Engine, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]],
              schema: str = SCHEMA) -> int:
    """COPY rows into schema.table; returns the number of rows written. One transaction."""
    stmt = sql.SQL("COPY {}.{} ({}) FROM STDIN").format(
        sql.Identifier(schema), sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)))
    n = 0
    with raw_connection(engine) as conn, conn.cursor() as cur, cur.copy(stmt) as copy:
        for row in rows:
            copy.write_row(row)
            n += 1
    return n


def reserve_ids(engine: Engine, sequence: str, n: int, schema: str = SCHEMA) -> list[int]:
    """n values from a 3DCityDB sequence (cityobject_seq, surface_geometry_seq, ...), for rows written by COPY."""
    with raw_connection(engine) as conn:
        q = sql.SQL("select nextval({}) from generate_series(1, %s)").format(
            sql.Literal(f"{schema}.{sequence}"))
        return [r[0] for r in conn.execute(q, (n,))]
