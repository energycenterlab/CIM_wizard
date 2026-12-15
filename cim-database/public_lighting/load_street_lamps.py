"""Load Torino's street lamps (data/torino_lamps_estimated.geojson: 833 mapped in OSM + ~50k placed along lit
roads by place_lamps_on_lit_roads.py) into the live 3DCityDB as CityGML 2.0 city furniture, with a Dynamizer
that switches their light on from dusk to dawn, driven by the Torino weather file already in the database.

Model in the live 3DCityDB 4.4.0 (65432):

  frn:CityFurniture lamp_<id>                                              (lineage torino_street_lamps)
    class "street lighting", function "street lamp"
    lod2ImplicitRepresentation -> proto_lamp_<mount>_<height>   (pole + arm polygons -> mat_lamp_pole,
                                                                 head polygons -> mat_lamp_head)
      referencePoint = ground straight below the lamp: the torino_v2_relief TIN, + 0.30 m on a road
                       (torino_v2_roads is the relief lifted by 0.30 m)
      transformationMatrix = rotation about z, so the arm points to the road
    gen attributes: lamp_source (osm | estimated), osm_ref, road_class, road_name, mount, height_m,
                    power_W, luminous_flux_lm, estimated (which of these are assumptions)

  dym:Dynamizer DYN_street_lamp_light                                  (lineage dyn_street_lamps_torino)
    attributeRef  //app:X3DMaterial[@gml:id='mat_lamp_head']/app:emissiveColor
    dynamicData -> AtomicTimeseries: TimeseriesML TVP, a point where the light turns on or off,
                   ConstSucc, one year (cycle P1Y); "on" while the EPW daylight illuminance of the
                   WeatherStation (WD_WS_Torino_Caselle_160590_daylightIlluminance) is below 1,000 lx,
                   the same rule that turns the windows from daylight to night.

Prototypes: bent mast (7-12 m, 1.8 m arm, head at its end), straight mast (2-5 m, lantern on top), bollard
(1 m) and suspended (a head at 7 m; the wire is not modelled), in metres, z up, the arm along +x.

Run from the repo root in the webgis env (password: PGPASSWORD or citydb_gateway/.env):
  python cim-database/public_lighting/load_street_lamps.py                      # dry run (rolls back)
  python cim-database/public_lighting/load_street_lamps.py --commit
  python cim-database/public_lighting/load_street_lamps.py --replace --commit   # after re-placing lamps
  python cim-database/public_lighting/load_street_lamps.py --revert [--commit]
  python cim-database/public_lighting/load_street_lamps.py --update-heights [--commit]   # re-set ground z only
  --test-remove (dry run only): load, check, remove again and compare row counts.
"""
from __future__ import annotations

import argparse
import collections
import io
import json
import math
import re
import sys
import time
from datetime import timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import psycopg2

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "cim-database/dynamizer/windows"))
sys.path.insert(0, str(REPO / "cim-database/transit"))
import lights  # noqa: E402  (EPW day/night threshold)
import load_window_lights as W  # noqa: E402  (password, helpers, weather station names)
import transit_common as TC  # noqa: E402  (Relief: exact heights of the torino_v2_relief TIN; ROAD_LIFT)

LAMPS_FILE = HERE / "data/torino_lamps_estimated.geojson"
ROADS_FILE = HERE / "data/overpass_lit_roads_geom.json"
OC_FURNITURE, OC_DYNAMIZER, OC_ATOMIC_TS, OC_X3DMATERIAL = 21, 12000, 12003, 53
LINEAGE = "torino_street_lamps"
LINEAGE_DYN = "dyn_street_lamps_torino"
APPEARANCE = "street_lamp_materials"
MAT_POLE, MAT_HEAD = "mat_lamp_pole", "mat_lamp_head"
RUN = "street_lamps_torino_v1"
REASON = f"street lamps from OSM + lit roads, dusk-to-dawn Dynamizer ({RUN})"
REASON_HEIGHTS = f"street lamp ground z: vertical on the relief, + {TC.ROAD_LIFT:g} m on roads ({RUN})"
ROADS_LINEAGE = "torino_v2_roads"
STATION = "WS_Torino_Caselle_160590"
LIGHT_ON = (1.0, 0.86, 0.6)      # warm white emissive colour while lit
LIGHT_OFF = (0.0, 0.0, 0.0)
POLE_RGB = (0.22, 0.24, 0.26)
HEAD_RGB = (0.85, 0.85, 0.82)

