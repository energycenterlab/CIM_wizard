"""GTT transit network from 3DCityDB (65432) -> web client layers.

1. <out>/stops_3dtiles/: instanced 3D Tiles 1.1 of every stop (proto_stop_pole / proto_stop_shelter) and metro
   entrance (proto_metro_entrance), placed and turned as their lod2 ImplicitGeometry in the database. One mesh per
   prototype and material (frame, glass, sign, metro sign); glass is translucent. Each instance is a feature with an
   EXT_structural_metadata row (gmlid, stop name, lines, modes, shelter, departures, ...), so a click shows the stop.
   500 m tiles in EPSG:32632, as the lamps and trees.
2. <out>/transit_network.json: what transit.js draws as lines, read from the CityGML objects:
     lines         one per line group (route_id, short and long name, mode, GTFS colour, agency, trips on a weekday)
     routes        route curves (gen:GenericCityObject lod1Geometry), each with its line(s)
     tram_tracks   tram Railway lod0Network centre lines;  metro_tracks: metro Railway lod0Network (rail level)
     stations      metro station halls (reference point at rail level, ground height, heading)
   Curves are simplified in 3D (Douglas-Peucker, 0.2 m), coordinates are [lon, lat, h] flattened, h = the z in the
   database (the convention of the other Torino 3D Tiles layers).

  python cim-database/transit/transit_to_3dtiles.py <out_dir>
then cim-database/transit/viewer/publish.sh <out_dir>.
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
import shapely
from pyproj import Transformer

import transit_common as C

sys.path.insert(0, str(C.REPO / "cim-database/dynamizer/trees"))
import trees_to_3dtiles as T  # noqa: E402  (Glb, ecef, enu_frame, parse_polygon_wkb, to_gltf_axes, region)
import load_transit_network as N  # noqa: E402

CELL, GE_CELL = 500.0, 60.0
TOL = 0.2

FURN_SQL = """
SELECT c.gmlid, c.lineage, f.function, ST_X(f.lod2_implicit_ref_point), ST_Y(f.lod2_implicit_ref_point),
       ST_Z(f.lod2_implicit_ref_point), f.lod2_implicit_transformation, ig.gmlid,
       (SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.intval::text, g.realval::text))
          FROM citydb.cityobject_genericattrib g WHERE g.cityobject_id = f.id) AS attrs
