"""Supervisor step before a run: the DB is the truth. Remove a 'written' marker whose rows are not in the DB."""
import glob, json, os, sqlite3
con = sqlite3.connect("db.sqlite")
for m in sorted(glob.glob("work/written/*.json")):
    chunk = os.path.basename(m)[:-5]
    want = json.load(open(m))["rows"]
    have = con.execute("select count(*) from features f join buildings b on b.id=f.building_id where b.chunk=?", (chunk,)).fetchone()[0]
    if have != want:
        os.remove(m)
        print(f"stale marker {m}: manifest {want} rows, DB {have} -> removed")
