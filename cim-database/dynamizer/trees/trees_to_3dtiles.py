"""Torino street trees from 3DCityDB -> instanced 3D Tiles 1.1 layer for the 3DCityDB web client.

Each tree is a GPU instance (EXT_mesh_gpu_instancing) of its shape prototype, placed and scaled
exactly as its lod2 ImplicitGeometry in the database (reference point + transformation matrix).
Crowns get the static (summer) colour of the tree's crown material mat_leaf_<class>; trunks the
mat_trunk colour. Every crown instance is a feature (EXT_instance_features) with a row in an
EXT_structural_metadata property table (gmlid, species, crown_colour_class, dynamizer, ...), so a
click shows the tree, and tree-phenology.js can restyle crowns by class as the Dynamizers say.
Trunks carry no feature id, so styling leaves them brown.

Layout: a 500 m grid in EPSG:32632. root -> one empty node per cell (geometricError GE_CELL)
-> its content tile (geometricError 0). The cell node only refines, i.e. loads its trees, when the
camera is within roughly GE_CELL x 50 m of it, so far-away trees cost nothing.

Run from the repo root in the webgis env (DB password: PGPASSWORD or citydb_gateway/.env):
  python cim-database/dynamizer/trees/trees_to_3dtiles.py <out_dir>
then publish <out_dir> as webmap-data/torino_trees_3dtiles (viewer/publish.sh does it).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import struct
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import psycopg2
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load_tree_phenology as L  # noqa: E402  (db password, names)
import phenology as ph  # noqa: E402

CELL = 500.0      # m, tile size in EPSG:32632
GE_CELL = 40.0    # geometric error of a cell node: trees load within ~2 km at msse 16
WGS84_A, WGS84_E2 = 6378137.0, 6.69437999014e-3


# ---------------------------------------------------------------------------
# Geodesy
# ---------------------------------------------------------------------------
def ecef(lon, lat, h):
    lon, lat = np.radians(lon), np.radians(lat)
    n = WGS84_A / np.sqrt(1 - WGS84_E2 * np.sin(lat) ** 2)
    return np.stack([(n + h) * np.cos(lat) * np.cos(lon), (n + h) * np.cos(lat) * np.sin(lon),
                     (n * (1 - WGS84_E2) + h) * np.sin(lat)], axis=-1)


def enu_frame(lon0, lat0):
    """Rows: east, north, up unit vectors in ECEF."""
    lo, la = math.radians(lon0), math.radians(lat0)
    e = np.array([-math.sin(lo), math.cos(lo), 0.0])
    n = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
    u = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
    return np.stack([e, n, u])


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
TREE_SQL = """
SELECT c.gmlid, coalesce(v.species, ''), coalesce(v.class, ''), v.height, v.crown_diameter,
       ST_X(v.lod2_implicit_ref_point), ST_Y(v.lod2_implicit_ref_point), ST_Z(v.lod2_implicit_ref_point),
       v.lod2_implicit_transformation, ig.gmlid,
       (SELECT jsonb_object_agg(g.attrname, g.strval) FROM citydb.cityobject_genericattrib g
         WHERE g.cityobject_id = v.id AND g.datatype = 1) AS attrs
