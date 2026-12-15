"""Measure the shared-points idea on the live Torino 3DCityDB 4.4 (65432).

Read-only on citydb tables; everything built here is a session TEMP table and disappears on disconnect.

Part 1  city-wide: stored vs distinct points of the buildings' LoD2 polygons, and how many Energy ADE
        thermal-zone boundary polygons are byte-identical copies of a building polygon.
Part 2  a 2,000-building sample stored three ways, then storage size and server-side read time:
        A  polygons stored as PostGIS geometry, one row each (what 3DCityDB does)
        B  one shared point table + one row per point reference (the relational design, needs joins)
        C  one row per building: vertex arrays + index arrays (the CityJSON-style layout)
Writes results.json next to this file.
"""
import json
import statistics
import sys
import time
from pathlib import Path

from db import connect

HERE = Path(__file__).resolve().parent
SAMPLE = 2000
RES: dict = {}
conn = connect(timeout_ms=1_800_000)
cur = conn.cursor()


def run(sql, params=None, label=None):
    t = time.time()
    cur.execute(sql, params)
    rows = cur.fetchall() if cur.description else None
    dt = time.time() - t
    if label:
        print(f"[{dt:6.1f}s] {label}: {rows}", flush=True)
    return rows


def exec_ms(sql, params=None):
    """Server-side execution time (ms) of one query, without network or planning."""
    cur.execute("EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) " + sql, params)
    return cur.fetchone()[0][0]["Execution Time"]


B_POLYS = """thematic_surface ts JOIN surface_geometry sg
             ON sg.root_id = ts.lod2_multi_surface_id AND sg.geometry IS NOT NULL
             WHERE ts.lod2_multi_surface_id IS NOT NULL"""

# ---------------------------------------------------------------- part 1: city-wide counts
if "--skip-city" not in sys.argv:
    r = run(f"""SELECT count(*), sum(ST_NPoints(sg.geometry)), sum(ST_NumInteriorRings(sg.geometry)),
                       sum(pg_column_size(sg.geometry))
                FROM {B_POLYS} AND ts.building_id IS NOT NULL""", label="building LoD2 polygons")
    polys, stored, holes, geom_bytes = r[0]
    r = run(f"""WITH pts AS (
                  SELECT ts.building_id, ST_X(d.geom) x, ST_Y(d.geom) y, ST_Z(d.geom) z
                  FROM thematic_surface ts JOIN surface_geometry sg
                       ON sg.root_id = ts.lod2_multi_surface_id AND sg.geometry IS NOT NULL
                  CROSS JOIN LATERAL ST_DumpPoints(sg.geometry) d
                  WHERE ts.lod2_multi_surface_id IS NOT NULL AND ts.building_id IS NOT NULL)
                SELECT (SELECT count(*) FROM (SELECT DISTINCT building_id, x, y, z FROM pts) s),
                       (SELECT count(*) FROM (SELECT DISTINCT building_id, round(x*1000), round(y*1000), round(z*1000) FROM pts) s),
                       (SELECT count(*) FROM (SELECT DISTINCT round(x*1000), round(y*1000), round(z*1000) FROM pts) s),
                       (SELECT count(*) FILTER (WHERE greatest(abs(x*1000 - round(x*1000)), abs(y*1000 - round(y*1000)),
                                                               abs(z*1000 - round(z*1000))) > 1e-4) FROM pts)""",
            label="distinct points: exact per building, mm per building, mm city-wide, sub-mm points")
    exact_b, mm_b, mm_city, sub_mm = r[0]
    r = run(f"""WITH bp AS (SELECT DISTINCT md5(ST_AsEWKB(sg.geometry)) h FROM {B_POLYS} AND ts.building_id IS NOT NULL),
                     zp AS (SELECT md5(ST_AsEWKB(sg.geometry)) h, ST_NPoints(sg.geometry) n, pg_column_size(sg.geometry) sz
                            FROM {B_POLYS} AND ts.building_id IS NULL)
                SELECT count(*), sum(n), sum(sz), count(bp.h), sum(n) FILTER (WHERE bp.h IS NOT NULL)
                FROM zp LEFT JOIN bp USING (h)""", label="zone polygons: total, points, bytes, identical copies, their points")
    z_polys, z_pts, z_bytes, z_copies, z_copy_pts = r[0]
    RES["city"] = dict(buildings=52003, polygons=polys, stored_points=stored, interior_rings=holes,
                       references=stored - polys - holes, geometry_bytes=geom_bytes,
                       distinct_exact_per_building=exact_b, distinct_mm_per_building=mm_b, distinct_mm_citywide=mm_city, points_with_sub_mm_digits=sub_mm,
                       zone_polygons=z_polys, zone_points=z_pts, zone_geometry_bytes=z_bytes,
                       zone_identical_copies=z_copies, zone_copy_points=z_copy_pts)