FROM citydb.city_furniture f
JOIN citydb.cityobject c ON c.id = f.id AND c.lineage IN (%s, %s)
JOIN citydb.implicit_geometry ig ON ig.id = f.lod2_implicit_rep_id
ORDER BY c.gmlid
"""
PROTO_SQL = """
SELECT ig.gmlid, sd.gmlid, ST_AsBinary(s.implicit_geometry)
FROM citydb.implicit_geometry ig
JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.implicit_geometry IS NOT NULL
JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id
JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id
WHERE ig.gmlid = ANY(%s)
ORDER BY ig.gmlid, s.id
"""
PROPS = [
    ("gmlid", "gml:id in 3DCityDB (frn:CityFurniture)"),
    ("function", "bus stop, tram stop, ..., metro entrance"),
    ("stop_name", ""), ("stop_code", "GTT stop number (palina)"), ("stop_id", "GTFS stop_id"),
    ("lines", "GTT lines serving the stop"), ("modes", ""), ("stop_desc", ""),
    ("departures_weekday", "departures on the reference Tuesday of the GTFS feed"),
    ("shelter", ""), ("shelter_source", "osm = OSM shelter tag; assumed = no tag, drawn as a pole"),
    ("bench", "from OSM"), ("wheelchair_boarding", "GTFS: 1 accessible, 2 not"),
    ("name", "metro entrance name (OSM)"), ("station_stop_id", "metro station the entrance leads to"),
    ("osm_node", ""), ("estimated", "attributes that are assumptions, not data"),
]


# ---------------------------------------------------------------------------- stops tiles
def build_protos(rows, colours, transp) -> dict[str, list]:
    polys = defaultdict(lambda: defaultdict(list))
    for proto, mat, wkb in rows:
        polys[proto][mat].append(T.parse_polygon_wkb(wkb))
    out = {}
    for proto, by_mat in polys.items():
        out[proto] = [(mat, flat_mesh(ps)) for mat, ps in sorted(by_mat.items())]
    return out


def flat_mesh(polys):
    P, Nn, I = [], [], []
    for p in polys:
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n = n / (np.linalg.norm(n) or 1.0)
        base = len(P)
        P.extend(p)
        Nn.extend([n] * len(p))
        I.extend((base, base + i, base + i + 1) for i in range(1, len(p) - 1))
    return np.array(P, float), np.array(Nn, float), np.array(I, np.int64)


def write_tile(path: Path, items: list[dict], origin, R, protos, colours, transp) -> int:
    g = T.Glb()
    n = len(items)
    local = (np.array([s["ecef"] for s in items]) - origin) @ R.T
    trans = T.to_gltf_axes(local)
    rot = np.array([[0.0, math.sin(s["theta"] / 2), 0.0, math.cos(s["theta"] / 2)] for s in items])
    mats = sorted(colours)
    materials = []
    for m in mats:
        a = 1.0 - transp.get(m, 0.0)
        mat = {"name": m, "pbrMetallicRoughness": {"baseColorFactor": [*[c ** 2.2 for c in colours[m]], a],
                                                     "metallicFactor": 0.2, "roughnessFactor": 0.6}}
        if a < 1.0:
            mat["alphaMode"], mat["doubleSided"] = "BLEND", True
        materials.append(mat)
    meshes, nodes, cache = [], [], {}
    by_proto = defaultdict(list)
    for i, s in enumerate(items):
        by_proto[s["proto"]].append(i)
    for proto, idx in sorted(by_proto.items()):
        idx = np.array(idx)
        for mat, (P, Nn, I) in protos[proto]:
            key = (proto, mat)
            if key not in cache:
                cache[key] = {"POSITION": g.accessor(T.to_gltf_axes(P), "VEC3", minmax=True),
                              "NORMAL": g.accessor(T.to_gltf_axes(Nn), "VEC3"),
                              "indices": g.accessor(I.reshape(-1), "SCALAR", target=34963, ctype=5123)}
            a = cache[key]
            meshes.append({"name": f"{proto}_{mat}", "primitives": [{"attributes": {k: v for k, v in a.items() if k != "indices"},
                                                                     "indices": a["indices"], "material": mats.index(mat), "mode": 4}]})
            inst = {"TRANSLATION": g.accessor(trans[idx], "VEC3", target=None),
                    "ROTATION": g.accessor(rot[idx], "VEC4", target=None),
                    "_FEATURE_ID_0": g.accessor(idx.astype(float), "SCALAR", target=None)}
            nodes.append({"name": f"{proto}_{mat}", "mesh": len(meshes) - 1, "extensions": {
                "EXT_mesh_gpu_instancing": {"attributes": inst},
                "EXT_instance_features": {"featureIds": [{"featureCount": n, "attribute": 0, "propertyTable": 0}]}}})
    cls_props, tbl_props = {}, {}
    for name, desc in PROPS:
        enc = [str(s["props"].get(name) or "").encode("utf-8") for s in items]
        offs = np.cumsum([0] + [len(e) for e in enc]).astype("<u4")
        tbl_props[name] = {"values": g.view(b"".join(enc)), "stringOffsets": g.view(offs.tobytes())}
        cls_props[name] = {"type": "STRING", **({"description": desc} if desc else {})}
    gltf = {
        "asset": {"version": "2.0", "generator": "transit_to_3dtiles.py"},
        "extensionsUsed": ["EXT_mesh_gpu_instancing", "EXT_instance_features", "EXT_structural_metadata"],
        "extensionsRequired": ["EXT_mesh_gpu_instancing"],
        "extensions": {"EXT_structural_metadata": {
            "schema": {"id": "torino_transit_stops", "classes": {"stop": {"name": "Public transport stop", "properties": cls_props}}},
            "propertyTables": [{"name": "stops", "class": "stop", "count": n, "properties": tbl_props}]}},
        "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes, "meshes": meshes, "materials": materials,
    }
    return g.write(path, gltf)


def stops_tiles(cur, out: Path, to_wgs) -> None:
    cur.execute(FURN_SQL, (N.LIN_STOPS, N.LIN_METRO))
    rows = cur.fetchall()
    cur.execute("SELECT gmlid, x3d_diffuse_color, x3d_transparency FROM citydb.surface_data WHERE gmlid = ANY(%s)", (list(N.MATERIALS),))
    colours, transp = {}, {}
    for gid, col, tr in cur.fetchall():
        colours[gid] = tuple(float(v) for v in col.split())
        transp[gid] = float(tr or 0.0)
    cur.execute(PROTO_SQL, (["proto_stop_pole", "proto_stop_shelter", "proto_metro_entrance"],))
    protos = build_protos(cur.fetchall(), colours, transp)
    used = sorted({m for p in protos.values() for m, _ in p})
    colours = {m: colours[m] for m in used}
    xs, ys, zs = (np.array([r[i] for r in rows]) for i in (3, 4, 5))
    lon, lat = to_wgs.transform(xs, ys)
    E = T.ecef(lon, lat, zs)
    items = []
    for i, (gmlid, lineage, func, x, y, z, tm, proto, attrs) in enumerate(rows):
        m = np.array([float(v) for v in tm.split()]).reshape(4, 4)
        props = {k: (attrs or {}).get(k) for k, _ in PROPS}
        props.update(gmlid=gmlid, function=func)
        items.append({"ecef": E[i], "x": x, "y": y, "z": z, "lon": lon[i], "lat": lat[i], "proto": proto,
                      "theta": math.atan2(m[1, 0], m[0, 0]), "props": props})
    cells = defaultdict(list)
    for s in items:
        cells[(int(s["x"] // CELL), int(s["y"] // CELL))].append(s)
    (out / "tiles").mkdir(parents=True, exist_ok=True)
    children, total = [], 0
    for k in sorted(cells):
        ss = cells[k]
        lon0, lat0 = to_wgs.transform((k[0] + 0.5) * CELL, (k[1] + 0.5) * CELL)
        z0 = float(np.median([s["z"] for s in ss]))
        origin = T.ecef(np.array(lon0), np.array(lat0), np.array(z0))
        R = T.enu_frame(lon0, lat0)
        uri = f"tiles/{k[0]}_{k[1]}.glb"
        total += write_tile(out / uri, ss, origin, R, protos, colours, transp)
        transform = np.eye(4)
        transform[:3, :3] = R.T
        transform[:3, 3] = origin
        reg = T.region(np.array([s["lon"] for s in ss]), np.array([s["lat"] for s in ss]),
                       min(s["z"] for s in ss) - 1.0, max(s["z"] for s in ss) + 4.0, pad_deg=0.0001)
        children.append({"boundingVolume": {"region": reg}, "geometricError": GE_CELL, "refine": "ADD",
                         "children": [{"boundingVolume": {"region": reg}, "geometricError": 0.0,
                                       "transform": transform.T.reshape(-1).tolist(), "content": {"uri": uri}}]})
    regs = [c["boundingVolume"]["region"] for c in children]
    allreg = [min(r[0] for r in regs), min(r[1] for r in regs), max(r[2] for r in regs), max(r[3] for r in regs),
              min(r[4] for r in regs), max(r[5] for r in regs)]
    tileset = {"asset": {"version": "1.1", "generator": "transit_to_3dtiles.py",
                         "tilesetVersion": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
               "geometricError": 2000.0,
               "root": {"boundingVolume": {"region": allreg}, "geometricError": 1000.0, "refine": "ADD", "children": children}}
    (out / "tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    print(f"stops tiles: {len(items):,} stops and entrances in {len(cells)} tiles, {total / 1e6:.1f} MB")


# ---------------------------------------------------------------------------- network JSON
def dp3(P: np.ndarray, tol: float) -> np.ndarray:
    """Douglas-Peucker in 3D: keep the vertices of P (n, 3) needed to stay within tol of it."""
    keep = np.zeros(len(P), bool)
    keep[[0, -1]] = True
    stack = [(0, len(P) - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        seg = P[b] - P[a]
        L2 = float(seg @ seg)
        Q = P[a + 1:b] - P[a]
        t = np.clip(Q @ seg / L2, 0, 1) if L2 > 0 else np.zeros(len(Q))
        d = np.linalg.norm(Q - t[:, None] * seg, axis=1)
        k = int(d.argmax())
        if d[k] > tol:
            m = a + 1 + k
            keep[m] = True
            stack += [(a, m), (m, b)]
    return P[keep]


def flat(P: np.ndarray, to_wgs) -> list:
    lon, lat = to_wgs.transform(P[:, 0], P[:, 1])
    return [v for x, y, z in zip(lon, lat, P[:, 2]) for v in (round(float(x), 6), round(float(y), 6), round(float(z), 2))]


def curves(wkb) -> list[np.ndarray]:
    g = shapely.from_wkb(bytes(wkb))
    return [np.asarray(p.coords) for p in getattr(g, "geoms", [g])]


def network_json(cur, path: Path, to_wgs) -> None:
    cur.execute("SELECT feed_version FROM cim_transit.gtfs_feed")
    ver = cur.fetchone()[0]
    attr = """(SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.intval::text, g.realval::text))
                 FROM citydb.cityobject_genericattrib g WHERE g.cityobject_id = c.id)"""
    cur.execute(f"""SELECT c.gmlid, {attr} FROM citydb.cityobject c WHERE c.lineage = %s AND c.objectclass_id = %s
                    ORDER BY c.gmlid""", (N.LIN_LINES, N.OC_GROUP))
    lines = []
    for gmlid, a in cur.fetchall():
        if not gmlid.startswith("line_"):
            continue
        lines.append({"id": a["route_id"], "gmlid": gmlid, "short": a["short_name"], "long": a.get("long_name", ""),
                      "mode": a["mode"], "colour": a.get("colour", "#888888"), "agency": a.get("agency", ""),
                      "trips_weekday": int(a.get("trips_weekday") or 0)})
    cur.execute(f"""SELECT c.gmlid, c.name, ST_AsBinary(g.lod1_other_geom), {attr},
                           (SELECT array_agg(substr(lc.gmlid, 6)) FROM citydb.group_to_cityobject m
                              JOIN citydb.cityobject lc ON lc.id = m.cityobjectgroup_id
                             WHERE m.cityobject_id = c.id AND m.role = 'route')
                    FROM citydb.generic_cityobject g JOIN citydb.cityobject c ON c.id = g.id AND c.lineage = %s
                    ORDER BY c.gmlid""", (N.LIN_ROUTES,))
    routes, nv0, nv1 = [], 0, 0
    for gmlid, name, wkb, a, line_ids in cur.fetchall():
        for P in curves(wkb):
            S = dp3(P, TOL)
            nv0, nv1 = nv0 + len(P), nv1 + len(S)
            routes.append({"gmlid": gmlid, "lines": line_ids or [], "mode": a.get("mode"), "headsign": a.get("headsign", ""),
                           "trips_weekday": int(a.get("trips_weekday") or 0), "coords": flat(S, to_wgs)})

    def tracks(lineage, cls):
        cur.execute("""SELECT c.gmlid, ST_AsBinary(t.lod0_network), t.usage FROM citydb.transportation_complex t
                       JOIN citydb.cityobject c ON c.id = t.id AND c.lineage = %s WHERE t.class = %s ORDER BY c.gmlid""",
                    (lineage, cls))
        return [{"gmlid": gid, "usage": usage, "coords": flat(dp3(P, TOL), to_wgs)}
                for gid, wkb, usage in cur.fetchall() for P in curves(wkb)]

    cur.execute(f"""SELECT c.gmlid, c.name, ST_X(g.lod2_implicit_ref_point), ST_Y(g.lod2_implicit_ref_point),
                           ST_Z(g.lod2_implicit_ref_point), g.lod2_implicit_transformation, {attr}
                    FROM citydb.generic_cityobject g JOIN citydb.cityobject c ON c.id = g.id AND c.lineage = %s
                    ORDER BY c.gmlid""", (N.LIN_METRO,))
    stations = []
    for gmlid, name, x, y, z, tm, a in cur.fetchall():
        m = [float(v) for v in tm.split()]
        lon, lat = to_wgs.transform(x, y)
        stations.append({"gmlid": gmlid, "name": name.replace("METRO ", "").title(), "lon": round(lon, 6),
                         "lat": round(lat, 6), "h_rail": round(z, 2), "h_ground": round(float(a.get("ground_z", z)), 2),
                         "axis_deg": round(math.degrees(math.atan2(m[4], m[0])), 1),
                         "departures_weekday": int(a.get("departures_weekday") or 0), "depth_m": float(a.get("depth_m", 0))})
    cur.execute("""SELECT count(*) FILTER (WHERE c.lineage = %s), count(*) FILTER (WHERE c.lineage = %s)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id""", (N.LIN_STOPS, N.LIN_METRO))
    n_stops, n_entrances = cur.fetchone()
    data = {"meta": {"gtfs_feed_version": ver, "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "stops": n_stops, "metro_entrances": n_entrances,
                     "attribution": "Data source: GTT S.p.A. – Gruppo Torinese Trasporti (www.gtt.to.it), non-commercial use; "
                                    "tracks and entrances © OpenStreetMap contributors (ODbL)",
                     "coords": "[lon, lat, h] flattened; h = z in 3DCityDB (m); station axis_deg: track direction, degrees counter-clockwise from east", "simplified_m": TOL,
                     "metro_depth_m": N.METRO_DEPTH},
            "lines": lines, "routes": routes,
            "tram_tracks": tracks(N.LIN_TRAM, "tram track"), "metro_tracks": tracks(N.LIN_METRO, "metro track"),
            "stations": stations}
    path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"network: {len(lines)} lines, {len(routes)} route parts ({nv0:,} -> {nv1:,} vertices), "
          f"{len(data['tram_tracks'])} tram and {len(data['metro_tracks'])} metro tracks, {len(stations)} stations; "
          f"{path.stat().st_size / 1e6:.1f} MB")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    t0 = time.time()
    to_wgs = Transformer.from_crs(32632, 4326, always_xy=True)
    conn = C.connect(app="transit_to_3dtiles")
    with conn, conn.cursor() as cur:
        (a.out / "stops_3dtiles").mkdir(parents=True, exist_ok=True)
        stops_tiles(cur, a.out / "stops_3dtiles", to_wgs)
        network_json(cur, a.out / "transit_network.json", to_wgs)
    conn.close()
    print(f"done in {time.time() - t0:.0f} s -> {a.out}")


if __name__ == "__main__":
    main()
