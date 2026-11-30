"""Trees of the Torino hill (east bank of the Po) from a LiDAR canopy height model -> 3DCityDB.

The census layer (lineage torino_v2_trees) holds only the 104,969 street and park trees the City
manages. The woods on the hill across the Po are not in it, so the eye-level view from the west
bank shows a bare hill where the photo shows forest. This script adds those trees from the
terrain data, not from a guess:

  CHM = DSM - DTM (same grid)  ->  tree tops = local maxima of the CHM, with a window that grows
  with the tree's height (a tall tree has a wide crown)  ->  one veg:SolitaryVegetationObject each.

What each value is, per tree:
  - position, ground height    the CHM maximum and the DTM under it (measured);
  - height                     CHM at the top (measured, first-return DSM minus DTM);
  - crown diameter             Popescu et al. 2003 deciduous allometry from the height (a model:
                               attribute dimension_source says so);
  - species                    NULL. The CHM does not tell it. Colour class 'unknown' (the
                               "species not recorded" calendar, a generic deciduous year).
  - gmlid                      hilltree_<uuid5(source, rounded x/y in EPSG:32632)>: deterministic,
                               the same run gives the same ids.

Masks: an optional woodland polygon file (GeoJSON, EPSG:4326, e.g. BDTRE vegetation areas) keeps
only tops inside it. Tops on a building footprint (lod0 of the torino buildings in the DB) or within
3 m of a census tree are always dropped, so nothing is counted twice.

Run from the repo root in the webgis env (rasterio, scipy, pyproj, psycopg2):
  python cim-database/dynamizer/trees/hill_trees.py --dsm dsm.tif --dtm dtm.tif --source <name> \
         --geojson /tmp/hill_trees.geojson                      # detect only, write the points
  python cim-database/dynamizer/trees/hill_trees.py ... --load            # + DB, dry run (rolls back)
  python cim-database/dynamizer/trees/hill_trees.py ... --load --commit   # keep it
  python cim-database/dynamizer/trees/hill_trees.py --revert --commit     # remove every hill tree
then rebuild the tree tiles with both lineages:
  python cim-database/dynamizer/trees/trees_to_3dtiles.py /tmp/torino_trees_3dtiles \
         --lineage torino_v2_trees --lineage torino_hill_trees_chm
"""
from __future__ import annotations

import argparse
import io
import json
import math
import sys
import time
import uuid
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load_tree_phenology as L  # noqa: E402  (password, prototypes, materials)
import phenology as ph  # noqa: E402

LINEAGE = "torino_hill_trees_chm"
REASON = "tree tops detected on a LiDAR canopy height model (hill_trees.py)"
OC_SOLITARY_VEG = 7                    # 3DCityDB 4.x objectclass SolitaryVegetationObject
COLOUR_CLASS = "unknown"               # species not recorded
NS = uuid.UUID("6f1d3a52-6c1e-5b8e-9d43-7a0c1f2e9b11")   # namespace of the hill tree ids
CRS_METRIC = 32632

# The hill as seen from Ponte Isabella and further along the bank: Valentino to Sassi,
# Po (west) to the ridge of Superga / Eremo (east). lon_min, lat_min, lon_max, lat_max.
HILL_BBOX = (7.6830, 45.0250, 7.7550, 45.0900)


# ---------------------------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------------------------
def crown_diameter(h: np.ndarray) -> np.ndarray:
    """Crown width [m] from tree height [m]: Popescu, Wynne & Nelson 2003, deciduous."""
    return 3.09632 + 0.00895 * h ** 2


def read_grid(path: Path, bbox_utm=None):
    """(array float64 with NaN for nodata, affine transform, crs) clipped to bbox_utm."""
    import rasterio
    from rasterio.windows import from_bounds

    with rasterio.open(path) as src:
        if src.crs is None or src.crs.to_epsg() != CRS_METRIC:
            raise SystemExit(f"{path}: CRS {src.crs} - reproject to EPSG:{CRS_METRIC} first (gdalwarp -t_srs)")
        win = from_bounds(*bbox_utm, transform=src.transform).round_offsets().round_lengths() if bbox_utm else None
        a = src.read(1, window=win, masked=True).astype("float64").filled(np.nan)
        tr = src.window_transform(win) if win else src.transform
    return a, tr


