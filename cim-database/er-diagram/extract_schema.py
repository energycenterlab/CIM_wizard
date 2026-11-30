"""Dump the live citydb schema (tables, columns, keys, FKs, object classes, ADEs) to JSON, for build_er.py.

    python cim-database/er-diagram/extract_schema.py cim-database/er-diagram/schema.json

Connects with the citydb_gateway/.env credentials (read-only session); nothing secret is written out.
"""
import json
import sys
from pathlib import Path
import psycopg2

env = {}
for line in (Path(__file__).resolve().parents[2] / "citydb_gateway" / ".env").read_text().splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1); env[k.strip()] = v.strip().strip('"').strip("'")
conn = psycopg2.connect(host=env["CITYDB_HOST"], port=env["CITYDB_PORT"], user=env["CITYDB_USERNAME"],
                        password=env["CITYDB_PASSWORD"], dbname=env["CITYDB_NAME"])
conn.set_session(readonly=True)
cur = conn.cursor()
S = "citydb"

def q(sql, *a):
    cur.execute(sql, a); return cur.fetchall()

out = {"tables": {}, "fks": [], "objectclass": [], "ade": []}
for name, comment, est in q("""select c.relname, obj_description(c.oid), c.reltuples::bigint from pg_class c
        join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s and c.relkind='r' order by 1""", S):
    out["tables"][name] = {"comment": comment, "rows_est": est, "columns": [], "pk": [], "unique": []}
for t, col, typ, notnull, num, comment in q("""select c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attnum,
        col_description(c.oid, a.attnum) from pg_attribute a join pg_class c on c.oid=a.attrelid
        join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s and c.relkind='r' and a.attnum>0 and not a.attisdropped
        order by c.relname, a.attnum""", S):
    out["tables"][t]["columns"].append({"name": col, "type": typ, "notnull": notnull, "comment": comment})
for t, ctype, cols in q("""select c.relname, k.contype, array(select a.attname from unnest(k.conkey) with ordinality u(n, o)
        join pg_attribute a on a.attrelid=k.conrelid and a.attnum=u.n order by u.o) from pg_constraint k
        join pg_class c on c.oid=k.conrelid join pg_namespace n on n.oid=c.relnamespace
        where n.nspname=%s and k.contype in ('p','u')""", S):
    out["tables"][t]["pk" if ctype == "p" else "unique"].append(cols) if ctype == "u" else out["tables"][t].__setitem__("pk", cols)
# unique indexes too (3DCityDB often uses unique indexes rather than constraints)
for t, cols in q("""select c.relname, array(select a.attname from unnest(i.indkey) u(n) join pg_attribute a
        on a.attrelid=i.indrelid and a.attnum=u.n) from pg_index i join pg_class c on c.oid=i.indrelid
        join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s and i.indisunique and not i.indisprimary""", S):
    if cols not in out["tables"][t]["unique"]:
        out["tables"][t]["unique"].append(cols)
for name, t, cols, rt, rcols, deltype in q("""select k.conname, c.relname,
        array(select a.attname from unnest(k.conkey) with ordinality u(n,o) join pg_attribute a on a.attrelid=k.conrelid and a.attnum=u.n order by u.o),
        rc.relname,
        array(select a.attname from unnest(k.confkey) with ordinality u(n,o) join pg_attribute a on a.attrelid=k.confrelid and a.attnum=u.n order by u.o),
        k.confdeltype from pg_constraint k join pg_class c on c.oid=k.conrelid join pg_class rc on rc.oid=k.confrelid
        join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s and k.contype='f' order by c.relname, k.conname""", S):
    out["fks"].append({"name": name, "table": t, "columns": cols, "ref_table": rt, "ref_columns": rcols, "on_delete": deltype})
cur.execute("select * from objectclass order by id")
names = [d[0] for d in cur.description]
out["objectclass"] = [dict(zip(names, r)) for r in cur.fetchall()]
cur.execute("select id, adeid, name, description, version, db_prefix, xml_schemamapping_file is not null from ade order by id")
out["ade"] = [dict(zip(["id", "adeid", "name", "description", "version", "db_prefix", "has_mapping"], r)) for r in cur.fetchall()]
out["version"] = q("select citydb_pkg.citydb_version()")[0]
json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)
print(len(out["tables"]), "tables,", sum(len(t["columns"]) for t in out["tables"].values()), "columns,",
      len(out["fks"]), "fks,", len(out["objectclass"]), "objectclasses,", out["ade"], out["version"])
