"""Give the Torino street trees a crown colour by species and a Dynamizer per colour that changes it
over the year (spring green, summer green, autumn yellow/orange/red/brown, grey when bare).

Model in the live 3DCityDB 4.4.0 (65432), CityGML 2.0 + Dynamizer ADE 1.0:

  veg:SolitaryVegetationObject tree_712054 (Acer pseudoplatanus)
    gen:stringAttribute crown_colour_class = maple_yellow
    lod2ImplicitRepresentation -> proto_large_broadleaf__maple_yellow   (copy of proto_large_broadleaf)
        trunk polygons -> app:X3DMaterial mat_trunk
        crown polygons -> app:X3DMaterial mat_leaf_maple_yellow  (diffuseColor = summer colour)
                                 ^
  dym:Dynamizer DYN_tree_leaf_maple_yellow  (top-level city object)
    attributeRef  //app:X3DMaterial[@gml:id='mat_leaf_maple_yellow']/app:diffuseColor
    startTime/endTime  2025-01-01T00:00:00+01:00 / 2026-01-01T00:00:00+01:00   (cycle P1Y: repeats yearly)
    dynamicData -> dym:AtomicTimeseries TS_tree_leaf_maple_yellow_2025
                     dynamicDataTVP = TimeseriesML TVP keyframes, value = X3D colour "r g b" (0..1),
                                      interpolation Continuous (linear), phase in each point's comment

So one Dynamizer per colour class (36), not per tree: all trees of a class share the class's crown
material, and the Dynamizer changes that material's colour. The calendars come from phenology.py.

What it writes (one transaction; dry run unless --commit):
  - X3DMaterial mat_leaf_<class> in the global appearance tree_materials (created or updated);
  - for each (shape group, colour class) in use, a copy of the shape prototype whose crown polygons
    use the class material; each tree is moved to its copy (geometry and placement unchanged);
  - gen:stringAttribute crown_colour_class on every tree;
  - 36 Dynamizers + 36 AtomicTimeseries, lineage dyn_tree_phenology_torino.
The original prototypes (proto_<group>) and materials (mat_crown_<group>) are left in place,
so --revert can move the trees back.

Run from the repo root in the webgis env. The password comes from PGPASSWORD, else from
citydb_gateway/.env (CITYDB_PASSWORD).
  python cim-database/dynamizer/trees/load_tree_phenology.py                       # dry run
  python cim-database/dynamizer/trees/load_tree_phenology.py --commit              # first load
  python cim-database/dynamizer/trees/load_tree_phenology.py --replace --commit    # after editing phenology.py
  python cim-database/dynamizer/trees/load_tree_phenology.py --revert --commit     # undo everything
"""
from __future__ import annotations

import argparse
import collections
import io
import os
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phenology as ph  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
OC_DYNAMIZER = 12000
OC_ATOMIC_TS = 12003
OC_X3DMATERIAL = 53
GENATTR_STRING, GENATTR_INTEGER = 1, 2

TREE_LINEAGE = "torino_v2_trees"
APPEARANCE = "tree_materials"
TRUNK_MATERIAL = "mat_trunk"
LINEAGE = "dyn_tree_phenology_torino"
RUN = "tree_phenology_torino_v1"
TREE_ATTR = "crown_colour_class"
REASON = "crown colour by species class + seasonal Dynamizer (tree_phenology_torino_v1)"


def mat_gmlid(cls: str) -> str:
    return f"mat_leaf_{cls}"


def proto_gmlid(group: str, cls: str) -> str:
    return f"proto_{group}__{cls}"


def rgb_text(rgb) -> str:
    return " ".join(f"{c:.4f}" for c in rgb)


def password() -> str | None:
    if os.environ.get("PGPASSWORD"):
        return os.environ["PGPASSWORD"]
    env = REPO / "citydb_gateway/.env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("CITYDB_PASSWORD="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def one(cur, sql, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return None if row is None else row[0]


def add_genattr(cur, co_id: int, name: str, *, string=None, integer=None):
    cur.execute(
        """WITH n AS (SELECT nextval('citydb.cityobject_genericatt_seq') AS id)
           INSERT INTO citydb.cityobject_genericattrib
             (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, intval, cityobject_id)
           SELECT n.id, NULL, n.id, %s, %s, %s, %s, %s FROM n""",
        (name, GENATTR_INTEGER if integer is not None else GENATTR_STRING, string, integer, co_id))