# mount -> heights a prototype exists for; default height when OSM gives none; estimated power / flux
MOUNTS = {
    "bent_mast": ((7, 8, 9, 10, 12), 8, 55, 6500),
    "straight_mast": ((2, 4, 4.5, 5), 5, 30, 3500),
    "bollard": ((1,), 1, 15, 1200),
    "suspended": ((7,), 7, 60, 7000),
}
OSM_MOUNT = {"bent_mast": "bent_mast", "straight_mast": "straight_mast", "pole": "straight_mast",
             "mast": "straight_mast", "bollard": "bollard", "suspended": "suspended", "wall": "straight_mast"}


# ---------------------------------------------------------------------------- prototypes
def box(x0, x1, y0, y1, z0, z1) -> list[list[tuple]]:
    """Six quads, counter-clockwise seen from outside (outward normals)."""
    v = lambda x, y, z: (round(x, 4), round(y, 4), round(z, 4))
    return [
        [v(x0, y0, z0), v(x0, y1, z0), v(x1, y1, z0), v(x1, y0, z0)],   # bottom
        [v(x0, y0, z1), v(x1, y0, z1), v(x1, y1, z1), v(x0, y1, z1)],   # top
        [v(x0, y0, z0), v(x1, y0, z0), v(x1, y0, z1), v(x0, y0, z1)],   # -y
        [v(x1, y1, z0), v(x0, y1, z0), v(x0, y1, z1), v(x1, y1, z1)],   # +y
        [v(x0, y1, z0), v(x0, y0, z0), v(x0, y0, z1), v(x0, y1, z1)],   # -x
        [v(x1, y0, z0), v(x1, y1, z0), v(x1, y1, z1), v(x1, y0, z1)],   # +x
    ]


def prototype(mount: str, h: float) -> dict[str, list]:
    """{'pole': polygons, 'head': polygons} in metres, z up, origin at the foot of the pole."""
    if mount == "bent_mast":
        return {"pole": box(-0.09, 0.09, -0.09, 0.09, 0, h) + box(0, 1.8, -0.05, 0.05, h - 0.12, h),
                "head": box(1.25, 2.05, -0.2, 0.2, h - 0.3, h - 0.1)}
    if mount == "straight_mast":
        return {"pole": box(-0.07, 0.07, -0.07, 0.07, 0, h - 0.5), "head": box(-0.22, 0.22, -0.22, 0.22, h - 0.5, h)}
    if mount == "bollard":
        return {"pole": box(-0.1, 0.1, -0.1, 0.1, 0, 0.8), "head": box(-0.12, 0.12, -0.12, 0.12, 0.8, 1.05)}
    if mount == "suspended":
        return {"pole": [], "head": box(-0.3, 0.3, -0.3, 0.3, h - 0.3, h)}
    raise ValueError(mount)


def proto_gmlid(mount: str, h: float) -> str:
    return f"proto_lamp_{mount}_{f'{h:g}'.replace('.', '_')}"


def snap_height(mount: str, h: float | None) -> float:
    heights, default, _, _ = MOUNTS[mount]
    return default if h is None else min(heights, key=lambda x: abs(x - h))


def polygon_wkt(ring) -> str:
    pts = list(ring) + [ring[0]]
    return "POLYGON Z((" + ",".join(f"{x} {y} {z}" for x, y, z in pts) + "))"