def detect(dsm: np.ndarray, dtm: np.ndarray, tr, min_height: float, max_height: float):
    """Tree tops: [(x, y, ground_z, height)] in EPSG:32632."""
    from scipy import ndimage

    if dsm.shape != dtm.shape:
        raise SystemExit(f"DSM {dsm.shape} and DTM {dtm.shape} are not on the same grid")
    px = abs(tr.a)
    if abs(abs(tr.e) - px) > 1e-6:
        raise SystemExit("non-square pixels")
    chm = dsm - dtm
    chm[~np.isfinite(chm) | (chm < 0)] = 0
    chm[chm > max_height] = 0          # cranes, pylons, spikes
    # light smoothing against branch-level spikes, more for fine grids
    sig = max(0.0, 1.0 / px)           # 1 m
    chm_s = ndimage.gaussian_filter(chm, sig) if sig >= 0.5 else chm

    # variable window: a top must be the maximum within half its crown width
    tops = np.zeros(chm.shape, bool)
    for h_lo in np.arange(min_height, max_height, 5.0):
        band = (chm_s >= h_lo) & (chm_s < h_lo + 5)
        if not band.any():
            continue
        r_px = max(1, int(round(crown_diameter(h_lo + 2.5) / 2 / px)))
        yy, xx = np.ogrid[-r_px:r_px + 1, -r_px:r_px + 1]
        fp = xx ** 2 + yy ** 2 <= r_px ** 2
        tops |= band & (chm_s == ndimage.maximum_filter(chm_s, footprint=fp, mode="nearest"))
    # flat plateaus give several equal maxima: keep one per connected plateau
    lab, n = ndimage.label(tops)
    if n == 0:
        return []
    rc = np.array(ndimage.center_of_mass(tops, lab, range(1, n + 1)))
    r, c = np.round(rc[:, 0]).astype(int), np.round(rc[:, 1]).astype(int)
    h = chm[r, c]
    g = dtm[r, c]
    ok = (h >= min_height) & np.isfinite(g)
    x = tr.c + (c[ok] + 0.5) * tr.a
    y = tr.f + (r[ok] + 0.5) * tr.e
    return list(zip(x, y, g[ok], h[ok]))


def in_polygons(x, y, path: Path) -> np.ndarray:
    """Mask of the points inside the (Multi)Polygons of a GeoJSON file in EPSG:4326."""
    from pyproj import Transformer
    from shapely import contains_xy
    from shapely.geometry import shape
    from shapely.ops import transform, unary_union

    fwd = Transformer.from_crs(4326, CRS_METRIC, always_xy=True).transform
    feats = json.loads(path.read_text())["features"]
    area = unary_union([transform(fwd, shape(f["geometry"])) for f in feats if f.get("geometry")])
    return contains_xy(area, np.asarray(x), np.asarray(y))


def tree_id(source: str, x: float, y: float) -> str:
    """Deterministic id from the source and the top's position rounded to 0.5 m in EPSG:32632."""
    return "hilltree_" + str(uuid.uuid5(NS, f"{source}:{round(x * 2) / 2:.1f}:{round(y * 2) / 2:.1f}"))