def new_cityobject(cur, oc: int, gmlid: str, name: str, description: str | None = None) -> int:
    return one(cur,
               """INSERT INTO citydb.cityobject
                    (objectclass_id, gmlid, name, description, creation_date, last_modification_date,
                     updating_person, reason_for_update, lineage)
                  VALUES (%s, %s, %s, %s, now(), now(), current_user, %s, %s) RETURNING id""",
               (oc, gmlid, name, description, REASON, LINEAGE))


def tvp_xml(c: ph.ColourClass, ts_gmlid: str, year: int) -> str:
    """TimeseriesML 1.0 style TVP document (stored as text in dym_atomictimeseries.dynamicdatatvp)."""
    pts = ph.calendar(c, year)
    out = ['<tsml:TimeseriesTVP xmlns:tsml="http://www.opengis.net/tsml/1.0" '
           'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
           f'gml:id="{ts_gmlid}_tvp">',
           '<tsml:metadata><tsml:TimeseriesMetadata><tsml:temporalExtent>'
           f'<gml:TimePeriod gml:id="{ts_gmlid}_period"><gml:beginPosition>{pts[0][0]}</gml:beginPosition>'
           f'<gml:endPosition>{pts[-1][0]}</gml:endPosition></gml:TimePeriod>'
           '</tsml:temporalExtent></tsml:TimeseriesMetadata></tsml:metadata>',
           '<tsml:defaultPointMetadata><tsml:PointMetadata>'
           '<tsml:interpolationType xlink:href="http://www.opengis.net/def/timeseries/InterpolationCode/Continuous" '
           'xlink:title="Continuous"/>'
           '<tsml:uom code="1">X3D colour (app:Color): red green blue, 0..1</tsml:uom>'
           '</tsml:PointMetadata></tsml:defaultPointMetadata>']
    for t, rgb, phase in pts:
        out.append(f'<tsml:point><tsml:TimeValuePair><tsml:time>{t}</tsml:time>'
                   f'<tsml:value>{rgb_text(rgb)}</tsml:value>'
                   f'<tsml:comment>{escape(phase)}</tsml:comment></tsml:TimeValuePair></tsml:point>')
    out.append("</tsml:TimeseriesTVP>")
    return "".join(out)


# ---------------------------------------------------------------------------
def read_trees(cur) -> list[tuple[int, str, str, str]]:
    """[(id, species, veg class, shape group)] of the census trees."""
    cur.execute(
        """SELECT v.id, coalesce(v.species, ''), coalesce(v.class, ''), g.strval
           FROM citydb.solitary_vegetat_object v
           JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = %s
           LEFT JOIN citydb.cityobject_genericattrib g ON g.cityobject_id = v.id AND g.attrname = 'shape_group'""",
        (TREE_LINEAGE,))
    return cur.fetchall()


def upsert_material(cur, appearance_id: int, c: ph.ColourClass) -> int:
    gid = mat_gmlid(c.id)
    colour = rgb_text(ph.reference_rgb(c))
    name = f"crown of {c.label} (summer colour; changed over the year by DYN_tree_leaf_{c.id})"
    sid = one(cur, "SELECT id FROM citydb.surface_data WHERE gmlid = %s", (gid,))
    if sid:
        cur.execute("UPDATE citydb.surface_data SET x3d_diffuse_color = %s, name = %s WHERE id = %s",
                    (colour, name, sid))
    else:
        sid = one(cur, """INSERT INTO citydb.surface_data
                            (gmlid, name, is_front, objectclass_id, x3d_ambient_intensity,
                             x3d_specular_color, x3d_diffuse_color, x3d_is_smooth)
                          VALUES (%s, %s, 1, %s, 0.4, '0.0 0.0 0.0', %s, 0) RETURNING id""",
                  (gid, name, OC_X3DMATERIAL, colour))
        cur.execute("INSERT INTO citydb.appear_to_surface_data (surface_data_id, appearance_id) VALUES (%s, %s)",
                    (sid, appearance_id))
    return sid