FROM citydb.solitary_vegetat_object v
JOIN citydb.cityobject c ON c.id = v.id AND c.lineage = ANY(%s)
JOIN citydb.implicit_geometry ig ON ig.id = v.lod2_implicit_rep_id
ORDER BY c.gmlid
"""

PROTO_SQL = """
SELECT ig.gmlid, s.gmlid, ST_AsBinary(s.implicit_geometry)
FROM citydb.implicit_geometry ig
JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.implicit_geometry IS NOT NULL
WHERE ig.gmlid = ANY(%s)
ORDER BY ig.gmlid, s.id
"""


def parse_polygon_wkb(b: bytes) -> np.ndarray:
    """Exterior ring of a (Z) polygon WKB, without the closing point."""
    b = bytes(b)
    bo = "<" if b[0] == 1 else ">"
    gtype = struct.unpack(bo + "I", b[1:5])[0]
    has_z = (gtype & 0x80000000) or (gtype // 1000 in (1, 3)) or gtype in (1003,)
    dim = 3 if has_z else 2
    nrings = struct.unpack(bo + "I", b[5:9])[0]
    assert nrings >= 1
    npts = struct.unpack(bo + "I", b[9:13])[0]
    pts = np.frombuffer(b, dtype=bo + "f8", count=npts * dim, offset=13).reshape(npts, dim)
    if dim == 2:
        pts = np.column_stack([pts, np.zeros(npts)])
    return pts[:-1] if np.allclose(pts[0], pts[-1]) else pts


def smooth_mesh(polys: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fan-triangulate polygons, weld equal positions, area-weighted vertex normals.
    Returns (positions (n,3), normals (n,3), indices (k,3)) in prototype axes (z up)."""
    verts, index, tris = [], {}, []
    for p in polys:
        ids = []
        for v in p:
            key = tuple(np.round(v, 6))
            if key not in index:
                index[key] = len(verts)
                verts.append(v)
            ids.append(index[key])
        for i in range(1, len(ids) - 1):
            if len({ids[0], ids[i], ids[i + 1]}) == 3:
                tris.append((ids[0], ids[i], ids[i + 1]))
    P, T = np.array(verts, float), np.array(tris, np.int64)
    fn = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    N = np.zeros_like(P)
    for k in range(3):
        np.add.at(N, T[:, k], fn)
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    return P, N, T


def to_gltf_axes(P: np.ndarray) -> np.ndarray:
    """(east, north, up) -> glTF y-up (x east, y up, z south)."""
    return np.column_stack([P[:, 0], P[:, 2], -P[:, 1]])


# ---------------------------------------------------------------------------
# GLB writer
# ---------------------------------------------------------------------------
class Glb:
    def __init__(self):
        self.bin = bytearray()
        self.views, self.accessors = [], []

    def view(self, data: bytes, target=None) -> int:
        while len(self.bin) % 8:
            self.bin += b"\0"
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            v["target"] = target
        self.bin += data
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, arr: np.ndarray, typ: str, *, minmax=False, target=34962, ctype=5126) -> int:
        dtype = {5126: "<f4", 5123: "<u2", 5125: "<u4"}[ctype]
        a = {"bufferView": self.view(np.ascontiguousarray(arr, dtype=dtype).tobytes(), target),
             "componentType": ctype, "count": int(arr.shape[0]), "type": typ}
        if minmax:
            a["min"] = np.asarray(arr, float).reshape(arr.shape[0], -1).min(axis=0).tolist()
            a["max"] = np.asarray(arr, float).reshape(arr.shape[0], -1).max(axis=0).tolist()
        self.accessors.append(a)
        return len(self.accessors) - 1

    def write(self, path: Path, gltf: dict) -> int:
        gltf["accessors"], gltf["bufferViews"] = self.accessors, self.views
        gltf["buffers"] = [{"byteLength": len(self.bin)}]
        js = json.dumps(gltf, separators=(",", ":")).encode()
        js += b" " * ((4 - len(js) % 4) % 4)
        self.bin += b"\0" * ((4 - len(self.bin) % 4) % 4)
        data = (struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(self.bin))
                + struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(self.bin), b"BIN\0") + self.bin)
        path.write_bytes(data)
        return len(data)


PROPS = [  # (property, type, description)
    ("gmlid", "STRING", "gml:id in 3DCityDB"),
    ("species", "STRING", "veg:species"),
    ("crown_colour_class", "STRING", "colour class (tree attribute)"),
    ("colour_class_label", "STRING", ""),
    ("leaf_habit", "STRING", ""),
    ("dynamizer", "STRING", "Dynamizer that changes the crown colour"),
    ("crown_material", "STRING", "X3DMaterial of the crown"),
    ("veg_class", "STRING", "veg:class"),
    ("shape_group", "STRING", ""),
    ("height_m", "FLOAT64", "veg:height"),
    ("crown_diameter_m", "FLOAT64", "veg:crownDiameter"),
    ("age_class", "STRING", "census age class"),
    ("site", "STRING", "census site"),
    ("dimension_source", "STRING", ""),
    ("id_posto_pianta", "STRING", "census tree position id"),
]


