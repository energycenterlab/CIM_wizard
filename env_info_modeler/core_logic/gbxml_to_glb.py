"""gbXML building model (e.g. from OpenStudio) -> placed GLB with one selectable
feature per thermal zone, for the 3DCityDB web map (Cesium 3D Tiles layer).

gbXML from OpenStudio/Revit is in a local frame (metres, z up) with no
georeference. This script:

1. reads every surface and opening and assigns it to the thermal zone(s) it
   bounds (gbXML AdjacentSpaceId -> Space -> Zone); a surface between two
   zones is written once for each, so every zone is a closed shell;
2. fits the model onto its footprint in the city database: rotation (and
   mirror if needed) + translation that maximise the overlap (IoU) between the
   model's roof outline and the union of the given building footprints;
3. writes a GLB (glTF y-up, x east, z south, origin at the footprint
   centroid, y = 0 at the model's z = 0) where each zone is one feature
   (EXT_mesh_features) with its properties in a property table
   (EXT_structural_metadata). The web client shows these properties when a
   zone is clicked, and can highlight or hide single zones. Each zone has its
   own pastel colour; windows are blue glass, 5 cm off their wall.

Zone properties come from the gbXML (area, volume, surfaces, windows) and,
if an EnergyPlus IDF is given, from it too (zone list, thermostat and setpoint
schedules, ideal loads HVAC, people / lighting / equipment densities).

Run (webgis env):
    python gbxml_to_glb.py model.xml out.glb --footprints b_42145 b_42410 [--idf model.idf]
It prints the lon/lat to pass to glb_to_tileset.py.
"""
from __future__ import annotations

import argparse
import colorsys
import json
import re
import struct
import xml.etree.ElementTree as ET
from collections import defaultdict

import mapbox_earcut as earcut
import numpy as np
import psycopg2
import shapely
from pyproj import Transformer
from shapely import affinity
from shapely import geometry as G

NS = {"g": "http://www.gbxml.org/schema"}
T = "{http://www.gbxml.org/schema}"
CITYDB_URL = "postgresql://cim_wizard_user:cim_wizard_password@130.192.238.11:65432/citydb"
EARTH_R = 6371010.0
GLASS = (0.30, 0.48, 0.66, 0.75)
WINDOW_OFFSET = 0.05
OUTSIDE = {"ExteriorWall", "Roof", "RaisedFloor", "ExposedFloor", "Shade"}


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------
def loop(el) -> np.ndarray:
    pl = el.find("g:PlanarGeometry/g:PolyLoop", NS)
    return np.array([[float(c.text) for c in cp.findall("g:Coordinate", NS)]
                     for cp in pl.findall("g:CartesianPoint", NS)])


def newell(P: np.ndarray) -> np.ndarray:
    n = np.zeros(3)
    for a, b in zip(P, np.roll(P, -1, axis=0)):
        n += [(a[1] - b[1]) * (a[2] + b[2]), (a[2] - b[2]) * (a[0] + b[0]), (a[0] - b[0]) * (a[1] + b[1])]
    ln = np.linalg.norm(n)
    return n / ln if ln > 0 else n


def area3d(P: np.ndarray) -> float:
    n = np.zeros(3)
    for a, b in zip(P, np.roll(P, -1, axis=0)):
        n += np.cross(a, b)
    return float(np.linalg.norm(n) / 2)