def copy_prototype(cur, group: str, cls: str, trunk_mat: int, leaf_mat: int) -> int:
    """implicit_geometry id of proto_<group>__<cls>, created from proto_<group> if missing."""
    gid = proto_gmlid(group, cls)
    ig = one(cur, "SELECT id FROM citydb.implicit_geometry WHERE gmlid = %s", (gid,))
    if ig:
        return ig
    base = f"proto_{group}"
    root = one(cur, "SELECT relative_brep_id FROM citydb.implicit_geometry WHERE gmlid = %s", (base,))
    if root is None:
        raise SystemExit(f"base prototype {base} not found")
    cur.execute("""SELECT id, gmlid, parent_id, is_solid, is_composite, is_triangulated, is_xlink, is_reverse
                   FROM citydb.surface_geometry WHERE root_id = %s ORDER BY (parent_id IS NOT NULL), id""", (root,))
    rows = cur.fetchall()
    new_ids = {}
    for sid, sg_gmlid, parent, *flags in rows:
        new_ids[sid] = one(cur, "SELECT nextval('citydb.surface_geometry_seq')")
    new_root = new_ids[root]
    for sid, sg_gmlid, parent, is_solid, is_comp, is_tri, is_xlink, is_rev in rows:
        new_gmlid = gid + sg_gmlid[len(base):]
        cur.execute("""INSERT INTO citydb.surface_geometry
                         (id, gmlid, parent_id, root_id, is_solid, is_composite, is_triangulated, is_xlink,
                          is_reverse, implicit_geometry)
                       SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, implicit_geometry
                       FROM citydb.surface_geometry WHERE id = %s""",
                    (new_ids[sid], new_gmlid, new_ids.get(parent), new_root, is_solid, is_comp, is_tri, is_xlink,
                     is_rev, sid))
        if parent is not None:  # polygon: trunk (_tN) or crown (_cN)
            part = sg_gmlid[len(base):]
            mat = trunk_mat if part.startswith("_t") else leaf_mat
            assert part.startswith(("_t", "_c")), sg_gmlid
            cur.execute("""INSERT INTO citydb.textureparam (surface_geometry_id, is_texture_parametrization, surface_data_id)
                           VALUES (%s, 0, %s)""", (new_ids[sid], mat))
    return one(cur, "INSERT INTO citydb.implicit_geometry (gmlid, relative_brep_id) VALUES (%s, %s) RETURNING id",
               (gid, new_root))


def delete_dynamizers(cur) -> int:
    n = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s AND objectclass_id = %s",
            (LINEAGE, OC_DYNAMIZER))
    cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (LINEAGE, OC_DYNAMIZER))
    cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (LINEAGE, OC_ATOMIC_TS))  # orphans, if any
    return n


