"""Torino street lamps from 3DCityDB -> instanced 3D Tiles 1.1 layer for the 3DCityDB web client.

Each lamp is a GPU instance (EXT_mesh_gpu_instancing) of its prototype proto_lamp_<mount>_<height>, placed and
turned exactly as its lod2 ImplicitGeometry in the database (reference point + rotation matrix). Per prototype
a tile has three meshes:
  pole  (pole + arm, mat_lamp_pole colour)
  head  (mat_lamp_head colour; custom vertex attribute _LAMP_HEAD = 1)
  pool  a translucent disc of light on the ground under the head (radius 1.2 x height; not part of the CityGML,
        only a way to show the light). Custom attribute _LAMP_POOL = 1 at the centre .. 0 at the edge; its
        material is fully transparent, so the pool shows only when a shader lights it.
Every other vertex has _LAMP_HEAD = 0 and _LAMP_POOL = -1, so one CustomShader can light heads and pools
(street-lamps.js does it, from the lamp Dynamizer). Pole and head instances are features (EXT_instance_features)
with an EXT_structural_metadata row per lamp (gmlid, source, road, mount, height, power, flux, ...), so a click
shows the lamp; pools are not pickable.

Layout as the trees: a 500 m grid in EPSG:32632, one content tile per cell, loaded within ~2 km.

  python cim-database/public_lighting/lamps_to_3dtiles.py <out_dir>
then publish <out_dir> as webmap-data/torino_street_lamps_3dtiles.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import psycopg2
from pyproj import Transformer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dynamizer/trees"))
import trees_to_3dtiles as T  # noqa: E402  (Glb, ecef, enu_frame, parse_polygon_wkb, to_gltf_axes, region)
import load_street_lamps as S  # noqa: E402

CELL, GE_CELL = 500.0, 40.0
POOL_SEGMENTS, POOL_LIFT = 24, 0.3

LAMP_SQL = """
SELECT c.gmlid, ST_X(f.lod2_implicit_ref_point), ST_Y(f.lod2_implicit_ref_point), ST_Z(f.lod2_implicit_ref_point),
       f.lod2_implicit_transformation, ig.gmlid,
       (SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.realval::text)) FROM citydb.cityobject_genericattrib g
         WHERE g.cityobject_id = f.id) AS attrs