def triangulate(P: np.ndarray) -> np.ndarray:
    """Triangles (k, 3, 3) of a planar 3D polygon."""
    if len(P) > 3 and np.allclose(P[0], P[-1]):
        P = P[:-1]
    n = newell(P)
    u = np.cross(n, [0, 0, 1]) if abs(n[2]) < 0.9 else np.cross(n, [1, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    uv = np.column_stack([P @ u, P @ v])
    idx = earcut.triangulate_float64(uv, np.array([len(P)], dtype=np.uint32))
    return P[np.asarray(idx).reshape(-1, 3)]


# ---------------------------------------------------------------------------
# gbXML and IDF
# ---------------------------------------------------------------------------
def read_gbxml(path: str):
    """Zones with their surfaces, and the roof outline (for the fit)."""
    root = ET.parse(path).getroot()
    zone_names = {z.get("id"): (z.findtext("g:Name", "", NS) or z.get("id")) for z in root.iter(T + "Zone")}
    zones, space_zone = {}, {}
    for s in root.iter(T + "Space"):
        zid = s.get("zoneIdRef") or s.get("id")
        space_zone[s.get("id")] = zid

        def num(tag):
            e = s.find(f"g:{tag}", NS)
            return float(e.text) if e is not None and e.text else None
        zones[zid] = dict(id=zid, name=zone_names.get(zid, zid), space=s.findtext("g:Name", "", NS),
                          floor_area=num("Area"), volume=num("Volume"),
                          people_gb=num("PeopleNumber"), light_gb=num("LightPowerPerArea"),
                          equip_gb=num("EquipPowerPerArea"),
                          opaque=[], glass=[], windows=0, window_area=0.0,
                          ext_wall_area=0.0, roof_area=0.0, ground_area=0.0)
    roof2d = []
    for s in root.iter(T + "Surface"):
        t = s.get("surfaceType")
        P = loop(s)
        n = newell(P)  # gbXML loops are counter-clockwise seen from outside
        opens = [loop(o) for o in s.findall("g:Opening", NS)]
        if t == "Roof":
            g = G.Polygon(P[:, :2])
            if g.is_valid and g.area > 0.01:
                roof2d.append(g)
        for a in s.findall("g:AdjacentSpaceId", NS):
            z = zones[space_zone[a.get("spaceIdRef")]]
            z["opaque"].append(P)
            a3 = area3d(P)
            if t == "ExteriorWall":
                z["ext_wall_area"] += a3
            elif t == "Roof":
                z["roof_area"] += a3
            elif t in ("UndergroundWall", "UndergroundSlab", "SlabOnGrade"):
                z["ground_area"] += a3
            for O in opens:
                z["glass"].append(O + n * WINDOW_OFFSET)
                if t in OUTSIDE:
                    z["windows"] += 1
                    z["window_area"] += area3d(O)
    return list(zones.values()), shapely.union_all(roof2d)


def read_idf(path: str) -> dict[str, dict]:
    """Per zone name: zone list, thermostat, setpoints, ideal loads, internal loads."""
    txt = re.sub(r"!.*", "", open(path, encoding="latin-1").read())
    objs = [[f.strip() for f in o.split(",")] for o in txt.split(";") if o.strip()]
    by = defaultdict(list)
    for o in objs:
        by[o[0].lower()].append(o[1:])
    lists = {o[0]: [z for z in o[1:] if z] for o in by["zonelist"]}

    def members(target):
        return lists.get(target, [target])

    def schedule_range(name):
        for o in by["schedule:compact"]:
            if o[0] == name:
                vals = []
                for f in o[2:]:
                    try:
                        vals.append(float(f))
                    except ValueError:
                        pass
                if vals:
                    lo, hi = min(vals), max(vals)
                    return f"{name} ({lo:g} C)" if lo == hi else f"{name} ({lo:g} to {hi:g} C)"
        return name

    info = defaultdict(dict)
    for name, zs in lists.items():
        for z in zs:
            info[z].setdefault("zone_list", []).append(name)
    dual = {o[0]: (o[1], o[2]) for o in by["thermostatsetpoint:dualsetpoint"]}
    single_h = {o[0]: o[1] for o in by["thermostatsetpoint:singleheating"]}
    single_c = {o[0]: o[1] for o in by["thermostatsetpoint:singlecooling"]}
    for o in by["zonecontrol:thermostat"]:
        name, target, ctrl = o[0], o[1], o[4] if len(o) > 4 else ""
        h = c = ""
        if ctrl in dual:
            h, c = dual[ctrl]
        elif ctrl in single_h:
            h = single_h[ctrl]
        elif ctrl in single_c:
            c = single_c[ctrl]
        for z in members(target):
            info[z]["thermostat"] = name
            info[z]["heating_setpoint"] = schedule_range(h) if h else "none"
            info[z]["cooling_setpoint"] = schedule_range(c) if c else "none"
    eq_lists = {o[0]: o for o in by["zonehvac:equipmentlist"]}
    for o in by["zonehvac:equipmentconnections"]:
        eq = eq_lists.get(o[1])
        kinds = sorted({eq[i] for i in range(2, len(eq), 6) if eq[i]}) if eq else []
        info[o[0]]["hvac"] = ", ".join(k.replace("ZoneHVAC:", "") for k in kinds) or "connected"
    for cls, key, unit in (("people", "people", "people/m2"), ("lights", "lighting", "W/m2"),
                           ("electricequipment", "equipment", "W/m2")):
        for o in by[cls]:
            target, method = o[1], o[3]
            fields = {"people/area": 5, "watts/area": 5, "people": 4, "lightinglevel": 4, "equipmentlevel": 4}
            v = o[fields.get(method.lower(), 5)] if len(o) > 5 else ""
            txt_v = f"{v} {unit if '/area' in method.lower() else method}" if v else method
            for z in members(target):
                info[z][key] = txt_v
    return info


# ---------------------------------------------------------------------------
# placement
# ---------------------------------------------------------------------------
def target_footprint(gmlids: list[str]):
    with psycopg2.connect(CITYDB_URL) as conn, conn.cursor() as cur:
        cur.execute("""SELECT ST_AsText(ST_Force2D(ST_Union(sg.geometry))), MIN(ST_ZMin(sg.geometry))
            FROM citydb.cityobject co
            JOIN citydb.thematic_surface ts ON ts.building_id = co.id AND ts.objectclass_id = 35
            JOIN citydb.surface_geometry sg ON sg.root_id = ts.lod2_multi_surface_id AND sg.geometry IS NOT NULL
            WHERE co.gmlid = ANY(%s)""", (gmlids,))
        wkt, zmin = cur.fetchone()
    return shapely.from_wkt(wkt), float(zmin)


def fit(src, dst):
    """Rigid 2D fit (+ optional mirror) of src onto dst by IoU. Returns (iou, mirror, angle, dx, dy)."""
    def place(mirror, ang, dx, dy):
        g = affinity.scale(src, -1.0, 1.0, origin=(0, 0)) if mirror else src
        g = affinity.rotate(g, ang, origin=(0, 0))
        c = g.centroid
        return affinity.translate(g, dst.centroid.x - c.x + dx, dst.centroid.y - c.y + dy)

    def iou(g):
        return g.intersection(dst).area / g.union(dst).area

    best = (-1,)
    for mirror in (False, True):
        for ang in np.arange(0, 360, 1.0):
            s = iou(place(mirror, ang, 0, 0))
            if s > best[0]:
                best = (s, mirror, ang, 0.0, 0.0)
    for step_a, step_t, rad in ((0.25, 0.5, 2.0), (0.05, 0.1, 0.5)):
        _, m, a0, x0, y0 = best
        for ang in np.arange(a0 - 4 * step_a, a0 + 4 * step_a + 1e-9, step_a):
            for dx in np.arange(x0 - rad, x0 + rad + 1e-9, step_t):
                for dy in np.arange(y0 - rad, y0 + rad + 1e-9, step_t):
                    s = iou(place(m, ang, dx, dy))
                    if s > best[0]:
                        best = (s, m, ang, dx, dy)
    return best, place(*best[1:])


# ---------------------------------------------------------------------------
# GLB with EXT_mesh_features + EXT_structural_metadata
# ---------------------------------------------------------------------------
def zone_colour(i: int) -> tuple:
    h = (i * 0.618033988749895) % 1.0
    r, g, b = colorsys.hls_to_rgb(h, 0.72 if i % 2 else 0.64, 0.45)
    return (r, g, b)


def write_glb(path: str, prims: list[dict], props: dict[str, tuple[str, list]], nfeat: int):
    """prims: [{tris (k,3,3), fid (k,), colour (k,3) or None, material}], props: name -> (type, values)."""
    bin_ = bytearray()
    views, accessors = [], []

    def view(data: bytes, target=None, align=8):
        nonlocal bin_
        while len(bin_) % align:
            bin_ += b"\0"
        v = {"buffer": 0, "byteOffset": len(bin_), "byteLength": len(data)}
        if target:
            v["target"] = target
        bin_ += data
        views.append(v)
        return len(views) - 1

    def accessor(arr: np.ndarray, typ: str, minmax=False):
        a = {"bufferView": view(arr.astype("<f4").tobytes(), 34962, 4), "componentType": 5126,
             "count": int(arr.shape[0]), "type": typ}
        if minmax:
            a["min"] = arr.min(axis=0).tolist()
            a["max"] = arr.max(axis=0).tolist()
        accessors.append(a)
        return len(accessors) - 1

    materials = [
        {"name": "zone", "doubleSided": True,
         "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.0, "roughnessFactor": 0.9}},
        {"name": "glass", "doubleSided": True, "alphaMode": "BLEND",
         "pbrMetallicRoughness": {"baseColorFactor": list(GLASS), "metallicFactor": 0.0, "roughnessFactor": 0.3}},
    ]
    gl_prims = []
    for p in prims:
        tris = p["tris"]
        pos = tris.reshape(-1, 3)
        nrm = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        attrs = {"POSITION": accessor(pos, "VEC3", True), "NORMAL": accessor(np.repeat(nrm, 3, axis=0), "VEC3"),
                 "_FEATURE_ID_0": accessor(np.repeat(p["fid"].astype(float), 3)[:, None], "SCALAR")}
        if p["colour"] is not None:
            attrs["COLOR_0"] = accessor(np.repeat(p["colour"], 3, axis=0), "VEC3")
        gl_prims.append({"attributes": attrs, "material": p["material"], "mode": 4,
                         "extensions": {"EXT_mesh_features": {"featureIds": [
                             {"featureCount": nfeat, "attribute": 0, "propertyTable": 0}]}}})

    cls_props, tbl_props = {}, {}
    for name, (typ, values) in props.items():
        if typ == "STRING":
            enc = [str(v).encode("utf-8") for v in values]
            offs = np.cumsum([0] + [len(e) for e in enc]).astype("<u4")
            tbl_props[name] = {"values": view(b"".join(enc)), "stringOffsets": view(offs.tobytes())}
            cls_props[name] = {"type": "STRING"}
        else:
            tbl_props[name] = {"values": view(np.asarray(values, dtype="<f8").tobytes())}
            cls_props[name] = {"type": "SCALAR", "componentType": "FLOAT64"}
    gltf = {"asset": {"version": "2.0", "generator": "gbxml_to_glb.py"},
            "extensionsUsed": ["EXT_mesh_features", "EXT_structural_metadata"],
            "extensions": {"EXT_structural_metadata": {
                "schema": {"id": "thermal_zones", "classes": {"thermal_zone": {"name": "Thermal zone",
                                                                              "properties": cls_props}}},
                "propertyTables": [{"name": "thermal_zones", "class": "thermal_zone", "count": nfeat,
                                    "properties": tbl_props}]}},
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "energy_center"}],
            "meshes": [{"primitives": gl_prims}], "materials": materials,
            "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(bin_)}]}
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    bin_ += b"\0" * ((4 - len(bin_) % 4) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(bin_)))
        f.write(struct.pack("<I4s", len(js), b"JSON") + js)
        f.write(struct.pack("<I4s", len(bin_), b"BIN\0") + bytes(bin_))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("gbxml")
    ap.add_argument("out")
    ap.add_argument("--footprints", nargs="+", required=True, help="gml:ids of the buildings it stands on")
    ap.add_argument("--idf", help="EnergyPlus IDF of the same model, for HVAC and internal loads")
    a = ap.parse_args()

    zones, roof = read_gbxml(a.gbxml)
    idf = read_idf(a.idf) if a.idf else {}
    dst, ground_z = target_footprint(a.footprints)
    (iou, mirror, ang, dx, dy), placed = fit(roof, dst)
    g = affinity.scale(roof, -1.0, 1.0, origin=(0, 0)) if mirror else roof
    g = affinity.rotate(g, ang, origin=(0, 0))
    shift = (placed.centroid.x - g.centroid.x, placed.centroid.y - g.centroid.y)

    ax, ay = dst.centroid.x, dst.centroid.y
    to_ll = Transformer.from_crs(32632, 4326, always_xy=True)
    lon, lat = to_ll.transform(ax, ay)
    rad = np.radians(ang)

    def to_gltf(P):
        x = -P[:, 0] if mirror else P[:, 0]
        X = x * np.cos(rad) - P[:, 1] * np.sin(rad) + shift[0]
        Y = x * np.sin(rad) + P[:, 1] * np.cos(rad) + shift[1]
        vlon, vlat = to_ll.transform(X, Y)
        east = np.radians(vlon - lon) * EARTH_R * np.cos(np.radians(lat))
        north = np.radians(vlat - lat) * EARTH_R
        return np.column_stack([east, P[:, 2], -north])

    def build(polys):
        tris = [triangulate(P) for P in polys]
        tris = [t for t in tris if len(t)]
        if not tris:
            return np.zeros((0, 3, 3))
        t = np.concatenate(tris)
        t = to_gltf(t.reshape(-1, 3)).reshape(-1, 3, 3)
        return t[:, ::-1] if mirror else t

    op_t, op_f, op_c, gl_t, gl_f = [], [], [], [], []
    for i, z in enumerate(zones):
        t = build(z["opaque"])
        op_t.append(t); op_f.append(np.full(len(t), i)); op_c.append(np.tile(zone_colour(i), (len(t), 1)))
        t = build(z["glass"])
        gl_t.append(t); gl_f.append(np.full(len(t), i))
        allv = np.concatenate([P for P in z["opaque"]])
        z["z_min"], z["z_max"] = float(allv[:, 2].min()), float(allv[:, 2].max())
    prims = [dict(tris=np.concatenate(op_t), fid=np.concatenate(op_f), colour=np.concatenate(op_c), material=0),
             dict(tris=np.concatenate(gl_t), fid=np.concatenate(gl_f), colour=None, material=1)]

    def opt(v, fmt="{:g}"):
        return fmt.format(v) if v is not None else "-"

    def idfv(z, key):
        v = idf.get(z["name"], {}).get(key)
        return ", ".join(v) if isinstance(v, list) else (v if v else "-")

    props = {
        "gmlid": ("STRING", [z["id"] for z in zones]),
        "zone_name": ("STRING", [z["name"] for z in zones]),
        "space_name": ("STRING", [z["space"] for z in zones]),
        "floor_area_m2": ("FLOAT64", [round(z["floor_area"] or 0, 2) for z in zones]),
        "volume_m3": ("FLOAT64", [round(z["volume"] or 0, 2) for z in zones]),
        "z_bottom_m": ("FLOAT64", [round(z["z_min"], 2) for z in zones]),
        "z_top_m": ("FLOAT64", [round(z["z_max"], 2) for z in zones]),
        "exterior_wall_area_m2": ("FLOAT64", [round(z["ext_wall_area"], 1) for z in zones]),
        "roof_area_m2": ("FLOAT64", [round(z["roof_area"], 1) for z in zones]),
        "below_ground_area_m2": ("FLOAT64", [round(z["ground_area"], 1) for z in zones]),
        "exterior_windows": ("FLOAT64", [z["windows"] for z in zones]),
        "exterior_window_area_m2": ("FLOAT64", [round(z["window_area"], 1) for z in zones]),
        "touches_outside": ("STRING", ["yes" if z["ext_wall_area"] + z["roof_area"] > 0 else "no (interior zone)"
                                       for z in zones]),
        "gbxml_m2_per_person": ("STRING", [opt(z["people_gb"]) for z in zones]),
        "gbxml_lighting_W_m2": ("STRING", [opt(z["light_gb"]) for z in zones]),
        "gbxml_equipment_W_m2": ("STRING", [opt(z["equip_gb"]) for z in zones]),
    }
    if idf:
        for key in ("zone_list", "thermostat", "heating_setpoint", "cooling_setpoint", "hvac",
                    "people", "lighting", "equipment"):
            props[f"idf_{key}"] = ("STRING", [idfv(z, key) for z in zones])
    props["source"] = ("STRING", ["Energy_Center_model.xml (OpenStudio gbXML)" + (" + IDF" if idf else "")] * len(zones))
    write_glb(a.out, prims, props, len(zones))

    print(f"fit: IoU {iou:.3f}, mirror {mirror}, rotation {ang:.2f} deg; database ground z {ground_z:.2f} m")
    print(f"{len(zones)} zones ({sum(1 for z in zones if z['ext_wall_area'] + z['roof_area'] > 0)} touch the outside); "
          f"triangles opaque {len(prims[0]['tris'])}, glass {len(prims[1]['tris'])}; "
          f"IDF matched {sum(1 for z in zones if z['name'] in idf)} zones; written {a.out}")
    print(f"--lon {lon:.9f} --lat {lat:.9f} --height {ground_z:.2f} --heading 0 --anchor origin --base origin")


if __name__ == "__main__":
    main()