# ---------------------------------------------------------------------------- lamps
def number(v) -> float | None:
    m = re.match(r"^\s*([0-9]+(?:[.,][0-9]+)?)", str(v or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def osm_azimuths(lamps: list[dict]) -> None:
    """OSM lamps have no arm direction: point it to the nearest lit road centre line (within 30 m)."""
    if not ROADS_FILE.exists():
        return
    from pyproj import Transformer
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree
    tr = Transformer.from_crs(4326, 32632, always_xy=True)
    lines = []
    for e in json.loads(ROADS_FILE.read_text())["elements"]:
        if e["type"] == "way" and len(e.get("geometry", [])) >= 2:
            xs, ys = tr.transform([p["lon"] for p in e["geometry"]], [p["lat"] for p in e["geometry"]])
            lines.append(LineString(zip(xs, ys)))
    tree = STRtree(lines)
    for l in lamps:
        if l["source"] != "osm":
            continue
        p = Point(l["x"], l["y"])
        line = lines[tree.nearest(p)]
        if line.distance(p) > 30:
            continue
        q = line.interpolate(line.project(p))
        if q.distance(p) > 0.3:
            l["azimuth"] = (math.degrees(math.atan2(q.x - p.x, q.y - p.y)) + 360) % 360


def read_lamps() -> list[dict]:
    fc = json.loads(LAMPS_FILE.read_text())
    out = []
    for f in fc["features"]:
        p = f["properties"]
        est = p["source"] == "estimated"
        if est:
            mount, h = p["est_mount"], float(p["est_height_m"])
            power, flux = p["est_power_W"], p["est_flux_lm"]
            estimated = "position,mount,height_m,power_W,luminous_flux_lm"
            ref = f"way/{p['osm_way_id']}"
        else:
            mount = OSM_MOUNT.get(p.get("osm_lamp_mount") or "", "suspended" if p.get("osm_support") == "wire" else "straight_mast")
            h = number(p.get("osm_height"))
            est_fields = ["power_W", "luminous_flux_lm"] + ([] if h else ["height_m"]) + ([] if p.get("osm_lamp_mount") else ["mount"])
            _, _, power, flux = MOUNTS[mount]
            estimated = ",".join(est_fields)
            ref = f"node/{p['osm_node_id']}"
        h = snap_height(mount, h)
        out.append({"gmlid": f"lamp_{p['lamp_id']}", "source": p["source"], "x": p["x_32632"], "y": p["y_32632"],
                    "mount": mount, "height": h, "proto": proto_gmlid(mount, h), "power": float(power),
                    "flux": float(flux), "road_class": p.get("highway") or "", "road_name": p.get("road_name") or "",
                    "osm_ref": ref, "estimated": estimated, "azimuth": p.get("arm_azimuth_deg"),
                    "lamp_type": p.get("osm_lamp_type") or ""})
    osm_azimuths(out)
    return out


def rotation(azimuth: float | None) -> str:
    """4x4 row-major matrix: rotate the prototype's +x (the arm) to the azimuth (degrees from north)."""
    t = math.radians(90.0 - (90.0 if azimuth is None else azimuth))
    c, s = math.cos(t), math.sin(t)
    m = [c, -s, 0, 0, s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    return " ".join(f"{round(v, 6) + 0.0:.6g}" for v in m)


# ---------------------------------------------------------------------------- load
def new_cityobject(cur, oc: int, gmlid: str, name: str, lineage: str, description: str | None = None) -> int:
    return W.one(cur, """INSERT INTO citydb.cityobject (objectclass_id, gmlid, name, description, creation_date,
                           last_modification_date, updating_person, reason_for_update, lineage)
                         VALUES (%s, %s, %s, %s, now(), now(), current_user, %s, %s) RETURNING id""",
                 (oc, gmlid, name, description, REASON, lineage))


def upsert_material(cur, app: int, gmlid: str, name: str, diffuse, emissive=(0.0, 0.0, 0.0)) -> int:
    rgb = lambda c: " ".join(f"{v:.4f}" for v in c)
    sid = W.one(cur, """INSERT INTO citydb.surface_data (gmlid, name, is_front, objectclass_id, x3d_ambient_intensity,
                          x3d_specular_color, x3d_diffuse_color, x3d_emissive_color, x3d_is_smooth)
                        VALUES (%s, %s, 1, %s, 0.4, '0.0 0.0 0.0', %s, %s, 0) RETURNING id""",
                (gmlid, name, OC_X3DMATERIAL, rgb(diffuse), rgb(emissive)))
    cur.execute("INSERT INTO citydb.appear_to_surface_data (surface_data_id, appearance_id) VALUES (%s, %s)", (sid, app))
    return sid


def make_prototypes(cur, used: set[tuple[str, float]], mat_pole: int, mat_head: int) -> dict[str, int]:
    out = {}
    for mount, h in sorted(used):
        gid = proto_gmlid(mount, h)
        parts = prototype(mount, h)
        root = W.one(cur, "SELECT nextval('citydb.surface_geometry_seq')")
        cur.execute("""INSERT INTO citydb.surface_geometry (id, gmlid, parent_id, root_id, is_solid, is_composite,
                         is_triangulated, is_xlink, is_reverse) VALUES (%s, %s, NULL, %s, 0, 0, 0, 0, 0)""", (root, gid, root))
        for part, mat, tag in (("pole", mat_pole, "p"), ("head", mat_head, "h")):
            for k, ring in enumerate(parts[part]):
                sid = W.one(cur, """INSERT INTO citydb.surface_geometry (gmlid, parent_id, root_id, is_solid, is_composite,
                                      is_triangulated, is_xlink, is_reverse, implicit_geometry)
                                    VALUES (%s, %s, %s, 0, 0, 0, 0, 0, ST_GeomFromText(%s)) RETURNING id""",
                            (f"{gid}_{tag}{k}", root, root, polygon_wkt(ring)))
                cur.execute("""INSERT INTO citydb.textureparam (surface_geometry_id, is_texture_parametrization, surface_data_id)
                               VALUES (%s, 0, %s)""", (sid, mat))
        out[gid] = W.one(cur, "INSERT INTO citydb.implicit_geometry (gmlid, relative_brep_id) VALUES (%s, %s) RETURNING id",
                         (gid, root))
    return out


def ground_heights(cur, lamps: list[dict]) -> dict[int, float]:
    """Ground z straight below each lamp (index -> z).

    The relief is interpolated exactly on the 20 m torino_v2_relief triangles (transit_common.Relief). A lamp that
    stands on a torino_v2_roads surface gets ROAD_LIFT (0.30 m) on top, because the roads are the relief lifted by
    that much. Off the relief (34 lamps at the city edge), the nearest relief node within 60 m; none -> no entry.
    (Until 2026-12-01 this took ST_3DClosestPoint on whichever relief or road surface came first: not vertical,
    up to 1.7 m off on steep triangles, and 0.30 m under the road for most lamps on a road.)
    """
    cur.execute("CREATE TEMP TABLE tmp_lamp_xy (i int PRIMARY KEY, g geometry(Point, 32632)) ON COMMIT DROP")
    cur.copy_expert("COPY tmp_lamp_xy FROM STDIN",
                    io.StringIO("".join(f"{i}\tSRID=32632;POINT({l['x']} {l['y']})\n" for i, l in enumerate(lamps))))
    cur.execute("CREATE INDEX ON tmp_lamp_xy USING gist (g)")
    cur.execute("ANALYZE tmp_lamp_xy")
    cur.execute("CREATE TEMP TABLE tmp_road_ids ON COMMIT DROP AS SELECT id FROM citydb.cityobject WHERE lineage = %s",
                (ROADS_LINEAGE,))
    cur.execute("ALTER TABLE tmp_road_ids ADD PRIMARY KEY (id)")
    cur.execute("""SELECT l.i FROM tmp_lamp_xy l
                   WHERE EXISTS (SELECT 1 FROM citydb.surface_geometry s
                                 WHERE s.geometry && l.g AND ST_Intersects(s.geometry, l.g)
                                   AND s.cityobject_id IN (SELECT id FROM tmp_road_ids))""")
    on_road = np.zeros(len(lamps), bool)
    on_road[[r[0] for r in cur.fetchall()]] = True
    x = np.array([l["x"] for l in lamps], float)
    y = np.array([l["y"] for l in lamps], float)
    relief = TC.Relief(cur)
    off = np.isnan(relief.z(x, y))
    z = relief.z_filled(x, y) + np.where(on_road, TC.ROAD_LIFT, 0.0)
    print(f"ground: {on_road.sum()} lamps on a road (relief + {TC.ROAD_LIFT:g} m), {len(lamps) - on_road.sum()} on the "
          f"relief; {off.sum()} off the relief grid take the nearest node, {np.isnan(z).sum()} none within 60 m")
    return {i: round(float(v), 3) for i, v in enumerate(z) if not np.isnan(v)}


def update_heights(cur) -> None:
    """Re-set the reference-point z of the loaded lamps to ground_heights() and move their envelopes with it."""
    cur.execute("""SELECT f.id, ST_X(f.lod2_implicit_ref_point), ST_Y(f.lod2_implicit_ref_point),
                          ST_Z(f.lod2_implicit_ref_point)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
                   ORDER BY f.id""", (LINEAGE,))
    rows = cur.fetchall()
    if not rows:
        raise SystemExit(f"no lamps of lineage {LINEAGE}: load them first (without --update-heights)")
    z = ground_heights(cur, [{"x": r[1], "y": r[2]} for r in rows])
    new = [(r[0], z[i], z[i] - r[3]) for i, r in enumerate(rows) if i in z and abs(z[i] - r[3]) >= 0.0005]
    dz = np.array([d for _, _, d in new])
    a = np.abs(dz) if len(dz) else np.zeros(1)
    print(f"heights: {len(rows)} lamps, {len(rows) - len(z)} without ground (kept), {len(new)} change; |dz| median "
          f"{np.median(a):.3f} m, p95 {np.percentile(a, 95):.3f} m, max {a.max():.3f} m; "
          f"raised {(dz > 0).sum()}, lowered {(dz < 0).sum()}; |dz| > 0.1 m: {(a > 0.1).sum()}, > 0.5 m: {(a > 0.5).sum()}")
    if not new:
        return
    cur.execute("CREATE TEMP TABLE tmp_lamp_z (id bigint PRIMARY KEY, z float8, dz float8) ON COMMIT DROP")
    cur.copy_expert("COPY tmp_lamp_z FROM STDIN", io.StringIO("".join(f"{i}\t{zz!r}\t{d!r}\n" for i, zz, d in new)))
    cur.execute("""UPDATE citydb.city_furniture f
                   SET lod2_implicit_ref_point = ST_SetSRID(ST_MakePoint(ST_X(f.lod2_implicit_ref_point),
                                                                         ST_Y(f.lod2_implicit_ref_point), t.z), 32632)
                   FROM tmp_lamp_z t WHERE f.id = t.id""")
    n_ref = cur.rowcount
    cur.execute("""UPDATE citydb.cityobject c
                   SET envelope = ST_Translate(c.envelope, 0, 0, t.dz), last_modification_date = now(),
                       updating_person = current_user, reason_for_update = %s
                   FROM tmp_lamp_z t WHERE c.id = t.id""", (REASON_HEIGHTS,))
    print(f"updated: {n_ref} reference points, {cur.rowcount} envelopes")
    bad = W.one(cur, """SELECT count(*) FROM tmp_lamp_z t JOIN citydb.city_furniture f ON f.id = t.id
                        JOIN citydb.cityobject c ON c.id = t.id
                        WHERE abs(ST_Z(f.lod2_implicit_ref_point) - t.z) > 1e-6
                           OR abs(ST_ZMin(c.envelope) - t.z) > 1e-6""")
    if bad or n_ref != len(new):
        raise SystemExit(f"check failed: {bad} lamps not at their new z, {n_ref} of {len(new)} updated")


def light_series(cur, year_hint: int | None = None):
    """[(time, 'on'|'off')] keyframes from the daylight illuminance series of the WeatherStation."""
    cur.execute("""SELECT t.period_begin, t.time_interval, t.values_list, t.interpolation_type
                   FROM citydb.ng3_weather_data w JOIN citydb.ng3_time_series t ON t.id = w.time_series_id
                   JOIN citydb.cityobject c ON c.id = w.id
                   WHERE c.gmlid = %s""", (f"WD_{STATION}_daylightIlluminance",))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"WD_{STATION}_daylightIlluminance not found: load the weather first "
                         "(cim-database/dynamizer/windows/load_window_lights.py)")
    begin, step, values, interp = row
    assert interp == "averageInSucceedingInterval" and float(step) == 1.0, (interp, step)
    vals = [float(v) for v in values.split()]
    begin = begin.astimezone(timezone(timedelta(hours=1)))   # EPW local standard time, as the windows
    states = [(begin + timedelta(hours=i), "off" if v >= lights.DAY_LUX else "on") for i, v in enumerate(vals)]
    return lights.keyframes(states)


def tvp_xml(ts_gmlid: str, frames) -> str:
    rgb = {"on": LIGHT_ON, "off": LIGHT_OFF}
    out = ['<tsml:TimeseriesTVP xmlns:tsml="http://www.opengis.net/tsml/1.0" '
           'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
           f'gml:id="{ts_gmlid}_tvp">',
           '<tsml:metadata><tsml:TimeseriesMetadata><tsml:temporalExtent>'
           f'<gml:TimePeriod gml:id="{ts_gmlid}_period"><gml:beginPosition>{frames[0][0].isoformat()}'
           f'</gml:beginPosition><gml:endPosition>{frames[-1][0].isoformat()}</gml:endPosition></gml:TimePeriod>'
           '</tsml:temporalExtent></tsml:TimeseriesMetadata></tsml:metadata>',
           '<tsml:defaultPointMetadata><tsml:PointMetadata>'
           '<tsml:interpolationType xlink:href="http://www.opengis.net/def/timeseries/InterpolationCode/ConstSucc" '
           'xlink:title="ConstSucc"/>'
           '<tsml:uom code="1">X3D colour (app:Color): red green blue, 0..1</tsml:uom>'
           '</tsml:PointMetadata></tsml:defaultPointMetadata>']
    for t, s in frames:
        out.append(f'<tsml:point><tsml:TimeValuePair><tsml:time>{t.isoformat()}</tsml:time>'
                   f'<tsml:value>{" ".join(f"{c:.4f}" for c in rgb[s])}</tsml:value>'
                   f'<tsml:comment>{escape(s)}</tsml:comment></tsml:TimeValuePair></tsml:point>')
    out.append("</tsml:TimeseriesTVP>")
    return "".join(out)


def load(cur) -> None:
    t0 = time.time()
    lamps = read_lamps()
    print(f"{len(lamps)} lamps from {LAMPS_FILE.name}: " +
          ", ".join(f"{k} {v}" for k, v in collections.Counter(l['source'] for l in lamps).items()))
    z = ground_heights(cur, lamps)
    lost = [l["gmlid"] for i, l in enumerate(lamps) if i not in z]
    for i, l in enumerate(lamps):
        l["z"] = z.get(i)
    lamps = [l for l in lamps if l["z"] is not None]
    print(f"ground heights: {len(lamps)} lamps, {len(lost)} without a surface within 60 m (skipped)  [{time.time() - t0:.1f} s]")

    app = W.one(cur, "INSERT INTO citydb.appearance (gmlid, name, description) VALUES (%s, %s, %s) RETURNING id",
                (APPEARANCE, "street lamp materials",
                 "Pole and head of every street lamp prototype; DYN_street_lamp_light changes the head's emissiveColor"))
    mat_pole = upsert_material(cur, app, MAT_POLE, "street lamp pole and arm", POLE_RGB)
    mat_head = upsert_material(cur, app, MAT_HEAD, "street lamp head (emissive while lit; DYN_street_lamp_light)", HEAD_RGB)
    protos = make_prototypes(cur, {(l["mount"], l["height"]) for l in lamps}, mat_pole, mat_head)
    print(f"{len(protos)} prototypes: {', '.join(sorted(protos))}")

    cur.execute("""CREATE TEMP TABLE tmp_lamp (gmlid text PRIMARY KEY, name text, x float8, y float8, z float8, h float8,
                     proto bigint, rot text) ON COMMIT DROP""")
    cur.copy_expert("COPY tmp_lamp FROM STDIN", io.StringIO("".join(
        f"{l['gmlid']}\t{(l['road_name'] or 'street lamp').replace(chr(9), ' ')}\t{l['x']}\t{l['y']}\t{l['z']}\t{l['height']}\t"
        f"{protos[l['proto']]}\t{rotation(l['azimuth'])}\n" for l in lamps)))
    cur.execute("""INSERT INTO citydb.cityobject (objectclass_id, gmlid, name, envelope, creation_date, last_modification_date,
                     updating_person, reason_for_update, lineage)
                   SELECT %s, gmlid, name,
                          ST_SetSRID(ST_MakePolygon(ST_MakeLine(ARRAY[ST_MakePoint(x - 2, y - 2, z), ST_MakePoint(x + 2, y - 2, z),
                            ST_MakePoint(x + 2, y + 2, z + h), ST_MakePoint(x - 2, y + 2, z + h), ST_MakePoint(x - 2, y - 2, z)])), 32632),
                          now(), now(), current_user, %s, %s
                   FROM tmp_lamp""", (OC_FURNITURE, REASON, LINEAGE))
    print(f"cityobject: {cur.rowcount} lamps  [{time.time() - t0:.1f} s]")
    cur.execute("""INSERT INTO citydb.city_furniture (id, objectclass_id, class, function, lod2_implicit_rep_id,
                     lod2_implicit_ref_point, lod2_implicit_transformation)
                   SELECT c.id, %s, 'street lighting', 'street lamp', t.proto,
                          ST_SetSRID(ST_MakePoint(t.x, t.y, t.z), 32632), t.rot
                   FROM tmp_lamp t JOIN citydb.cityobject c ON c.gmlid = t.gmlid AND c.lineage = %s""",
                (OC_FURNITURE, LINEAGE))
    print(f"city_furniture: {cur.rowcount}  [{time.time() - t0:.1f} s]")

    attrs = []
    for l in lamps:
        for name, v in (("lamp_source", l["source"]), ("osm_ref", l["osm_ref"]), ("road_class", l["road_class"]),
                        ("road_name", l["road_name"]), ("mount", l["mount"]), ("estimated", l["estimated"]),
                        ("osm_lamp_type", l["lamp_type"])):
            if v:
                attrs.append(f"{l['gmlid']}\t{name}\t1\t{v.replace(chr(9), ' ')}\t\\N\n")
        for name, v in (("height_m", l["height"]), ("power_W", l["power"]), ("luminous_flux_lm", l["flux"])):
            attrs.append(f"{l['gmlid']}\t{name}\t3\t\\N\t{v}\n")
    cur.execute("CREATE TEMP TABLE tmp_lamp_attr (gmlid text, attrname text, datatype int, strval text, realval float8) ON COMMIT DROP")
    cur.copy_expert("COPY tmp_lamp_attr FROM STDIN", io.StringIO("".join(attrs)))
    cur.execute("""INSERT INTO citydb.cityobject_genericattrib
                     (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, realval, cityobject_id)
                   SELECT x.gid, NULL, x.gid, x.attrname, x.datatype, x.strval, x.realval, x.cid
                   FROM (SELECT nextval('citydb.cityobject_genericatt_seq') AS gid, a.*, c.id AS cid
                         FROM tmp_lamp_attr a JOIN citydb.cityobject c ON c.gmlid = a.gmlid AND c.lineage = %s) x""", (LINEAGE,))
    print(f"generic attributes: {cur.rowcount}  [{time.time() - t0:.1f} s]")

    frames = light_series(cur)
    year = frames[0][0].year
    ts_gmlid = f"TS_street_lamp_light_{year}"
    ts = new_cityobject(cur, OC_ATOMIC_TS, ts_gmlid, f"street lamp light on/off ({year})", LINEAGE_DYN)
    cur.execute("INSERT INTO citydb.dym_timeseries (id, objectclass_id) VALUES (%s, %s)", (ts, OC_ATOMIC_TS))
    cur.execute("INSERT INTO citydb.dym_atomictimeseries (id, dynamicdatatvp) VALUES (%s, %s)", (ts, tvp_xml(ts_gmlid, frames)))
    dyn = new_cityobject(cur, OC_DYNAMIZER, "DYN_street_lamp_light", f"street lamp light ({len(lamps)} lamps)",
                           LINEAGE_DYN, f"Lamp heads emit warm white while the EPW daylight illuminance of {STATION} "
                                        f"is below {lights.DAY_LUX:g} lx (dusk to dawn), else nothing")
    cur.execute("""INSERT INTO citydb.dym_dynamizer (id, attributeref, cityobject_dynamizers_id, dynamicdata_id, starttime, endtime)
                   VALUES (%s, %s, NULL, %s, %s, %s)""",
                (dyn, f"//app:X3DMaterial[@gml:id='{MAT_HEAD}']/app:emissiveColor", ts, frames[0][0], frames[-1][0]))
    on_h = sum((t2 - t).total_seconds() / 3600 for (t, s), (t2, _) in zip(frames, frames[1:]) if s == "on")
    for name, value in (("observationProperty", "lamp_light"), ("uom", "X3D RGB 0..1"),
                        ("interpolation", "ConstSucc (each value holds until the next point)"), ("cycle", "P1Y"),
                        ("targetMaterial", MAT_HEAD), ("states", "on=#ffdb99 (lit); off=#000000"),
                        ("weatherStation", STATION), ("weatherData", f"WD_{STATION}_daylightIlluminance"),
                        ("rule", f"on while daylightIlluminance < {lights.DAY_LUX:g} lx (hourly)"),
                        ("run", RUN), ("source", "model"),
                        ("sourceDetail", "cim-database/public_lighting/load_street_lamps.py")):
        W.add_genattr(cur, dyn, name, string=value)
    W.add_genattr(cur, dyn, "lampCount", integer=len(lamps))
    W.add_genattr(cur, dyn, "hoursOnPerYear", integer=round(on_h))
    print(f"Dynamizer DYN_street_lamp_light: {len(frames)} keyframes, lit {on_h:.0f} h a year  [{time.time() - t0:.1f} s]")


def remove(cur) -> None:
    for lineage, classes in ((LINEAGE_DYN, (OC_DYNAMIZER, OC_ATOMIC_TS)), (LINEAGE, (OC_FURNITURE,))):
        n = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        for oc in classes:
            cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (lineage, oc))
        if W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,)):
            raise SystemExit(f"objects of lineage {lineage} could not be deleted")
        print(f"removed {n} objects of lineage {lineage}")
    cur.execute("SELECT id, relative_brep_id FROM citydb.implicit_geometry WHERE gmlid LIKE 'proto\\_lamp\\_%%'")
    protos = cur.fetchall()
    if protos:
        roots = [p[1] for p in protos]
        cur.execute("DELETE FROM citydb.implicit_geometry WHERE id = ANY(%s)", ([p[0] for p in protos],))
        cur.execute("DELETE FROM citydb.textureparam tp USING citydb.surface_geometry s "
                    "WHERE s.id = tp.surface_geometry_id AND s.root_id = ANY(%s)", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE root_id = ANY(%s) AND id <> root_id", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE id = ANY(%s)", (roots,))
    cur.execute("""DELETE FROM citydb.appear_to_surface_data a USING citydb.surface_data sd
                   WHERE sd.id = a.surface_data_id AND sd.gmlid IN (%s, %s)""", (MAT_POLE, MAT_HEAD))
    cur.execute("DELETE FROM citydb.surface_data WHERE gmlid IN (%s, %s)", (MAT_POLE, MAT_HEAD))
    cur.execute("DELETE FROM citydb.appearance WHERE gmlid = %s AND cityobject_id IS NULL", (APPEARANCE,))
    print(f"removed {len(protos)} prototypes, 2 materials, the appearance")