# ---------------------------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------------------------
def drop_known(cur, trees: list[dict], srid: int) -> tuple[list[dict], int, int]:
    """Drop tops on a building footprint or within 3 m of a census tree."""
    cur.execute("CREATE TEMP TABLE tmp_top (k int PRIMARY KEY, x float8, y float8) ON COMMIT DROP")
    buf = io.StringIO("".join(f"{i}\t{t['x']}\t{t['y']}\n" for i, t in enumerate(trees)))
    cur.copy_expert("COPY tmp_top FROM STDIN", buf)
    cur.execute(f"ALTER TABLE tmp_top ADD COLUMN g geometry(Point, {srid})")
    cur.execute(f"UPDATE tmp_top SET g = ST_SetSRID(ST_MakePoint(x, y), {srid})")
    cur.execute("CREATE INDEX ON tmp_top USING gist (g)")
    cur.execute("""SELECT t.k FROM tmp_top t WHERE EXISTS (
                     SELECT 1 FROM citydb.solitary_vegetat_object v
                     JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = %s
                     WHERE ST_DWithin(ST_Force2D(v.lod2_implicit_ref_point), t.g, 3))""", (L.TREE_LINEAGE,))
    near_census = {r[0] for r in cur.fetchall()}
    cur.execute("""SELECT t.k FROM tmp_top t WHERE EXISTS (
                     SELECT 1 FROM citydb.building b
                     WHERE b.lod0_footprint_id IS NOT NULL AND EXISTS (
                       SELECT 1 FROM citydb.surface_geometry s
                       WHERE s.root_id = b.lod0_footprint_id AND s.geometry IS NOT NULL
                         AND ST_Intersects(ST_Force2D(s.geometry), t.g)))""")
    on_building = {r[0] for r in cur.fetchall()}
    if not on_building:
        # no lod0 footprints: fall back on the object envelopes of the buildings
        cur.execute("""SELECT t.k FROM tmp_top t WHERE EXISTS (
                         SELECT 1 FROM citydb.cityobject c WHERE c.objectclass_id = 26
                           AND c.envelope && t.g AND ST_Intersects(ST_Force2D(c.envelope), t.g))""")
        on_building = {r[0] for r in cur.fetchall()}
    keep = [t for i, t in enumerate(trees) if i not in near_census and i not in on_building]
    return keep, len(near_census), len(on_building - near_census)


def scale_model(cur) -> dict[str, tuple[float, float, float]]:
    """Per deciduous broadleaf shape group of the census: (median height, scale z per m of height,
    scale xy per m of crown). The prototypes are unit shapes scaled by the transformation diagonal,
    so the hill trees use the same scale per metre as the census trees of the same group."""
    cur.execute("""
        SELECT g.strval,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY v.height),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY split_part(v.lod2_implicit_transformation, ' ', 11)::float8 / v.height),
               percentile_cont(0.5) WITHIN GROUP (ORDER BY split_part(v.lod2_implicit_transformation, ' ', 1)::float8 / v.crown_diameter)
        FROM citydb.solitary_vegetat_object v
        JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = %s
        JOIN citydb.cityobject_genericattrib g ON g.cityobject_id = v.id AND g.attrname = 'shape_group'
        WHERE v.height > 0 AND v.crown_diameter > 0
        GROUP BY g.strval""", (L.TREE_LINEAGE,))
    groups = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}
    broad = {k: v for k, v in groups.items() if "broadleaf" in k}
    if not broad:
        raise SystemExit(f"no broadleaf shape group among {sorted(groups)}")
    return broad


