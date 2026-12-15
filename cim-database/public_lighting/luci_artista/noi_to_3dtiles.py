"""Noi (Luci d'Artista, Via Garibaldi) from 3DCityDB -> 3D Tiles 1.1 layer for the 3DCityDB web client.

One GLB tile with the 15 arches of lineage luci_artista_noi:
  tube    the red tube of both figures: GPU instances (EXT_mesh_gpu_instancing) of the prototype proto_noi_arch,
          placed and turned as each arch's lod2 ImplicitGeometry; smooth normals; custom attribute _NOI_TUBE = 1
  frame   the steel frame of the prototype, instanced the same way
  glow    a flat ribbon along each outline, in the arch plane (not part of the CityGML; noi_geometry.glow_ribbon):
          _NOI_GLOW = 1 on the tube's centre line .. 0 at the ribbon's edges, fully transparent until a shader
          lights it (noi-lights.js, from the Dynamizer DYN_noi_light)
  cables  each arch's lod2Geometry (explicit, world coordinates), one mesh
Every vertex carries _NOI_TUBE (0/1) and _NOI_GLOW (-1 where it is not a glow), so one CustomShader can light the
tubes and the halo. Tube, frame and cables are features (EXT_instance_features / EXT_mesh_features) with an
EXT_structural_metadata row per arch, so a click shows the arch's attributes; the glow is not pickable.

The rotation of each instance is measured in the tile's east-north-up frame (it includes the UTM grid
convergence, about -0.9 degrees here), so the cables, which are in EPSG:32632, meet the instanced frame.

  python cim-database/public_lighting/luci_artista/noi_to_3dtiles.py <out_dir>
then publish <out_dir> as webmap-data/torino_noi_3dtiles (viewer/publish.sh <out_dir>).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import psycopg2
from pyproj import Transformer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "dynamizer/trees"))
import trees_to_3dtiles as T  # noqa: E402  (Glb, ecef, enu_frame, parse_polygon_wkb, smooth_mesh, to_gltf_axes, region)
import lamps_to_3dtiles as LT  # noqa: E402  (flat_mesh)
import load_noi as L  # noqa: E402
import noi_geometry as G  # noqa: E402

ARCH_SQL = """
SELECT c.gmlid, ST_X(f.lod2_implicit_ref_point), ST_Y(f.lod2_implicit_ref_point), ST_Z(f.lod2_implicit_ref_point),
       f.lod2_implicit_transformation, f.lod2_brep_id,
       (SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.intval::text, g.realval::text))
          FROM citydb.cityobject_genericattrib g WHERE g.cityobject_id = f.id) AS attrs