def revert(cur) -> None:
    n = delete_dynamizers(cur)
    cur.execute(
        """UPDATE citydb.solitary_vegetat_object v SET lod2_implicit_rep_id = ig.id
           FROM citydb.cityobject c, citydb.cityobject_genericattrib g, citydb.implicit_geometry ig
           WHERE c.id = v.id AND c.lineage = %s AND g.cityobject_id = v.id AND g.attrname = 'shape_group'
             AND ig.gmlid = 'proto_' || g.strval AND v.lod2_implicit_rep_id <> ig.id""", (TREE_LINEAGE,))
    moved = cur.rowcount
    cur.execute("DELETE FROM citydb.cityobject_genericattrib WHERE attrname = %s", (TREE_ATTR,))
    attrs = cur.rowcount
    cur.execute("""SELECT id, relative_brep_id FROM citydb.implicit_geometry
                   WHERE gmlid LIKE 'proto\\_%%\\_\\_%%'""")
    protos = cur.fetchall()
    if protos:
        cur.execute("DELETE FROM citydb.implicit_geometry WHERE id = ANY(%s)", ([p[0] for p in protos],))
        roots = [p[1] for p in protos]
        cur.execute("DELETE FROM citydb.surface_geometry WHERE root_id = ANY(%s) AND id <> root_id", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE id = ANY(%s)", (roots,))
    cur.execute("DELETE FROM citydb.surface_data WHERE gmlid LIKE 'mat\\_leaf\\_%%'")
    mats = cur.rowcount
    print(f"revert: {n} Dynamizers deleted, {moved} trees back on proto_<group>, {attrs} attributes, "
          f"{len(protos)} prototypes and {mats} materials removed")


def load(cur, year: int, replace: bool) -> None:
    t0 = time.time()
    if one(cur, "SELECT count(*) FROM citydb.objectclass WHERE id IN (%s, %s)", (OC_DYNAMIZER, OC_ATOMIC_TS)) != 2:
        raise SystemExit("Dynamizer ADE is not registered in this database")
    appearance_id = one(cur, "SELECT id FROM citydb.appearance WHERE gmlid = %s", (APPEARANCE,))
    trunk_mat = one(cur, "SELECT id FROM citydb.surface_data WHERE gmlid = %s", (TRUNK_MATERIAL,))
    if not appearance_id or not trunk_mat:
        raise SystemExit(f"appearance {APPEARANCE} / material {TRUNK_MATERIAL} not found: load the trees first")
    existing = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (LINEAGE,))
    if existing and not replace:
        raise SystemExit(f"{existing} objects with lineage {LINEAGE} exist: use --replace")
    if existing:
        print(f"replace: {delete_dynamizers(cur)} Dynamizers of the previous load deleted")

    trees = read_trees(cur)
    tree_cls, species, fallbacks = [], collections.defaultdict(collections.Counter), collections.Counter()
    for tid, sp, vcls, group in trees:
        cls, matched = ph.classify(sp, vcls)
        if not matched:
            fallbacks[(sp, vcls)] += 1
        tree_cls.append((tid, cls, group))
        species[cls][sp or "(not recorded)"] += 1
    print(f"{len(trees)} trees, {len(species)} colour classes; fallbacks: {dict(fallbacks) or 'none'}")
    missing_group = sum(1 for t in tree_cls if not t[2])
    if missing_group:
        raise SystemExit(f"{missing_group} trees without a shape_group attribute")

    mats = {c.id: upsert_material(cur, appearance_id, c) for c in ph.CLASSES.values()}
    combos = sorted({(g, c) for _, c, g in tree_cls})
    protos = {(g, c): copy_prototype(cur, g, c, trunk_mat, mats[c]) for g, c in combos}
    print(f"{len(mats)} materials, {len(protos)} prototypes (shape group x colour class)  [{time.time() - t0:.1f} s]")

    cur.execute("CREATE TEMP TABLE tmp_tree_cls (id bigint PRIMARY KEY, cls text, impl bigint) ON COMMIT DROP")
    buf = io.StringIO("".join(f"{tid}\t{c}\t{protos[(g, c)]}\n" for tid, c, g in tree_cls))
    cur.copy_expert("COPY tmp_tree_cls FROM STDIN", buf)
    cur.execute("""UPDATE citydb.solitary_vegetat_object v SET lod2_implicit_rep_id = t.impl
                   FROM tmp_tree_cls t WHERE v.id = t.id AND v.lod2_implicit_rep_id IS DISTINCT FROM t.impl""")
    moved = cur.rowcount
    cur.execute("""UPDATE citydb.cityobject c SET last_modification_date = now(), updating_person = current_user,
                          reason_for_update = %s
                   FROM tmp_tree_cls t WHERE c.id = t.id AND c.reason_for_update IS DISTINCT FROM %s""",
                (REASON, REASON))
    cur.execute("DELETE FROM citydb.cityobject_genericattrib g USING tmp_tree_cls t "
                "WHERE g.cityobject_id = t.id AND g.attrname = %s", (TREE_ATTR,))
    cur.execute("""INSERT INTO citydb.cityobject_genericattrib
                     (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, cityobject_id)
                   SELECT x.gid, NULL, x.gid, %s, %s, x.cls, x.id
                   FROM (SELECT nextval('citydb.cityobject_genericatt_seq') AS gid, id, cls FROM tmp_tree_cls) x""",
                (TREE_ATTR, GENATTR_STRING))
    print(f"trees: {moved} moved to their class prototype, {cur.rowcount} {TREE_ATTR} attributes  "
          f"[{time.time() - t0:.1f} s]")

    start, end = f"{year}-01-01T00:00:00+01:00", f"{year + 1}-01-01T00:00:00+01:00"
    for c in ph.CLASSES.values():
        n_trees = sum(species[c.id].values())
        ts_gmlid = f"TS_tree_leaf_{c.id}_{year}"
        ts = new_cityobject(cur, OC_ATOMIC_TS, ts_gmlid, f"crown colour calendar of {c.label} ({year})")
        cur.execute("INSERT INTO citydb.dym_timeseries (id, objectclass_id) VALUES (%s, %s)", (ts, OC_ATOMIC_TS))
        cur.execute("INSERT INTO citydb.dym_atomictimeseries (id, dynamicdatatvp) VALUES (%s, %s)",
                    (ts, tvp_xml(c, ts_gmlid, year)))
        dyn = new_cityobject(cur, OC_DYNAMIZER, f"DYN_tree_leaf_{c.id}",
                             f"crown colour of {c.label} ({n_trees} trees)", c.note or None)
        cur.execute("""INSERT INTO citydb.dym_dynamizer
                         (id, attributeref, cityobject_dynamizers_id, dynamicdata_id, starttime, endtime)
                       VALUES (%s, %s, NULL, %s, %s, %s)""",
                    (dyn, f"//app:X3DMaterial[@gml:id='{mat_gmlid(c.id)}']/app:diffuseColor", ts, start, end))
        sp_list = "; ".join(f"{s} ({n})" for s, n in species[c.id].most_common())
        for name, value in (("observationProperty", "crown_colour"), ("uom", "X3D RGB 0..1"),
                            ("interpolation", "Continuous (linear between keyframes)"), ("cycle", "P1Y"),
                            ("colourClass", c.id), ("label", c.label), ("leafHabit", c.habit),
                            ("targetMaterial", mat_gmlid(c.id)), ("run", RUN), ("source", "model"),
                            ("sourceDetail", "cim-database/dynamizer/trees/phenology.py: Torino street-tree "
                                             "phenology calendar (typical dates, not observations)"),
                            ("species", sp_list[:3990])):
            add_genattr(cur, dyn, name, string=value)
        add_genattr(cur, dyn, "treeCount", integer=n_trees)
    print(f"{len(ph.CLASSES)} Dynamizers + AtomicTimeseries (lineage {LINEAGE})  [{time.time() - t0:.1f} s]")


