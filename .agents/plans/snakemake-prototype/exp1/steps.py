"""Step functions: every one reads from and writes to the DB; the files Snakemake sees are small manifests."""
import hashlib, json, sqlite3, os

DB = os.path.join(os.path.dirname(__file__), "db.sqlite")


def manifest(path, rows, payload):
    """The 'light thing' Snakemake tracks: row count and a content hash, written after the DB commit."""
    h = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"rows": rows, "sha": h}, f)


def read_chunk(chunk, out):
    con = sqlite3.connect(DB)
    with con:  # one transaction
        con.execute("delete from stage where chunk=? and step='read'", (chunk,))
        con.execute("insert into stage select chunk, 'read', id, area from buildings where chunk=?", (chunk,))
    rows = con.execute("select building_id, value from stage where chunk=? and step='read' order by 1", (chunk,)).fetchall()
    manifest(out, len(rows), rows)


def height(chunk, out, factor):
    con = sqlite3.connect(DB)
    with con:
        con.execute("delete from stage where chunk=? and step='height'", (chunk,))
        con.execute("insert into stage select b.chunk, 'height', b.id, round((b.dsm - b.dtm) * ?, 2) "
                    "from buildings b join stage s on s.building_id = b.id and s.step='read' where b.chunk=?", (factor, chunk))
    rows = con.execute("select building_id, value from stage where chunk=? and step='height' order by 1", (chunk,)).fetchall()
    manifest(out, len(rows), rows)


def volume(chunk, out):
    con = sqlite3.connect(DB)
    with con:
        con.execute("delete from stage where chunk=? and step='volume'", (chunk,))
        con.execute("insert into stage select r.chunk, 'volume', r.building_id, round(r.value * h.value, 1) "
                    "from stage r join stage h on h.building_id = r.building_id and h.step='height' "
                    "where r.step='read' and r.chunk=?", (chunk,))
    rows = con.execute("select building_id, value from stage where chunk=? and step='volume' order by 1", (chunk,)).fetchall()
    manifest(out, len(rows), rows)


def write(chunk, out, idempotent=True, crash_before_marker=False):
    con = sqlite3.connect(DB)
    verb = "insert or replace" if idempotent else "insert"
    with con:
        for step in ("height", "volume"):
            con.execute(f"{verb} into features select building_id, ?, value from stage where chunk=? and step=?", (step, chunk, step))
    if crash_before_marker:
        raise RuntimeError("crashed after the DB commit, before the marker")
    n = con.execute("select count(*) from features f join buildings b on b.id = f.building_id where b.chunk=?", (chunk,)).fetchone()[0]
    manifest(out, n, n)