FROM citydb.city_furniture f
JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
ORDER BY c.gmlid
"""
PROTO_SQL = """
SELECT sd.gmlid, ST_AsBinary(s.implicit_geometry)
FROM citydb.implicit_geometry ig
JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.implicit_geometry IS NOT NULL
JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id
JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id
WHERE ig.gmlid = %s
ORDER BY s.id
"""
CABLE_SQL = "SELECT root_id, ST_AsBinary(geometry) FROM citydb.surface_geometry WHERE root_id = ANY(%s) AND geometry IS NOT NULL"
PROPS = [
    ("gmlid", "STRING", "gml:id in 3DCityDB (frn:CityFurniture)"),
    ("artwork", "STRING", ""),
    ("artist", "STRING", ""),
    ("artwork_year", "FLOAT64", "year the work was made"),
    ("event", "STRING", ""),
    ("installed_period", "STRING", ""),
    ("installation_schedule", "STRING", "Energy ADE schedule (SL_luci_artista): 1 = installed"),
    ("lighting_schedule", "STRING", "Energy ADE schedule (SL_luci_artista): 1 = lit"),
    ("light_source", "STRING", ""),
    ("figures", "STRING", ""),
    ("arch_index", "FLOAT64", "from Piazza Castello"),
    ("arch_count", "FLOAT64", ""),
    ("street", "STRING", ""),
    ("street_width_m", "FLOAT64", "facade to facade"),
    ("span_m", "FLOAT64", "toe to toe"),
    ("toe_height_m", "FLOAT64", "above the street"),
    ("head_height_m", "FLOAT64", "above the street"),
    ("tube_length_m", "FLOAT64", "both figures"),
    ("distance_from_piazza_castello_m", "FLOAT64", "along the street axis"),
    ("dynamizer", "STRING", "Dynamizers: light, and installed (tube, frame)"),
    ("estimated", "STRING", "values that are assumptions, not data"),
    ("source", "STRING", ""),
]
GE_TILE = 40.0   # loads within ~2 km at msse 16, as the lamps


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    a = ap.parse_args()
    t0 = time.time()
    conn = psycopg2.connect(host=a.host, port=a.port, dbname="citydb", user="cim_wizard_user", password=L.W.password(),
                            application_name="noi_to_3dtiles")
    with conn, conn.cursor() as cur:
        cur.execute(ARCH_SQL, (L.LINEAGE,))
        arches = cur.fetchall()
        cur.execute(PROTO_SQL, (L.PROTO,))
        proto = cur.fetchall()
        cur.execute(CABLE_SQL, ([r[5] for r in arches],))
        cables = cur.fetchall()
        cur.execute("SELECT gmlid, x3d_diffuse_color FROM citydb.surface_data WHERE gmlid IN (%s, %s)", (L.MAT_TUBE, L.MAT_FRAME))
        colours = {gid: tuple(float(x) for x in col.split()) for gid, col in cur.fetchall()}
    conn.close()
    if not arches:
        raise SystemExit(f"no arches of lineage {L.LINEAGE}: run load_noi.py --commit first")
    tube_polys = [T.parse_polygon_wkb(w) for m, w in proto if m == L.MAT_TUBE]
    frame_polys = [T.parse_polygon_wkb(w) for m, w in proto if m == L.MAT_FRAME]
    print(f"{len(arches)} arches, prototype {len(tube_polys)} tube + {len(frame_polys)} frame polygons, "
          f"{len(cables)} cable polygons  [{time.time() - t0:.1f} s]")

    to_wgs = Transformer.from_crs(32632, 4326, always_xy=True)
    xs = np.array([r[1] for r in arches]); ys = np.array([r[2] for r in arches]); zs = np.array([r[3] for r in arches])
    lon, lat = to_wgs.transform(xs, ys)
    lon0, lat0 = float(np.mean(lon)), float(np.mean(lat))
    origin = T.ecef(np.array(lon0), np.array(lat0), np.array(float(np.median(zs))))
    R = T.enu_frame(lon0, lat0)

    def local(x, y, z):
        lo, la = to_wgs.transform(np.asarray(x, float), np.asarray(y, float))
        return (T.ecef(lo, la, np.asarray(z, float)) - origin) @ R.T

    # instance placement: reference point, and the arch's +x direction measured in the tile's ENU frame
    pos = local(xs, ys, zs)
    theta = []
    for gmlid, x, y, z, tm, _, _ in arches:
        m = np.array([float(v) for v in tm.split()]).reshape(4, 4)
        tip = local([x + m[0, 0]], [y + m[1, 0]], [z])[0] - local([x], [y], [z])[0]
        theta.append(math.atan2(tip[1], tip[0]))
    theta = np.array(theta)
    root_index = {r[5]: i for i, r in enumerate(arches)}

    g = T.Glb()
    n = len(arches)
    lin = lambda c: [v ** 2.2 for v in c]
    materials = [
        {"name": L.MAT_TUBE, "pbrMetallicRoughness": {"baseColorFactor": [*lin(colours[L.MAT_TUBE]), 1.0],
                                                      "metallicFactor": 0.0, "roughnessFactor": 0.35}},
        {"name": L.MAT_FRAME, "pbrMetallicRoughness": {"baseColorFactor": [*lin(colours[L.MAT_FRAME]), 1.0],
                                                       "metallicFactor": 0.6, "roughnessFactor": 0.5}},
        {"name": "noi_glow", "alphaMode": "BLEND", "doubleSided": True,
         "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.1, 0.05, 0.0], "metallicFactor": 0.0, "roughnessFactor": 1.0}},
    ]

    def prim(P, N, I, tube: float, glow, mat: int, feature_ids=None) -> dict:
        cnt = len(P)
        attrs = {"POSITION": g.accessor(T.to_gltf_axes(P), "VEC3", minmax=True),
                 "NORMAL": g.accessor(T.to_gltf_axes(N), "VEC3"),
                 "_NOI_TUBE": g.accessor(np.full(cnt, tube), "SCALAR"),
                 "_NOI_GLOW": g.accessor(np.full(cnt, -1.0) if glow is None else glow, "SCALAR")}
        p = {"attributes": attrs, "material": mat, "mode": 4,
             "indices": g.accessor(I.reshape(-1), "SCALAR", target=34963, ctype=5123 if I.max() < 65535 else 5125)}
        if feature_ids is not None:
            attrs["_FEATURE_ID_0"] = g.accessor(feature_ids.astype(float), "SCALAR")
            p["extensions"] = {"EXT_mesh_features": {"featureIds": [{"featureCount": n, "attribute": 0, "propertyTable": 0}]}}
        return p

    meshes, nodes = [], []
    inst_t = T.to_gltf_axes(pos)
    inst_r = np.array([[0.0, math.sin(t / 2), 0.0, math.cos(t / 2)] for t in theta])
    idx = np.arange(n)

    def instanced(name, primitive, features: bool):
        meshes.append({"name": name, "primitives": [primitive]})
        inst = {"TRANSLATION": g.accessor(inst_t, "VEC3", target=None), "ROTATION": g.accessor(inst_r, "VEC4", target=None)}
        ext = {"EXT_mesh_gpu_instancing": {"attributes": inst}}
        if features:
            inst["_FEATURE_ID_0"] = g.accessor(idx.astype(float), "SCALAR", target=None)
            ext["EXT_instance_features"] = {"featureIds": [{"featureCount": n, "attribute": 0, "propertyTable": 0}]}
        nodes.append({"name": name, "mesh": len(meshes) - 1, "extensions": ext})

    P, N, I = T.smooth_mesh(tube_polys)
    instanced("noi_tube", prim(P, N, I, 1.0, None, 0), True)
    P, N, I = LT.flat_mesh(frame_polys)
    instanced("noi_frame", prim(P, N, I, 0.0, None, 1), True)
    parts = [G.glow_ribbon(-1), G.glow_ribbon(1)]
    P = np.vstack([p[0] for p in parts]); glow = np.concatenate([p[1] for p in parts])
    I = np.vstack([parts[0][2], parts[1][2] + len(parts[0][0])])
    instanced("noi_glow", prim(P, np.tile([0.0, 1.0, 0.0], (len(P), 1)), I, 0.0, glow, 2), False)

    cable_polys, cable_fid = [], []
    for root, w in cables:
        ring = T.parse_polygon_wkb(w)
        cable_polys.append(local(ring[:, 0], ring[:, 1], ring[:, 2]))
        cable_fid.append(np.full(len(ring), root_index[root]))
    P, N, I = LT.flat_mesh(cable_polys)
    meshes.append({"name": "noi_cables", "primitives": [prim(P, N, I, 0.0, None, 1, np.concatenate(cable_fid))]})
    nodes.append({"name": "noi_cables", "mesh": len(meshes) - 1})

    cls_props, tbl_props = {}, {}
    rows = []
    for gmlid, *_, attrs in arches:
        p = dict(attrs or {})
        p["gmlid"] = gmlid
        rows.append(p)
    for name, typ, desc in PROPS:
        values = [r.get(name) for r in rows]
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
        "asset": {"version": "2.0", "generator": "noi_to_3dtiles.py"},
        "extensionsUsed": ["EXT_mesh_gpu_instancing", "EXT_instance_features", "EXT_mesh_features", "EXT_structural_metadata"],
        "extensionsRequired": ["EXT_mesh_gpu_instancing"],
        "extensions": {"EXT_structural_metadata": {
            "schema": {"id": "luci_artista_noi", "classes": {"arch": {"name": "Noi arch (Luci d'Artista)", "properties": cls_props}}},
            "propertyTables": [{"name": "arches", "class": "arch", "count": n, "properties": tbl_props}]}},
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes, "meshes": meshes, "materials": materials,
    }
    (a.out / "tiles").mkdir(parents=True, exist_ok=True)
    size = g.write(a.out / "tiles/noi.glb", gltf)

    zmin, zmax = G.extent(float(max(r.get("street_width_m") or 12 for r in rows)))
    reg = T.region(lon, lat, float(zs.min()) + zmin - 1.0, float(zs.max()) + zmax + 1.0, pad_deg=0.0001)
    transform = np.eye(4)
    transform[:3, :3] = R.T
    transform[:3, 3] = origin
    tileset = {"asset": {"version": "1.1", "generator": "noi_to_3dtiles.py",
                         "tilesetVersion": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
               "geometricError": 2000.0,
               "root": {"boundingVolume": {"region": reg}, "geometricError": 1000.0, "refine": "ADD",
                        "children": [{"boundingVolume": {"region": reg}, "geometricError": GE_TILE, "refine": "ADD",
                                      "children": [{"boundingVolume": {"region": reg}, "geometricError": 0.0,
                                                    "transform": transform.T.reshape(-1).tolist(),
                                                    "content": {"uri": "tiles/noi.glb"}}]}]}}
    (a.out / "tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    print(f"{n} arches in 1 tile, {size / 1e3:.0f} kB of GLB; rotation vs grid azimuth: "
          f"{np.degrees(theta).round(2).tolist()[:3]}...  [{time.time() - t0:.1f} s]")


if __name__ == "__main__":
    main()