def check(cur) -> None:
    cur.execute(f"""
        SELECT a.strval AS cls, count(DISTINCT v.id) AS trees, count(DISTINCT ig.id) AS protos,
               bool_and(sd.gmlid = 'mat_leaf_' || a.strval) AS crown_ok,
               (SELECT count(*) FROM citydb.dym_dynamizer d JOIN citydb.cityobject dc ON dc.id = d.id
                 WHERE dc.lineage = %s AND d.attributeref LIKE '%%''mat_leaf_' || a.strval || '''%%') AS dyn
        FROM citydb.solitary_vegetat_object v
        JOIN citydb.cityobject_genericattrib a ON a.cityobject_id = v.id AND a.attrname = %s
        JOIN citydb.implicit_geometry ig ON ig.id = v.lod2_implicit_rep_id
        JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.gmlid LIKE '%%\\_c0'
        JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id
        JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id
        GROUP BY a.strval ORDER BY 2 DESC""", (LINEAGE, TREE_ATTR))
    rows = cur.fetchall()
    bad = [r for r in rows if not r[3] or r[4] != 1]
    print(f"check: {sum(r[1] for r in rows)} trees in {len(rows)} classes; tree -> prototype -> crown material "
          f"-> Dynamizer chain broken for: {bad or 'none'}")
    if bad:
        raise SystemExit("check failed")
    cur.execute("""SELECT length(a.dynamicdatatvp) FROM citydb.dym_atomictimeseries a
                   JOIN citydb.cityobject c ON c.id = a.id WHERE c.gmlid LIKE 'TS\\_tree\\_leaf\\_linden\\_%%'""")
    print(f"check: linden TVP document {cur.fetchone()[0]} characters")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, default=2025, help="year of the calendar the Dynamizers carry (cycle P1Y)")
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--dbname", default="citydb")
    ap.add_argument("--user", default="cim_wizard_user")
    ap.add_argument("--replace", action="store_true", help="delete the Dynamizers of a previous load first")
    ap.add_argument("--revert", action="store_true", help="undo: trees back on proto_<group>, remove all of it")
    ap.add_argument("--commit", action="store_true", help="commit (default: roll back after the checks)")
    a = ap.parse_args()

    conn = psycopg2.connect(host=a.host, port=a.port, dbname=a.dbname, user=a.user, password=password(),
                            application_name="load_tree_phenology")
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            if a.revert:
                revert(cur)
            else:
                load(cur, a.year, a.replace)
                check(cur)
        if a.commit:
            conn.commit()
            print("committed")
        else:
            conn.rollback()
            print("dry run: rolled back (use --commit to keep it)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