def load(cur, trees: list[dict], source: str, replace: bool) -> None:
    t0 = time.time()
    existing = L.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (LINEAGE,))
    if existing and not replace:
        raise SystemExit(f"{existing} objects with lineage {LINEAGE} exist: use --replace")
    if existing:
        cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s)", (LINEAGE,))
        print(f"replace: {existing} hill trees of the previous load deleted")
    srid = L.one(cur, """SELECT ST_SRID(v.lod2_implicit_ref_point) FROM citydb.solitary_vegetat_object v
                         JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = %s LIMIT 1""", (L.TREE_LINEAGE,))
    if srid != CRS_METRIC:
        raise SystemExit(f"census trees are in EPSG:{srid}, expected {CRS_METRIC}")

    trees, n_census, n_building = drop_known(cur, trees, srid)
    print(f"dropped {n_census} tops next to a census tree, {n_building} on a building; {len(trees)} left")

    groups = scale_model(cur)
    appearance_id = L.one(cur, "SELECT id FROM citydb.appearance WHERE gmlid = %s", (L.APPEARANCE,))
    trunk_mat = L.one(cur, "SELECT id FROM citydb.surface_data WHERE gmlid = %s", (L.TRUNK_MATERIAL,))
    if not appearance_id or not trunk_mat:
        raise SystemExit("tree appearance / trunk material not found: load the census trees and phenology first")
    leaf_mat = L.upsert_material(cur, appearance_id, ph.CLASSES[COLOUR_CLASS])
    protos = {g: L.copy_prototype(cur, g, COLOUR_CLASS, trunk_mat, leaf_mat) for g in groups}
    hmed = sorted(groups.items(), key=lambda kv: kv[1][0])
    print("shape groups: " + ", ".join(f"{g} (median {v[0]:.1f} m)" for g, v in hmed))

    rows, attrs = [], []
    for t in trees:
        g = min(groups, key=lambda k: abs(groups[k][0] - t["height"]))
        _, kz, kxy = groups[g]
        sxy, sz = kxy * t["crown"], kz * t["height"]
        tm = f"{sxy:.4f} 0 0 0 0 {sxy:.4f} 0 0 0 0 {sz:.4f} 0 0 0 0 1"
        rows.append((t["gmlid"], t["x"], t["y"], t["z"], t["height"], t["crown"], protos[g], tm))
        attrs.append((t["gmlid"], g))

    cur.execute("""CREATE TEMP TABLE tmp_hill (gmlid text PRIMARY KEY, x float8, y float8, z float8, h float8,
                   cd float8, impl bigint, tm text) ON COMMIT DROP""")
    cur.copy_expert("COPY tmp_hill FROM STDIN",
                    io.StringIO("".join("\t".join(str(v) for v in r) + "\n" for r in rows)))
    half = "GREATEST(t.cd, 1) / 2"
    cur.execute(f"""
        INSERT INTO citydb.cityobject (objectclass_id, gmlid, name, description, envelope, creation_date,
                                       last_modification_date, updating_person, reason_for_update, lineage)
        SELECT %s, t.gmlid, 'hill tree (species not recorded)', %s,
               ST_SetSRID(citydb.box2envelope(ST_3DMakeBox(ST_MakePoint(t.x - {half}, t.y - {half}, t.z),
                                       ST_MakePoint(t.x + {half}, t.y + {half}, t.z + t.h))), {srid}),
               now(), now(), current_user, %s, %s
        FROM tmp_hill t""",
                (OC_SOLITARY_VEG, f"tree top on the canopy height model of {source}", REASON, LINEAGE))
    cur.execute(f"""
        INSERT INTO citydb.solitary_vegetat_object
          (id, objectclass_id, species, height, height_unit, crown_diameter, crown_diameter_unit,
           lod2_implicit_rep_id, lod2_implicit_ref_point, lod2_implicit_transformation)
        SELECT c.id, %s, NULL, t.h, 'm', t.cd, 'm', t.impl,
               ST_SetSRID(ST_MakePoint(t.x, t.y, t.z), {srid}), t.tm
        FROM tmp_hill t JOIN citydb.cityobject c ON c.gmlid = t.gmlid AND c.lineage = %s""",
                (OC_SOLITARY_VEG, LINEAGE))
    n = cur.rowcount
    cur.execute("CREATE TEMP TABLE tmp_hill_attr (gmlid text, name text, val text) ON COMMIT DROP")
    lines = []
    for gmlid, g in attrs:
        lines += [f"{gmlid}\tshape_group\t{g}", f"{gmlid}\tcrown_colour_class\t{COLOUR_CLASS}",
                  f"{gmlid}\tdimension_source\theight: CHM ({source}); crown: Popescu 2003 deciduous allometry",
                  f"{gmlid}\tsite\thill (collina), {source}"]
    cur.copy_expert("COPY tmp_hill_attr FROM STDIN", io.StringIO("\n".join(lines) + "\n"))
    cur.execute("""INSERT INTO citydb.cityobject_genericattrib
                     (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, cityobject_id)
                   SELECT x.gid, NULL, x.gid, x.name, %s, x.val, x.id
                   FROM (SELECT nextval('citydb.cityobject_genericatt_seq') AS gid, a.name, a.val, c.id
                         FROM tmp_hill_attr a JOIN citydb.cityobject c ON c.gmlid = a.gmlid AND c.lineage = %s) x""",
                (L.GENATTR_STRING, LINEAGE))
    print(f"{n} hill trees loaded (lineage {LINEAGE})  [{time.time() - t0:.1f} s]")


def check(cur) -> None:
    cur.execute("""SELECT count(*), round(avg(v.height)::numeric, 1), round(max(v.height)::numeric, 1),
                          round(avg(v.crown_diameter)::numeric, 1)
                   FROM citydb.solitary_vegetat_object v JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = %s""",
                (LINEAGE,))
    n, h, hmax, cd = cur.fetchone()
    print(f"check: {n} hill trees, height mean {h} m / max {hmax} m, crown mean {cd} m")