def counts(cur) -> dict[str, int]:
    out = {t: W.one(cur, f"SELECT count(*) FROM citydb.{t}") for t in (
        "cityobject", "city_furniture", "implicit_geometry", "surface_geometry", "textureparam", "surface_data",
        "appearance", "dym_dynamizer", "dym_atomictimeseries", "cityobject_genericattrib")}
    return out


def check(cur) -> None:
    cur.execute("""SELECT ig.gmlid, count(*), round(min(ST_Z(f.lod2_implicit_ref_point))::numeric, 1),
                          round(max(ST_Z(f.lod2_implicit_ref_point))::numeric, 1)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
                   JOIN citydb.implicit_geometry ig ON ig.id = f.lod2_implicit_rep_id GROUP BY 1 ORDER BY 2 DESC""", (LINEAGE,))
    for r in cur.fetchall():
        print(f"check: {r[0]:30s} {r[1]:6d} lamps, ground z {r[2]}..{r[3]}")
    cur.execute("""SELECT count(*) FILTER (WHERE sd.gmlid = %s), count(*) FILTER (WHERE sd.gmlid = %s)
                   FROM citydb.implicit_geometry ig JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id
                   JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id
                   WHERE ig.gmlid LIKE 'proto\\_lamp\\_%%'""", (MAT_POLE, MAT_HEAD))
    pole, head = cur.fetchone()
    print(f"check: prototype polygons -> {MAT_POLE} {pole}, {MAT_HEAD} {head}")
    if not head:
        raise SystemExit("check failed: no head polygons")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--test-remove", action="store_true")
    ap.add_argument("--update-heights", action="store_true",
                    help="only re-set the ground z of the loaded lamps (ground_heights()) and their envelopes")
    a = ap.parse_args()
    if a.test_remove and a.commit:
        ap.error("--test-remove is for dry runs")
    if a.update_heights and (a.replace or a.revert or a.test_remove):
        ap.error("--update-heights goes alone (with --commit or not)")
    conn = psycopg2.connect(host=a.host, port=a.port, dbname="citydb", user="cim_wizard_user", password=W.password(),
                            application_name="load_street_lamps")
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            before = counts(cur)
            existing = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = ANY(%s)", ([LINEAGE, LINEAGE_DYN],))
            if a.update_heights:
                update_heights(cur)
                check(cur)
            else:
                if a.revert or (existing and a.replace):
                    remove(cur)
                elif existing:
                    raise SystemExit(f"{existing} objects of a previous load exist: use --replace or --revert")
                if not a.revert:
                    load(cur)
                    check(cur)
                    if a.test_remove:
                        remove(cur)
                        diff = {k: (before[k], v) for k, v in counts(cur).items() if v != before[k]}
                        print(f"test-remove: rows that differ from before the load: {diff or 'none'}")
            after = counts(cur)
            print("rows: " + ", ".join(f"{k} {before[k]}->{after[k]}" for k in before if before[k] != after[k]))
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