def write_tile(path: Path, trees: list[dict], origin_ecef: np.ndarray, R: np.ndarray, protos: dict,
               colours: dict, trunk_rgb) -> int:
    g = Glb()
    n = len(trees)
    local = (np.array([t["ecef"] for t in trees]) - origin_ecef) @ R.T     # (e, n, u)
    trans = to_gltf_axes(local)
    scale = np.array([[t["sx"], t["sz"], t["sy"]] for t in trees])         # glTF x=east, y=up, z=south

    materials, mat_index = [], {}

    def material(key, rgb):
        if key not in mat_index:
            mat_index[key] = len(materials)
            materials.append({"name": key, "pbrMetallicRoughness": {
                "baseColorFactor": [*[c ** 2.2 for c in rgb], 1.0],  # sRGB -> linear
                "metallicFactor": 0.0, "roughnessFactor": 0.95}})
        return mat_index[key]

    geo_cache, meshes, nodes = {}, [], []

    def geometry(group, part):
        key = (group, part)
        if key not in geo_cache:
            P, N, T = protos[group][part]
            geo_cache[key] = {"POSITION": g.accessor(to_gltf_axes(P), "VEC3", minmax=True),
                              "NORMAL": g.accessor(to_gltf_axes(N), "VEC3"),
                              "indices": g.accessor(T.reshape(-1), "SCALAR", target=34963,
                                                    ctype=5123 if T.max() < 65535 else 5125)}
        return geo_cache[key]

    by_group = defaultdict(list)
    by_crown = defaultdict(list)
    for i, t in enumerate(trees):
        by_group[t["group"]].append(i)
        by_crown[(t["group"], t["cls"])].append(i)

    def instanced_node(name, mesh_attrs, mat, idx, with_features):
        idx = np.array(idx)
        meshes.append({"name": name, "primitives": [{"attributes": {"POSITION": mesh_attrs["POSITION"],
                                                                     "NORMAL": mesh_attrs["NORMAL"]},
                                                      "indices": mesh_attrs["indices"], "material": mat, "mode": 4}]})
        inst = {"TRANSLATION": g.accessor(trans[idx], "VEC3", target=None),
                "SCALE": g.accessor(scale[idx], "VEC3", target=None)}
        ext = {"EXT_mesh_gpu_instancing": {"attributes": inst}}
        if with_features:
            inst["_FEATURE_ID_0"] = g.accessor(idx.astype(float), "SCALAR", target=None)
            ext["EXT_instance_features"] = {"featureIds": [{"featureCount": n, "attribute": 0, "propertyTable": 0}]}
        nodes.append({"name": name, "mesh": len(meshes) - 1, "extensions": ext})

    trunk_mat = material("mat_trunk", trunk_rgb)
    for (group, cls), idx in sorted(by_crown.items()):
        instanced_node(f"crown_{group}__{cls}", geometry(group, "crown"),
                       material(L.mat_gmlid(cls), colours[cls]), idx, True)
    for group, idx in sorted(by_group.items()):
        instanced_node(f"trunk_{group}", geometry(group, "trunk"), trunk_mat, idx, False)

    cls_props, tbl_props = {}, {}
    for name, typ, desc in PROPS:
        values = [t["props"][name] for t in trees]
        if typ == "STRING":
            enc = [str(v if v is not None else "").encode("utf-8") for v in values]
            offs = np.cumsum([0] + [len(e) for e in enc]).astype("<u4")
            tbl_props[name] = {"values": g.view(b"".join(enc)), "stringOffsets": g.view(offs.tobytes())}
            cls_props[name] = {"type": "STRING"}
        else:
            tbl_props[name] = {"values": g.view(np.asarray([np.nan if v is None else v for v in values], "<f8").tobytes())}
            cls_props[name] = {"type": "SCALAR", "componentType": "FLOAT64"}
        if desc:
            cls_props[name]["description"] = desc
    gltf = {
        "asset": {"version": "2.0", "generator": "trees_to_3dtiles.py"},
        "extensionsUsed": ["EXT_mesh_gpu_instancing", "EXT_instance_features", "EXT_structural_metadata"],
        "extensionsRequired": ["EXT_mesh_gpu_instancing"],
        "extensions": {"EXT_structural_metadata": {
            "schema": {"id": "torino_trees", "classes": {"tree": {"name": "Street tree", "properties": cls_props}}},
            "propertyTables": [{"name": "trees", "class": "tree", "count": n, "properties": tbl_props}]}},
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes, "meshes": meshes, "materials": materials,
    }
    return g.write(path, gltf)