# ------------------------------------------------------- real v4 cost of the sample's polygons
run(f"CREATE TEMP TABLE samp AS SELECT id FROM building WHERE objectclass_id = 26 ORDER BY md5(id::text) LIMIT {SAMPLE}")
r = run("""SELECT count(*), count(sg.geometry), sum(pg_column_size(sg.*)) + 4 * count(*)
           FROM surface_geometry sg
           WHERE sg.root_id IN (SELECT ts.lod2_multi_surface_id FROM samp b JOIN thematic_surface ts ON ts.building_id = b.id)""",
        label="sample surface_geometry rows (all, with geometry, tuple bytes)")
sg_rows, sg_poly_rows, sg_tuple_bytes = r[0]
r = run("""SELECT sum(pg_relation_size(indexrelid)), (SELECT reltuples FROM pg_class WHERE oid = 'surface_geometry'::regclass),
                  string_agg(indexrelid::regclass::text, ', ')
           FROM pg_index WHERE indrelid = 'surface_geometry'::regclass""", label="surface_geometry indexes")
idx_bytes, reltuples, idx_names = r[0]
RES["v4_real"] = dict(rows=sg_rows, polygon_rows=sg_poly_rows, heap_bytes=int(sg_tuple_bytes),
                      index_bytes_est=int(float(idx_bytes) / reltuples * sg_rows), indexes=idx_names)

# ---------------------------------------------------------------- part 2: build A, B, C
STEPS = [
    ("A", f"""CREATE TEMP TABLE a_poly AS
        SELECT sg.id::int poly_id, ts.building_id::int building_id, ts.id::int surface_id, sg.geometry geom
        FROM samp b JOIN thematic_surface ts ON ts.building_id = b.id AND ts.lod2_multi_surface_id IS NOT NULL
        JOIN surface_geometry sg ON sg.root_id = ts.lod2_multi_surface_id AND sg.geometry IS NOT NULL"""),
    ("A", "ALTER TABLE a_poly ADD PRIMARY KEY (poly_id)"),
    ("A", "CREATE INDEX a_poly_b ON a_poly (building_id)"),
    ("A", "CREATE INDEX a_poly_g ON a_poly USING gist (geom)"),
    # every point of every ring, without the closing point, keyed to the millimetre
    (None, """CREATE TEMP TABLE dmp AS
        SELECT a.poly_id, a.building_id, (d.path)[1]::smallint ring_no, (d.path)[2]::smallint ord,
               round(ST_X(d.geom) * 1000)::bigint kx, round(ST_Y(d.geom) * 1000)::bigint ky,
               round(ST_Z(d.geom) * 1000)::bigint kz
        FROM a_poly a, ST_DumpPoints(a.geom) d"""),
    (None, """DELETE FROM dmp d USING (SELECT poly_id, ring_no, max(ord) m FROM dmp GROUP BY 1, 2) x
        WHERE d.poly_id = x.poly_id AND d.ring_no = x.ring_no AND d.ord = x.m"""),
    # B: shared point table + point references
    (None, """CREATE TEMP TABLE b_key AS SELECT (row_number() OVER (ORDER BY kx, ky, kz))::int pt_id, kx, ky, kz
        FROM (SELECT DISTINCT kx, ky, kz FROM dmp) s"""),
    ("B", """CREATE TEMP TABLE b_pt AS SELECT pt_id, (kx / 1000.0)::float8 x, (ky / 1000.0)::float8 y,
        (kz / 1000.0)::float8 z FROM b_key"""),
    ("B", "ALTER TABLE b_pt ADD PRIMARY KEY (pt_id)"),
    ("B", """CREATE TEMP TABLE b_ref AS SELECT d.poly_id, d.ring_no, d.ord, k.pt_id
        FROM dmp d JOIN b_key k USING (kx, ky, kz)"""),
    ("B", "ALTER TABLE b_ref ADD PRIMARY KEY (poly_id, ring_no, ord)"),
    ("B", "CREATE TEMP TABLE b_poly AS SELECT poly_id, building_id, surface_id FROM a_poly"),
    ("B", "ALTER TABLE b_poly ADD PRIMARY KEY (poly_id)"),
    ("B", "CREATE INDEX b_poly_b ON b_poly (building_id)"),
    # C: one row per building, CityJSON style (vertex arrays + index arrays)
    (None, """CREATE TEMP TABLE c_v AS SELECT building_id, kx, ky, kz,
        (row_number() OVER (PARTITION BY building_id ORDER BY kx, ky, kz) - 1)::int vidx
        FROM (SELECT DISTINCT building_id, kx, ky, kz FROM dmp) s"""),
    (None, """CREATE TEMP TABLE c_ref AS SELECT d.building_id, d.poly_id, d.ring_no, d.ord, v.vidx
        FROM dmp d JOIN c_v v USING (building_id, kx, ky, kz)"""),
    ("C", """CREATE TEMP TABLE c_bld AS
        WITH v AS (SELECT building_id, array_agg((kx / 1000.0)::float8 ORDER BY vidx) vx,
                          array_agg((ky / 1000.0)::float8 ORDER BY vidx) vy, array_agg((kz / 1000.0)::float8 ORDER BY vidx) vz
                   FROM c_v GROUP BY 1),
             r AS (SELECT building_id, array_agg(vidx ORDER BY poly_id, ring_no, ord) idx FROM c_ref GROUP BY 1),
             rl AS (SELECT building_id, array_agg(len ORDER BY poly_id, ring_no) ring_len,
                           array_agg(pidx ORDER BY poly_id, ring_no) ring_poly
                    FROM (SELECT building_id, poly_id, ring_no, count(*)::smallint len,
                                 (dense_rank() OVER (PARTITION BY building_id ORDER BY poly_id) - 1)::smallint pidx
                          FROM c_ref GROUP BY 1, 2, 3) x GROUP BY 1),
             p AS (SELECT building_id, array_agg(poly_id ORDER BY poly_id) poly_ids,
                          array_agg(surface_id ORDER BY poly_id) poly_surface FROM a_poly GROUP BY 1)
        SELECT * FROM v JOIN r USING (building_id) JOIN rl USING (building_id) JOIN p USING (building_id)"""),
    ("C", "ALTER TABLE c_bld ADD PRIMARY KEY (building_id)"),
    # B and C cannot index polygons that do not exist: one 2D envelope per building instead
    ("env", """CREATE TEMP TABLE env AS SELECT building_id, ST_Envelope(ST_Collect(geom)) env FROM a_poly GROUP BY 1"""),
    ("env", "ALTER TABLE env ADD PRIMARY KEY (building_id)"),
    ("env", "CREATE INDEX env_g ON env USING gist (env)"),
]
for _, sql in STEPS:
    run(sql)
