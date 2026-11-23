"""Write an FME named PostgreSQL connection into an FME connection store (SQLite) without Workbench.

FME's Python API (fmewebservices.updateNamedConnection) needs a desktop keyring (libsecret) to write,
which a headless container lacks. FME *reads* plain (non 'fme_protect:') values fine, so the row is
inserted directly. The password is read from stdin (never argv) and the store is chmod 600.

Usage (inside the FME container, as root):
  <password on stdin> | python3 seed_conn.py <store.data> <name> KEY=VALUE ... [--replace]
  python3 seed_conn.py <store.data> <name> --delete
  python3 seed_conn.py <store.data> <name> --show          (password shown as length only)
"""
import os
import sqlite3
import sys

db, name = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
c = sqlite3.connect(db)
c.execute("pragma foreign_keys=on")
user, mid = c.execute("select username, machineid from fme_nc_version").fetchone()
existing = [r[0] for r in c.execute("select ncid from fme_nc_namedconnections where connectionname=?", (name,))]
if "--delete" in args or ("--replace" in args and existing):
    with c:
        for ncid in existing:
            c.execute("delete from fme_nc_keyvalues where ncid=?", (ncid,))
            c.execute("delete from fme_nc_namedconnections where ncid=?", (ncid,))
    print("deleted", name, existing)
    existing = []
fields = dict(a.split("=", 1) for a in args if "=" in a and not a.startswith("--"))
if fields:
    if existing:
        sys.exit(f"{name} exists (ncid {existing}); pass --replace")
    pw = sys.stdin.readline().rstrip("\n")
    if not pw:
        sys.exit("no password on stdin")
    fields["PASSWORD"] = pw
    with c:
        cur = c.execute("insert into fme_nc_namedconnections(connectionname, connectiontype, servicename, username, machineid) "
                        "values (?,1,'PostgreSQL',?,?)", (name, user, mid))
        c.executemany("insert into fme_nc_keyvalues(field, value, ncid) values (?,?,?)",
                      [(k, v, cur.lastrowid) for k, v in fields.items()])
    os.chmod(db, 0o600)
for r in c.execute("select n.ncid, field, case when field like '%PASS%' then '<len ' || length(value) || '>' else value end "
                   "from fme_nc_namedconnections n join fme_nc_keyvalues k using(ncid) where connectionname=? order by field", (name,)):
    print(r)
print("store mode", oct(os.stat(db).st_mode & 0o777))