def region(lon, lat, hmin, hmax, pad_deg=0.0):
    return [math.radians(float(np.min(lon)) - pad_deg), math.radians(float(np.min(lat)) - pad_deg),
            math.radians(float(np.max(lon)) + pad_deg), math.radians(float(np.max(lat)) + pad_deg),
            float(hmin), float(hmax)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--lineage", action="append",
                    help="tree lineage(s) to include; repeat for more (default: the census trees). "
                         "Add torino_hill_trees_chm for the hill trees of hill_trees.py")
    ap.add_argument("--limit-cells", type=int, default=0, help="only the first N cells (testing)")
    a = ap.parse_args()
    t0 = time.time()

    conn = psycopg2.connect(host=a.host, port=a.port, dbname="citydb", user="cim_wizard_user",
                            password=L.password(), application_name="trees_to_3dtiles")
    with conn, conn.cursor() as cur:
        cur.execute(TREE_SQL, (a.lineage or [L.TREE_LINEAGE],))
        rows = cur.fetchall()
        base = sorted({"proto_" + (r[10] or {}).get("shape_group", "") for r in rows})
        cur.execute(PROTO_SQL, (base,))
        proto_rows = cur.fetchall()
        cur.execute("SELECT gmlid, x3d_diffuse_color FROM citydb.surface_data "
                    "WHERE gmlid LIKE 'mat\\_leaf\\_%%' OR gmlid = %s", (L.TRUNK_MATERIAL,))
        mats = {gid: tuple(float(x) for x in col.split()) for gid, col in cur.fetchall()}
    conn.close()
    print(f"{len(rows)} trees, {len(base)} shape prototypes, {len(mats)} materials  [{time.time() - t0:.1f} s]")

    polys = defaultdict(lambda: {"trunk": [], "crown": []})
    for proto, sg_gmlid, wkb in proto_rows:
        part = sg_gmlid[len(proto):]
        polys[proto[len("proto_"):]]["trunk" if part.startswith("_t") else "crown"].append(parse_polygon_wkb(wkb))
    protos = {grp: {k: smooth_mesh(v) for k, v in parts.items()} for grp, parts in polys.items()}
    colours = {gid[len("mat_leaf_"):]: rgb for gid, rgb in mats.items() if gid.startswith("mat_leaf_")}
    trunk_rgb = mats[L.TRUNK_MATERIAL]

    xs = np.array([r[5] for r in rows]); ys = np.array([r[6] for r in rows]); zs = np.array([r[7] for r in rows])
    lon, lat = Transformer.from_crs(32632, 4326, always_xy=True).transform(xs, ys)
    E = ecef(lon, lat, zs)
    trees = []
    for i, r in enumerate(rows):
        gmlid, species, vcls, h, cd, x, y, z, tm, proto, attrs = r
        attrs = attrs or {}
        m = np.array([float(v) for v in tm.split()]).reshape(4, 4)
        off = m.copy(); np.fill_diagonal(off, 0)
        assert np.allclose(off, 0), f"{gmlid}: transformation is not a pure scale"
        cls = attrs.get("crown_colour_class") or ph.classify(species, vcls)[0]
        c = ph.CLASSES[cls]
        trees.append({
            "ecef": E[i], "x": x, "y": y, "z": z, "lon": lon[i], "lat": lat[i],
            "sx": m[0, 0], "sy": m[1, 1], "sz": m[2, 2], "group": attrs["shape_group"], "cls": cls,
            "props": {"gmlid": gmlid, "species": species or "(not recorded)", "crown_colour_class": cls,
                      "colour_class_label": c.label, "leaf_habit": c.habit, "dynamizer": f"DYN_tree_leaf_{cls}",
                      "crown_material": L.mat_gmlid(cls), "veg_class": vcls, "shape_group": attrs["shape_group"],
                      "height_m": h, "crown_diameter_m": cd, "age_class": attrs.get("age_class"),
                      "site": attrs.get("site"), "dimension_source": attrs.get("dimension_source"),
                      "id_posto_pianta": attrs.get("id_posto_pianta")}})

    cells = defaultdict(list)
    for t in trees:
        cells[(int(t["x"] // CELL), int(t["y"] // CELL))].append(t)
    keys = sorted(cells)
    if a.limit_cells:
        keys = keys[:a.limit_cells]
    (a.out / "tiles").mkdir(parents=True, exist_ok=True)
    children, total = [], 0
    for k in keys:
        ts = cells[k]
        cx, cy = (k[0] + 0.5) * CELL, (k[1] + 0.5) * CELL
        lon0, lat0 = Transformer.from_crs(32632, 4326, always_xy=True).transform(cx, cy)
        z0 = float(np.median([t["z"] for t in ts]))
        origin = ecef(np.array(lon0), np.array(lat0), np.array(z0))
        R = enu_frame(lon0, lat0)
        uri = f"tiles/{k[0]}_{k[1]}.glb"
        total += write_tile(a.out / uri, ts, origin, R, protos, colours, trunk_rgb)
        transform = np.eye(4)
        transform[:3, :3] = R.T            # columns: east, north, up in ECEF
        transform[:3, 3] = origin
        tlon = np.array([t["lon"] for t in ts]); tlat = np.array([t["lat"] for t in ts])
        zmin = min(t["z"] for t in ts) - 1.0
        zmax = max(t["z"] + t["sz"] for t in ts) + 1.0
        reg = region(tlon, tlat, zmin, zmax, pad_deg=0.0002)
        children.append({
            "boundingVolume": {"region": reg}, "geometricError": GE_CELL, "refine": "ADD",
            "children": [{"boundingVolume": {"region": reg}, "geometricError": 0.0,
                          "transform": transform.T.reshape(-1).tolist(),  # column-major
                          "content": {"uri": uri}}]})
    allreg = [min(c["boundingVolume"]["region"][0] for c in children), min(c["boundingVolume"]["region"][1] for c in children),
              max(c["boundingVolume"]["region"][2] for c in children), max(c["boundingVolume"]["region"][3] for c in children),
              min(c["boundingVolume"]["region"][4] for c in children), max(c["boundingVolume"]["region"][5] for c in children)]
    tileset = {"asset": {"version": "1.1", "generator": "trees_to_3dtiles.py",
                         "tilesetVersion": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
               "geometricError": 2000.0,
               "root": {"boundingVolume": {"region": allreg}, "geometricError": 1000.0, "refine": "ADD",
                        "children": children}}
    (a.out / "tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    n = sum(len(cells[k]) for k in keys)
    print(f"{n} trees in {len(keys)} tiles of {CELL:.0f} m, {total / 1e6:.1f} MB of GLB  [{time.time() - t0:.1f} s]")


if __name__ == "__main__":
    main()