run("ANALYZE")
for t in ("a_poly", "dmp", "b_pt", "b_ref", "c_bld"):
    run(f"SELECT count(*) FROM {t}", label=t)


RES["storage"] = {
    "A": dict(data=run("SELECT pg_table_size('a_poly'::regclass)")[0][0],
              btree=run("SELECT pg_relation_size('a_poly_pkey'::regclass) + pg_relation_size('a_poly_b'::regclass)")[0][0],
              spatial=run("SELECT pg_relation_size('a_poly_g'::regclass)")[0][0]),
    "B": dict(data=sum(run("SELECT pg_table_size(%s::regclass)", (t,))[0][0] for t in ("b_pt", "b_ref", "b_poly")),
              btree=sum(run("SELECT pg_indexes_size(%s::regclass)", (t,))[0][0] for t in ("b_pt", "b_ref", "b_poly")),
              spatial=run("SELECT pg_total_relation_size('env'::regclass)")[0][0]),
    "C": dict(data=run("SELECT pg_table_size('c_bld'::regclass)")[0][0],
              btree=run("SELECT pg_indexes_size('c_bld'::regclass)")[0][0],
              spatial=run("SELECT pg_total_relation_size('env'::regclass)")[0][0]),
}
r = run("""SELECT (SELECT count(*) FROM a_poly), (SELECT sum(ST_NPoints(geom)) FROM a_poly), (SELECT count(*) FROM dmp),
                  (SELECT count(*) FROM b_pt), (SELECT count(*) FROM c_v)""", label="sample polys, stored pts, refs, B pts, C pts")
RES["sample"] = dict(buildings=SAMPLE, polygons=r[0][0], stored_points=r[0][1], references=r[0][2],
                     points_B_citywide=r[0][3], points_C_per_building=r[0][4])
print(json.dumps(RES["storage"], indent=1), flush=True)

# ---------------------------------------------------------------- reads: rebuild the polygons