# ---------------------------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsm", type=Path, help="first-return DSM GeoTIFF, EPSG:32632")
    ap.add_argument("--dtm", type=Path, help="DTM GeoTIFF on the same grid")
    ap.add_argument("--source", help="name of the LiDAR product, kept on every tree (e.g. piemonte_ice_2010_dsm5m)")
    ap.add_argument("--bbox", type=float, nargs=4, default=HILL_BBOX, metavar=("LON0", "LAT0", "LON1", "LAT1"))
    ap.add_argument("--woodland", type=Path, help="GeoJSON (EPSG:4326) of wooded areas: keep only tops inside")
    ap.add_argument("--min-height", type=float, default=5.0, help="lowest tree top [m above ground]")
    ap.add_argument("--max-height", type=float, default=45.0, help="CHM above this is not a tree [m]")
    ap.add_argument("--geojson", type=Path, help="write the detected tops here (EPSG:4326)")
    ap.add_argument("--load", action="store_true", help="load the tops into the DB")
    ap.add_argument("--replace", action="store_true", help="delete the hill trees of a previous load first")
    ap.add_argument("--revert", action="store_true", help="delete every hill tree")
    ap.add_argument("--commit", action="store_true", help="commit (default: roll back after the checks)")
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--dbname", default="citydb")
    ap.add_argument("--user", default="cim_wizard_user")
    a = ap.parse_args()

    trees: list[dict] = []
    if not a.revert:
        if not (a.dsm and a.dtm and a.source):
            ap.error("--dsm, --dtm and --source are needed (or --revert)")
        from pyproj import Transformer

        to_utm = Transformer.from_crs(4326, CRS_METRIC, always_xy=True)
        x0, y0 = to_utm.transform(a.bbox[0], a.bbox[1])
        x1, y1 = to_utm.transform(a.bbox[2], a.bbox[3])
        bb = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        t0 = time.time()
        dsm, tr = read_grid(a.dsm, bb)
        dtm, tr2 = read_grid(a.dtm, bb)
        if tr != tr2:
            raise SystemExit(f"DSM and DTM grids differ:\n{tr}\n{tr2}")
        tops = detect(dsm, dtm, tr, a.min_height, a.max_height)
        print(f"{len(tops)} tree tops on {dsm.shape[1]} x {dsm.shape[0]} px at {abs(tr.a):g} m  "
              f"[{time.time() - t0:.1f} s]")
        if a.woodland and tops:
            m = in_polygons([t[0] for t in tops], [t[1] for t in tops], a.woodland)
            tops = [t for t, k in zip(tops, m) if k]
            print(f"{len(tops)} inside the woodland of {a.woodland.name}")
        for x, y, z, h in tops:
            trees.append({"gmlid": tree_id(a.source, x, y), "x": float(x), "y": float(y), "z": float(z),
                          "height": round(float(h), 2), "crown": round(float(crown_diameter(h)), 2)})
        if len({t["gmlid"] for t in trees}) != len(trees):
            raise SystemExit("two tops share an id (closer than 0.5 m): check the grid")
        if a.geojson:
            lon, lat = Transformer.from_crs(CRS_METRIC, 4326, always_xy=True).transform(
                [t["x"] for t in trees], [t["y"] for t in trees])
            a.geojson.write_text(json.dumps({"type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lo, 7), round(la, 7)]},
                 "properties": {"gmlid": t["gmlid"], "height_m": t["height"], "crown_diameter_m": t["crown"],
                                "ground_z": round(t["z"], 2), "source": a.source}}
                for t, lo, la in zip(trees, lon, lat)]}))
            print(f"wrote {a.geojson}")
        if not a.load:
            return

    import psycopg2

    conn = psycopg2.connect(host=a.host, port=a.port, dbname=a.dbname, user=a.user, password=L.password(),
                            application_name="hill_trees")
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            if a.revert:
                cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s)", (LINEAGE,))
                print(f"deleted the hill trees (lineage {LINEAGE})")
            else:
                load(cur, trees, a.source, a.replace)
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