FROM citydb.city_furniture f
JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
JOIN citydb.implicit_geometry ig ON ig.id = f.lod2_implicit_rep_id
ORDER BY c.gmlid
"""
PROTO_SQL = """
SELECT ig.gmlid, s.gmlid, ST_AsBinary(s.implicit_geometry)
FROM citydb.implicit_geometry ig
JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.implicit_geometry IS NOT NULL
WHERE ig.gmlid LIKE 'proto\\_lamp\\_%%'
ORDER BY ig.gmlid, s.id
"""
PROPS = [
    ("gmlid", "STRING", "gml:id in 3DCityDB (frn:CityFurniture)"),
    ("lamp_source", "STRING", "osm = mapped in OpenStreetMap; estimated = placed along a lit road"),
    ("osm_ref", "STRING", "OSM node (real lamp) or way (the lit road)"),
    ("road_class", "STRING", "OSM highway class of the road"),
    ("road_name", "STRING", ""),
    ("mount", "STRING", ""),
    ("height_m", "FLOAT64", ""),
    ("power_W", "FLOAT64", ""),
    ("luminous_flux_lm", "FLOAT64", ""),
    ("estimated", "STRING", "attributes that are assumptions, not data"),
    ("dynamizer", "STRING", "Dynamizer that switches the light"),
]


def flat_mesh(polys: list[np.ndarray]):
    """Fan-triangulated polygons with one normal per face (boxes stay crisp)."""
    P, N, I = [], [], []
    for p in polys:
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n = n / (np.linalg.norm(n) or 1.0)
        base = len(P)
        P.extend(p)
        N.extend([n] * len(p))
        I.extend((base, base + i, base + i + 1) for i in range(1, len(p) - 1))
    return np.array(P, float), np.array(N, float), np.array(I, np.int64)


def pool_mesh(cx: float, radius: float):
    ang = np.linspace(0, 2 * np.pi, POOL_SEGMENTS, endpoint=False)
    P = np.vstack([[cx, 0.0, POOL_LIFT], np.column_stack([cx + radius * np.cos(ang), radius * np.sin(ang),
                                                          np.full(POOL_SEGMENTS, POOL_LIFT)])])
    N = np.tile([0.0, 0.0, 1.0], (len(P), 1))
    I = np.array([(0, i, i % POOL_SEGMENTS + 1) for i in range(1, POOL_SEGMENTS + 1)], np.int64)
    fall = np.r_[1.0, np.zeros(POOL_SEGMENTS)]
    return P, N, I, fall


def build_protos(rows) -> dict[str, dict]:
    polys = defaultdict(lambda: {"pole": [], "head": []})
    for proto, sg, wkb in rows:
        part = sg[len(proto) + 1:]
        polys[proto]["head" if part.startswith("h") else "pole"].append(T.parse_polygon_wkb(wkb))
    out = {}
    for proto, parts in polys.items():
        head = np.vstack(parts["head"])
        h = float(head[:, 2].max())
        cx = float((head[:, 0].min() + head[:, 0].max()) / 2)
        out[proto] = {"pole": flat_mesh(parts["pole"]) if parts["pole"] else None, "head": flat_mesh(parts["head"]),
                      "pool": pool_mesh(cx, max(2.5, 1.2 * h)), "height": h}
    return out


def write_tile(path: Path, lamps: list[dict], origin, R, protos, colours) -> int:
    g = T.Glb()
    n = len(lamps)
    local = (np.array([l["ecef"] for l in lamps]) - origin) @ R.T
    trans = T.to_gltf_axes(local)
    # rotation theta about up (ENU) = rotation theta about +y in glTF axes; quaternion (x, y, z, w)
    rot = np.array([[0.0, math.sin(l["theta"] / 2), 0.0, math.cos(l["theta"] / 2)] for l in lamps])
    materials = [
        {"name": S.MAT_POLE, "pbrMetallicRoughness": {"baseColorFactor": [*[c ** 2.2 for c in colours[S.MAT_POLE]], 1.0],
                                                       "metallicFactor": 0.3, "roughnessFactor": 0.6}},
        {"name": S.MAT_HEAD, "pbrMetallicRoughness": {"baseColorFactor": [*[c ** 2.2 for c in colours[S.MAT_HEAD]], 1.0],
                                                       "metallicFactor": 0.0, "roughnessFactor": 0.5}},
        {"name": "light_pool", "alphaMode": "BLEND", "doubleSided": True,
         "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.85, 0.55, 0.0], "metallicFactor": 0.0, "roughnessFactor": 1.0}},
    ]
    meshes, nodes, cache = [], [], {}

    def prim(key, P, N, I, head: float, pool):
        if key not in cache:
            cnt = len(P)
            cache[key] = {"POSITION": g.accessor(T.to_gltf_axes(P), "VEC3", minmax=True),
                          "NORMAL": g.accessor(T.to_gltf_axes(N), "VEC3"),
                          "_LAMP_HEAD": g.accessor(np.full(cnt, head), "SCALAR"),
                          "_LAMP_POOL": g.accessor(np.full(cnt, -1.0) if pool is None else pool, "SCALAR"),
                          "indices": g.accessor(I.reshape(-1), "SCALAR", target=34963, ctype=5123 if I.max() < 65535 else 5125)}
        return cache[key]

    by_proto = defaultdict(list)
    for i, l in enumerate(lamps):
        by_proto[l["proto"]].append(i)
    for proto, idx in sorted(by_proto.items()):
        pr, idx = protos[proto], np.array(idx)
        parts = [("head", 1, pr["head"], 1.0, None, True)]
        if pr["pole"] is not None:
            parts.insert(0, ("pole", 0, pr["pole"], 0.0, None, True))
        P, N, I, fall = pr["pool"]
        parts.append(("pool", 2, (P, N, I), 0.0, fall, False))
        for part, mat, (P, N, I), head, pool, features in parts:
            a = prim((proto, part), P, N, I, head, pool)
            meshes.append({"name": f"{proto}_{part}", "primitives": [{"attributes": {k: v for k, v in a.items() if k != "indices"},
                                                                       "indices": a["indices"], "material": mat, "mode": 4}]})
            inst = {"TRANSLATION": g.accessor(trans[idx], "VEC3", target=None),
                    "ROTATION": g.accessor(rot[idx], "VEC4", target=None)}
            ext = {"EXT_mesh_gpu_instancing": {"attributes": inst}}
            if features:
                inst["_FEATURE_ID_0"] = g.accessor(idx.astype(float), "SCALAR", target=None)
                ext["EXT_instance_features"] = {"featureIds": [{"featureCount": n, "attribute": 0, "propertyTable": 0}]}
            nodes.append({"name": f"{proto}_{part}", "mesh": len(meshes) - 1, "extensions": ext})

    cls_props, tbl_props = {}, {}
    for name, typ, desc in PROPS:
        values = [l["props"].get(name) for l in lamps]
        if typ == "STRING":
            enc = [str(v if v is not None else "").encode("utf-8") for v in values]
            offs = np.cumsum([0] + [len(e) for e in enc]).astype("<u4")
            tbl_props[name] = {"values": g.view(b"".join(enc)), "stringOffsets": g.view(offs.tobytes())}
            cls_props[name] = {"type": "STRING"}
        else:
            tbl_props[name] = {"values": g.view(np.asarray([np.nan if v is None else float(v) for v in values], "<f8").tobytes())}
            cls_props[name] = {"type": "SCALAR", "componentType": "FLOAT64"}
        if desc:
            cls_props[name]["description"] = desc
    gltf = {
        "asset": {"version": "2.0", "generator": "lamps_to_3dtiles.py"},
        "extensionsUsed": ["EXT_mesh_gpu_instancing", "EXT_instance_features", "EXT_structural_metadata"],
        "extensionsRequired": ["EXT_mesh_gpu_instancing"],
        "extensions": {"EXT_structural_metadata": {
            "schema": {"id": "torino_street_lamps", "classes": {"lamp": {"name": "Street lamp", "properties": cls_props}}},
            "propertyTables": [{"name": "lamps", "class": "lamp", "count": n, "properties": tbl_props}]}},
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes, "meshes": meshes, "materials": materials,
    }
    return g.write(path, gltf)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    a = ap.parse_args()
    t0 = time.time()
    conn = psycopg2.connect(host=a.host, port=a.port, dbname="citydb", user="cim_wizard_user",
                            password=S.W.password(), application_name="lamps_to_3dtiles")
    with conn, conn.cursor() as cur:
        cur.execute(LAMP_SQL, (S.LINEAGE,))
        rows = cur.fetchall()
        cur.execute(PROTO_SQL)
        protos = build_protos(cur.fetchall())
        cur.execute("SELECT gmlid, x3d_diffuse_color FROM citydb.surface_data WHERE gmlid IN (%s, %s)", (S.MAT_POLE, S.MAT_HEAD))
        colours = {gid: tuple(float(x) for x in col.split()) for gid, col in cur.fetchall()}
    conn.close()
    print(f"{len(rows)} lamps, {len(protos)} prototypes  [{time.time() - t0:.1f} s]")

    xs = np.array([r[1] for r in rows]); ys = np.array([r[2] for r in rows]); zs = np.array([r[3] for r in rows])
    to_wgs = Transformer.from_crs(32632, 4326, always_xy=True)
    lon, lat = to_wgs.transform(xs, ys)
    E = T.ecef(lon, lat, zs)
    lamps = []
    for i, (gmlid, x, y, z, tm, proto, attrs) in enumerate(rows):
        m = np.array([float(v) for v in tm.split()]).reshape(4, 4)
        attrs = attrs or {}
        props = {k: attrs.get(k) for k, _, _ in PROPS}
        props["gmlid"], props["dynamizer"] = gmlid, "DYN_street_lamp_light"
        lamps.append({"ecef": E[i], "x": x, "y": y, "z": z, "lon": lon[i], "lat": lat[i], "proto": proto,
                      "theta": math.atan2(m[1, 0], m[0, 0]), "h": protos[proto]["height"], "props": props})

    cells = defaultdict(list)
    for l in lamps:
        cells[(int(l["x"] // CELL), int(l["y"] // CELL))].append(l)
    (a.out / "tiles").mkdir(parents=True, exist_ok=True)
    children, total = [], 0
    for k in sorted(cells):
        ls = cells[k]
        lon0, lat0 = to_wgs.transform((k[0] + 0.5) * CELL, (k[1] + 0.5) * CELL)
        z0 = float(np.median([l["z"] for l in ls]))
        origin = T.ecef(np.array(lon0), np.array(lat0), np.array(z0))
        R = T.enu_frame(lon0, lat0)
        uri = f"tiles/{k[0]}_{k[1]}.glb"
        total += write_tile(a.out / uri, ls, origin, R, protos, colours)
        transform = np.eye(4)
        transform[:3, :3] = R.T
        transform[:3, 3] = origin
        reg = T.region(np.array([l["lon"] for l in ls]), np.array([l["lat"] for l in ls]),
                       min(l["z"] for l in ls) - 1.0, max(l["z"] + l["h"] for l in ls) + 1.0, pad_deg=0.0002)
        children.append({"boundingVolume": {"region": reg}, "geometricError": GE_CELL, "refine": "ADD",
                         "children": [{"boundingVolume": {"region": reg}, "geometricError": 0.0,
                                       "transform": transform.T.reshape(-1).tolist(), "content": {"uri": uri}}]})
    regs = [c["boundingVolume"]["region"] for c in children]
    allreg = [min(r[0] for r in regs), min(r[1] for r in regs), max(r[2] for r in regs), max(r[3] for r in regs),
              min(r[4] for r in regs), max(r[5] for r in regs)]
    tileset = {"asset": {"version": "1.1", "generator": "lamps_to_3dtiles.py",
                         "tilesetVersion": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
               "geometricError": 2000.0,
               "root": {"boundingVolume": {"region": allreg}, "geometricError": 1000.0, "refine": "ADD", "children": children}}
    (a.out / "tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    print(f"{len(lamps)} lamps in {len(cells)} tiles of {CELL:.0f} m, {total / 1e6:.1f} MB of GLB  [{time.time() - t0:.1f} s]")


if __name__ == "__main__":
    main()