# C decoder: one linear pass over a building's arrays (PL/pgSQL keeps array arguments expanded,
# so vx[v] is a direct lookup)
run("""CREATE FUNCTION pg_temp.c_decode(vx float8[], vy float8[], vz float8[], idx int[], ring_len smallint[],
                                         ring_poly smallint[], srid int) RETURNS SETOF geometry
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
  pos int := 1; r int; k int; v int; cur int := -1;
  pts geometry[]; rings geometry[] := '{}';
BEGIN
  FOR r IN 1 .. cardinality(ring_len) LOOP
    IF ring_poly[r] <> cur THEN
      IF cardinality(rings) > 0 THEN RETURN NEXT ST_SetSRID(ST_MakePolygon(rings[1], rings[2:]), srid); END IF;
      rings := '{}'; cur := ring_poly[r];
    END IF;
    pts := '{}';
    FOR k IN 0 .. ring_len[r] - 1 LOOP
      v := idx[pos + k] + 1;
      pts := pts || ST_MakePoint(vx[v], vy[v], vz[v]);
    END LOOP;
    rings := rings || ST_MakeLine(pts || pts[1]);
    pos := pos + ring_len[r];
  END LOOP;
  IF cardinality(rings) > 0 THEN RETURN NEXT ST_SetSRID(ST_MakePolygon(rings[1], rings[2:]), srid); END IF;
END $$""")
run("SELECT DISTINCT ST_SRID(geom) FROM a_poly", label="srid")
OUT = "SELECT count(*), sum(length(ST_AsBinary(g))), sum(ST_NPoints(g)) FROM poly"
CLOSE = "ST_AddPoint(l, ST_StartPoint(l))"
MAKE = f"""ST_SetSRID(ST_MakePolygon((array_agg({CLOSE} ORDER BY ring_no))[1],
                                   coalesce((array_agg({CLOSE} ORDER BY ring_no))[2:], '{{}}')), 32632)"""
READ = {
    "A stored polygons": "WITH poly AS (SELECT geom g FROM a_poly WHERE building_id = ANY(%(ids)s)) " + OUT,
    "B join + rebuild": f"""WITH ring AS (
            SELECT r.poly_id, r.ring_no, ST_MakeLine(ST_MakePoint(p.x, p.y, p.z) ORDER BY r.ord) l
            FROM b_poly bp JOIN b_ref r ON r.poly_id = bp.poly_id JOIN b_pt p ON p.pt_id = r.pt_id
            WHERE bp.building_id = ANY(%(ids)s) GROUP BY r.poly_id, r.ring_no),
        poly AS (SELECT poly_id, {MAKE} g FROM ring GROUP BY poly_id) """ + OUT,
    "C arrays + rebuild": """SELECT count(*), sum(length(ST_AsBinary(g))), sum(ST_NPoints(g))
        FROM c_bld b, pg_temp.c_decode(b.vx, b.vy, b.vz, b.idx, b.ring_len, b.ring_poly, 32632) g
        WHERE b.building_id = ANY(%(ids)s)""",
    "C arrays, no rebuild": """SELECT count(*), sum(cardinality(vx) + cardinality(vy) + cardinality(vz)), sum(cardinality(idx)
            + cardinality(ring_len) + cardinality(ring_poly) + cardinality(poly_ids) + cardinality(poly_surface))
        FROM c_bld WHERE building_id = ANY(%(ids)s)""",
}
all_ids = [r[0] for r in run("SELECT id::int FROM samp ORDER BY id")]
one_ids = all_ids[:: SAMPLE // 50][:50]
RES["reads"] = {}
for name, sql in READ.items():
    check = run(sql, {"ids": all_ids}, label=f"check {name}")
    singles = []
    for bid in one_ids:                                    # warm-up pass, then timed pass
        exec_ms(sql, {"ids": [bid]})
    for bid in one_ids:
        singles.append(exec_ms(sql, {"ids": [bid]}))
    batch = [exec_ms(sql, {"ids": all_ids}) for _ in range(5)]
    RES["reads"][name] = dict(check=[float(x) for x in check[0]], one_building_ms=statistics.mean(singles), one_building_median_ms=statistics.median(singles),
                              one_building_max_ms=max(singles),
                              all_2000_ms=statistics.median(batch))
    print(f"   {name}: 1 building mean {statistics.mean(singles):.2f} / median {statistics.median(singles):.2f} ms, 2000 buildings {statistics.median(batch):.0f} ms",
          flush=True)

(HERE / "results.json").write_text(json.dumps(RES, indent=1, default=float))
print("wrote results.json")
