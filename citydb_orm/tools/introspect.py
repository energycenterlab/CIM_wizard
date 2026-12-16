"""Snapshot a 3DCityDB 4.x schema (with its ADEs) to JSON, the input of tools/generate.py.

    python tools/introspect.py src/citydb_orm/snapshot/citydb_v4.json [--schema citydb]

Connection: the CITYDB_URL environment variable (postgresql://user:pass@host:port/db), or the libpq
variables (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE). The session is read-only. The snapshot holds
structure only (tables, columns, defaults, keys, foreign keys, object classes, ADEs, SRID): no row data
and no credentials.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import psycopg


def snapshot(conn: psycopg.Connection, schema: str) -> dict:
    def q(sql: str, *args):
        return conn.execute(sql, args).fetchall()

    out: dict = {"schema": schema, "tables": {}, "fks": [], "sequences": [], "objectclass": [], "ade": []}
    for name, comment in q("""select c.relname, obj_description(c.oid) from pg_class c
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = %s and c.relkind = 'r' order by 1""", schema):
        out["tables"][name] = {"comment": comment, "columns": [], "pk": [], "unique": []}
    for t, col, typ, notnull, default, comment in q("""
            select c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                   pg_get_expr(d.adbin, d.adrelid), col_description(c.oid, a.attnum)
            from pg_attribute a join pg_class c on c.oid = a.attrelid
            join pg_namespace n on n.oid = c.relnamespace
            left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
            where n.nspname = %s and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped
            order by c.relname, a.attnum""", schema):
        out["tables"][t]["columns"].append(
            {"name": col, "type": typ, "notnull": notnull, "default": default, "comment": comment})
    for t, ctype, cols in q("""
            select c.relname, k.contype,
                   array(select a.attname from unnest(k.conkey) with ordinality u(n, o)
                         join pg_attribute a on a.attrelid = k.conrelid and a.attnum = u.n order by u.o)
            from pg_constraint k join pg_class c on c.oid = k.conrelid
            join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = %s and k.contype in ('p', 'u') order by 1, 3""", schema):
        if ctype == "p":
            out["tables"][t]["pk"] = cols
        else:
            out["tables"][t]["unique"].append(cols)
    for name, t, cols, rt, rcols, on_delete in q("""
            select k.conname, c.relname,
                   array(select a.attname from unnest(k.conkey) with ordinality u(n, o)
                         join pg_attribute a on a.attrelid = k.conrelid and a.attnum = u.n order by u.o),
                   rc.relname,
                   array(select a.attname from unnest(k.confkey) with ordinality u(n, o)
                         join pg_attribute a on a.attrelid = k.confrelid and a.attnum = u.n order by u.o),
                   k.confdeltype
            from pg_constraint k join pg_class c on c.oid = k.conrelid
            join pg_class rc on rc.oid = k.confrelid join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = %s and k.contype = 'f' order by c.relname, k.conname""", schema):
        out["fks"].append({"name": name, "table": t, "columns": cols, "ref_table": rt, "ref_columns": rcols,
                           "on_delete": on_delete})
    out["sequences"] = [r[0] for r in q("""select c.relname from pg_class c join pg_namespace n
            on n.oid = c.relnamespace where n.nspname = %s and c.relkind = 'S' order by 1""", schema)]
    cols = ["id", "is_ade_class", "is_toplevel", "classname", "tablename", "superclass_id", "baseclass_id", "ade_id"]
    out["objectclass"] = [dict(zip(cols, r, strict=True)) for r in q(
        f"select {', '.join(cols)} from {schema}.objectclass order by id")]
    out["objectclass"] = [{k: (int(v) if k.startswith("is_") and v is not None else v) for k, v in o.items()}
                          for o in out["objectclass"]]
    out["ade"] = [dict(zip(["id", "adeid", "name", "version", "db_prefix"], r, strict=True)) for r in q(
        f"select id, adeid, name, version, db_prefix from {schema}.ade order by id")]
    out["srid"] = q(f"select srid from {schema}.database_srs")[0][0]
    try:
        with conn.transaction():
            out["citydb_version"] = q("select version from citydb_pkg.citydb_version()")[0][0]
    except psycopg.Error:
        out["citydb_version"] = None
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--schema", default="citydb")
    a = ap.parse_args()
    with psycopg.connect(os.environ.get("CITYDB_URL", ""), options="-c default_transaction_read_only=on") as conn:
        out = snapshot(conn, a.schema)
    a.out.write_text(json.dumps(out, indent=1, default=str) + "\n")
    print(f"{len(out['tables'])} tables, {sum(len(t['columns']) for t in out['tables'].values())} columns, "
          f"{len(out['fks'])} foreign keys, {len(out['objectclass'])} object classes, "
          f"ADEs {[a['db_prefix'] for a in out['ade']]}, SRID {out['srid']}, 3DCityDB {out['citydb_version']}")


if __name__ == "__main__":
    main()
