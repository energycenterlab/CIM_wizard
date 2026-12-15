"""Load GTT's public transport network into the live 3DCityDB 4.4.0 (65432) as CityGML 2.0.

Sources: the static GTFS in cim_transit.gtfs_* (load_gtfs.py), OpenStreetMap tracks, stations, entrances and stop
details (osm_transit.py -> data/osm/overpass_transit.json), and the torino_v2_relief surface for heights.

Model (gml:id, CityGML class, lineage):

  line_<route_id>          grp:CityObjectGroup, one per GTT line that enters the Comune      torino_transit_lines
                           class = mode (metro | tram | bus | funicular), function "public transport line";
                           members: its route variants (role route), stops (stop), metro stations (station),
                           metro entrances (entrance)
  network_tram / _metro    grp:CityObjectGroup of the tram tracks / metro tracks, stations, entrances
  route_<shape_id>         gen:GenericCityObject, one per GTFS shape of those lines: the path as a 3D curve      torino_transit_routes
                           (lod1Geometry, MultiCurve), clipped to the Comune and draped 0.35 m over the relief
                           (just above the road surface); the metro's runs at rail level (relief - METRO_DEPTH)
  stop_<stop_id>           frn:CityFurniture, one per GTFS stop in the Comune (bus, tram, rack railway)          torino_transit_stops
                           lod2 implicit geometry: proto_stop_shelter (OSM shelter=yes) or proto_stop_pole,
                           standing on the road / pavement surface, turned to the road of its nearest route
  tram_track_w<osm way>    tran:Railway (class "tram track", function "tram"), lod0Network = draped centre line,  torino_tram_tracks
                           with one tran:TrafficArea (<id>_ta, "tram track bed", 1.6 m wide strips, lod2MultiSurface)
  metro_track_w<osm way>   tran:Railway (class "metro track") at rail level, lod0Network only                    torino_metro
  metro_station_<stop_id>  gen:GenericCityObject, lod2 implicit proto_metro_station (60 x 16 x 8 m hall) at rail
                           level, along the track
  metro_entrance_n<osm>    frn:CityFurniture (function "metro entrance"), proto_metro_entrance (red totem)

Materials (global appearance transit_materials, X3DMaterial): mat_stop_frame, mat_stop_glass, mat_stop_sign,
mat_metro_sign, mat_metro_station, mat_tram_track.

Assumptions, recorded in the generic attribute `estimated` of the objects they touch:
  - metro rail level METRO_DEPTH = 18 m below the relief (no open depth data), station halls 60 x 16 x 8 m;
  - stops whose OSM shelter tag is missing get the pole prototype (shelter_source = assumed).
Counts per weekday (`trips_weekday`, `departures_weekday`) use the reference Tuesday printed at the start.

Deleting a grp:CityObjectGroup with the 3DCityDB delete functions also deletes members that are in no other group,
so --revert / --replace remove the members (by lineage) first and the groups last.

  python cim-database/transit/load_transit_network.py                         # dry run (rolls back)
  python cim-database/transit/load_transit_network.py --commit
  python cim-database/transit/load_transit_network.py --replace --commit      # after a new GTFS or OSM fetch
  python cim-database/transit/load_transit_network.py --revert [--commit]
  --test-remove (dry run only): load, check, remove again and compare row counts.

Data: GTT S.p.A. GTFS (non-commercial use, attribution); OpenStreetMap contributors (ODbL).
"""
from __future__ import annotations

import argparse
import collections
import io
import json
import math
import sys
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree
from pyproj import Transformer

import transit_common as C

sys.path.insert(0, str(C.REPO / "cim-database/public_lighting"))
import load_street_lamps as L  # noqa: E402  (box(), polygon_wkt())

W = C.W
OC_GENERIC, OC_FURNITURE, OC_GROUP, OC_RAILWAY, OC_TRAFFIC_AREA, OC_X3DMATERIAL = 5, 21, 23, 44, 47, 53
LIN_LINES, LIN_ROUTES, LIN_STOPS = "torino_transit_lines", "torino_transit_routes", "torino_transit_stops"
LIN_TRAM, LIN_METRO = "torino_tram_tracks", "torino_metro"
MEMBER_LINEAGES = [(LIN_ROUTES, (OC_GENERIC,)), (LIN_STOPS, (OC_FURNITURE,)),
                   (LIN_TRAM, (OC_RAILWAY, OC_TRAFFIC_AREA)), (LIN_METRO, (OC_RAILWAY, OC_GENERIC, OC_FURNITURE))]
OSM_FILE = C.DATA / "osm/overpass_transit.json"
RUN = "transit_network_v1"
APPEARANCE = "transit_materials"
MATERIALS = {   # gml:id -> (name, diffuse RGB 0..1, transparency)
    "mat_stop_frame": ("stop pole, shelter frame and bench", (0.26, 0.28, 0.30), 0.0),
    "mat_stop_glass": ("bus shelter glass", (0.70, 0.82, 0.88), 0.55),
    "mat_stop_sign": ("stop sign (palina)", (0.96, 0.66, 0.08), 0.0),
    "mat_metro_sign": ("metro entrance totem", (0.80, 0.08, 0.10), 0.0),
    "mat_metro_station": ("metro station hall", (0.78, 0.78, 0.74), 0.0),
    "mat_tram_track": ("tram track bed", (0.42, 0.40, 0.37), 0.0),
}
STEP = 10.0             # m between draped vertices
LIFT_ROUTE = 0.35       # route curves: just above the road surface (roads = relief + 0.30)
LIFT_TRACK = 0.32       # tram track bed
STOP_LIFT = C.ROAD_LIFT
METRO_DEPTH = 18.0      # assumed rail level below the relief
TRACK_WIDTH = 1.6
B = L.box


# ---------------------------------------------------------------------------- prototypes (m, z up, origin on the ground)
def prototypes() -> dict[str, dict[str, list]]:
    """{proto gml:id: {material gml:id: [polygons]}}. Stops: the road is on the -y side, the shelter back at +y."""
    pole = {"mat_stop_frame": B(-0.04, 0.04, -0.04, 0.04, 0, 2.6),
            "mat_stop_sign": B(-0.015, 0.015, -0.6, -0.04, 2.0, 2.6)}
    shelter = {
        "mat_stop_frame": (B(-2.1, 2.1, -0.15, 1.5, 2.45, 2.55)                  # roof
                           + B(-2.0, -1.9, 1.25, 1.35, 0, 2.45) + B(1.9, 2.0, 1.25, 1.35, 0, 2.45)   # posts
                           + B(-1.2, 1.2, 0.95, 1.3, 0.42, 0.47)                  # bench
                           + B(2.35, 2.43, -0.04, 0.04, 0, 2.6)),                 # sign pole
        "mat_stop_glass": B(-1.9, 1.9, 1.3, 1.33, 0.15, 2.35) + B(-2.0, -1.97, 0.15, 1.25, 0.15, 2.35),
        "mat_stop_sign": B(2.375, 2.405, -0.6, -0.04, 2.0, 2.6),
    }
    entrance = {"mat_stop_frame": B(-0.12, 0.12, -0.12, 0.12, 0, 2.6),
                "mat_metro_sign": B(-0.3, 0.3, -0.3, 0.3, 2.6, 3.2)}
    station = {"mat_metro_station": B(-30, 30, -8, 8, -1, 7)}     # origin at rail level, x along the track
    return {"proto_stop_pole": pole, "proto_stop_shelter": shelter,
            "proto_metro_entrance": entrance, "proto_metro_station": station}


# ---------------------------------------------------------------------------- helpers
class Rows:
    """Collects rows for COPY (text format) into one citydb table."""

    def __init__(self, table: str, cols: list[str]):
        self.table, self.cols, self.buf, self.n = table, cols, io.StringIO(), 0

    def add(self, *vals) -> None:
        out = []
        for v in vals:
            if v is None or (isinstance(v, float) and math.isnan(v)):
                out.append("\\N")
            else:
                out.append(str(v).replace("\\", "/").replace("\t", " ").replace("\n", " "))
        self.buf.write("\t".join(out) + "\n")
        self.n += 1

    def copy(self, cur) -> int:
        self.buf.seek(0)
        cur.copy_expert(f"COPY citydb.{self.table} ({', '.join(self.cols)}) FROM STDIN", self.buf)
        return self.n


def ids(cur, seq: str, n: int) -> list[int]:
    if n == 0:
        return []
    cur.execute(f"SELECT nextval('citydb.{seq}') FROM generate_series(1, %s)", (n,))
    return [r[0] for r in cur.fetchall()]


def envelope(xyz: np.ndarray, pad: float = 0.0) -> str:
    """3DCityDB envelope polygon of the points' 3D box, widened by `pad` m horizontally."""
    x0, y0, z0 = xyz.min(axis=0) - (pad, pad, 0)
    x1, y1, z1 = xyz.max(axis=0) + (pad, pad, 0)
    return (f"SRID=32632;POLYGON(({x0:.3f} {y0:.3f} {z0:.3f},{x1:.3f} {y0:.3f} {z0:.3f},{x1:.3f} {y1:.3f} {z1:.3f},"
            f"{x0:.3f} {y1:.3f} {z1:.3f},{x0:.3f} {y0:.3f} {z0:.3f}))")


def rot(theta: float) -> str:
    """4x4 row-major: rotation by theta (radians, counter-clockwise from east) about z."""
    c, s = math.cos(theta), math.sin(theta)
    return " ".join(f"{round(v, 6) + 0.0:.6g}" for v in (c, -s, 0, 0, s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))


def fill_along(z: np.ndarray) -> np.ndarray:
    """NaN heights along a line take the nearest valid height along it (linear in between)."""
    ok = ~np.isnan(z)
    if ok.all() or not ok.any():
        return z
    k = np.arange(len(z))
    return np.interp(k, k[ok], z[ok])


FAR = 2000.0   # m: a part wholly off the relief (the Comune's northern edge) takes the nearest relief node


def drape(relief: C.Relief, xy: np.ndarray, offset: float) -> np.ndarray:
    z = fill_along(relief.z_filled(xy[:, 0], xy[:, 1]))
    if np.isnan(z).all():
        z = fill_along(relief.z_filled(xy[:, 0], xy[:, 1], search=FAR))
    return z + offset


def parts(geom) -> list[np.ndarray]:
    if geom.is_empty:
        return []
    gs = getattr(geom, "geoms", [geom])
    return [np.asarray(g.coords)[:, :2] for g in gs if g.geom_type == "LineString" and g.length > 1.0]


def multiline(parts_xyz: list[np.ndarray]) -> str:
    return "SRID=32632;MULTILINESTRING(" + ",".join(C.wkt_linez(p) for p in parts_xyz) + ")"


def tangent(line: LineString, d: float) -> np.ndarray:
    a = np.asarray(line.interpolate(max(d - 3.0, 0.0)).coords[0][:2])
    b = np.asarray(line.interpolate(min(d + 3.0, line.length)).coords[0][:2])
    v = b - a
    return v / (np.linalg.norm(v) or 1.0)


class Attrs:
    def __init__(self):
        self.rows = []   # (cityobject_id, name, datatype, strval, intval, realval)

    def s(self, oid, name, v):
        if v not in (None, ""):
            self.rows.append((oid, name, 1, str(v), None, None))

    def i(self, oid, name, v):
        if v is not None:
            self.rows.append((oid, name, 2, None, int(v), None))

    def r(self, oid, name, v):
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            self.rows.append((oid, name, 3, None, None, round(float(v), 3)))

    def copy(self, cur) -> int:
        gid = ids(cur, "cityobject_genericatt_seq", len(self.rows))
        rows = Rows("cityobject_genericattrib", ["id", "parent_genattrib_id", "root_genattrib_id", "attrname", "datatype",
                                                 "strval", "intval", "realval", "cityobject_id"])
        for g, (oid, name, dt, sv, iv, rv) in zip(gid, self.rows):
            rows.add(g, None, g, name, dt, sv, iv, rv, oid)
        return rows.copy(cur)


# ---------------------------------------------------------------------------- reading
def reference_day(cur) -> tuple[str, date]:
    cur.execute("SELECT feed_version, start_date FROM cim_transit.gtfs_feed")
    ver, start = cur.fetchone()
    return ver, next(start + timedelta(k) for k in range(7) if (start + timedelta(k)).weekday() == 1)


SVC = """(SELECT service_id FROM cim_transit.gtfs_calendar
          WHERE start_date <= %(d)s AND end_date >= %(d)s AND {dow}
          UNION SELECT service_id FROM cim_transit.gtfs_calendar_dates WHERE date = %(d)s AND exception_type = 1
          EXCEPT SELECT service_id FROM cim_transit.gtfs_calendar_dates WHERE date = %(d)s AND exception_type = 2)"""


def read_gtfs(cur, day: date) -> dict:
    svc = SVC.format(dow=day.strftime("%A").lower())
    p = {"d": day}
    cur.execute(f"""SELECT r.route_id, r.agency_id, a.agency_name, r.short_name, r.long_name, r.mode, r.route_type,
                           r.color, r.text_color,
                           (SELECT count(*) FROM cim_transit.gtfs_trips t WHERE t.route_id = r.route_id
                              AND t.service_id IN {svc})
                    FROM cim_transit.gtfs_routes r JOIN cim_transit.gtfs_agency a USING (agency_id)
                    WHERE r.enters_comune ORDER BY r.agency_id, r.mode, r.sort_order, r.short_name""", p)
    lines = [dict(zip(("route_id", "agency_id", "agency_name", "short_name", "long_name", "mode", "route_type",
                       "color", "text_color", "trips_day"), r)) for r in cur.fetchall()]
    cur.execute(f"""SELECT t.shape_id, array_agg(DISTINCT t.route_id), mode() WITHIN GROUP (ORDER BY t.direction_id),
                           mode() WITHIN GROUP (ORDER BY t.headsign), count(*),
                           count(*) FILTER (WHERE t.service_id IN {svc}), ST_AsBinary(s.geom), s.length_m
                    FROM cim_transit.gtfs_trips t JOIN cim_transit.gtfs_shapes s USING (shape_id)
                    JOIN cim_transit.gtfs_routes r USING (route_id)
                    WHERE r.enters_comune GROUP BY t.shape_id, s.geom, s.length_m""", p)
    shapes = {r[0]: {"routes": r[1], "direction": r[2], "headsign": r[3], "trips": r[4], "trips_day": r[5],
                     "line": shapely.from_wkb(bytes(r[6])), "length": r[7]} for r in cur.fetchall()}
    cur.execute(f"""SELECT s.stop_id, s.stop_code, s.stop_name, s.stop_desc, s.wheelchair_boarding, s.stop_city,
                           s.in_comune, ST_X(s.geom), ST_Y(s.geom),
                           array_agg(DISTINCT r.route_id), array_agg(DISTINCT r.mode), array_agg(DISTINCT t.shape_id),
                           count(*) FILTER (WHERE t.service_id IN {svc})
                    FROM cim_transit.gtfs_stops s JOIN cim_transit.gtfs_stop_times st USING (stop_id)
                    JOIN cim_transit.gtfs_trips t USING (trip_id) JOIN cim_transit.gtfs_routes r USING (route_id)
                    WHERE r.enters_comune AND (s.in_comune OR r.mode = 'metro')
                    GROUP BY s.stop_id""", p)
    stops = [dict(zip(("stop_id", "stop_code", "stop_name", "stop_desc", "wheelchair", "stop_city", "in_comune", "x", "y",
                       "routes", "modes", "shapes", "departures_day"), r)) for r in cur.fetchall()]
    return {"lines": lines, "shapes": shapes, "stops": stops}


def read_osm(bnd, metro_line: LineString, metro_stops: list[dict]) -> dict:
    els = json.loads(OSM_FILE.read_text())["elements"]
    tr = Transformer.from_crs(4326, 32632, always_xy=True)

    def way_xy(e):
        x, y = tr.transform([p["lon"] for p in e["geometry"]], [p["lat"] for p in e["geometry"]])
        return np.column_stack([x, y])

    tram, metro, entrances, platforms = [], [], [], {}
    buf = metro_line.buffer(60.0)
    stations_xy = np.array([[s["x"], s["y"]] for s in metro_stops])
    for e in els:
        t = e.get("tags", {})
        if e["type"] == "way" and t.get("railway") == "tram" and t.get("service") != "inspection":
            g = LineString(way_xy(e)).intersection(bnd)
            for k, xy in enumerate(parts(g)):
                tram.append({"osm": e["id"], "part": k, "xy": xy, "service": t.get("service", ""),
                             "name": t.get("name", ""), "gauge": t.get("gauge", ""), "electrified": t.get("electrified", "")})
        elif e["type"] == "way" and t.get("railway") == "subway":
            line = LineString(way_xy(e))
            if line.intersection(buf).length >= 0.5 * line.length:     # line 1 in service, not depot or extension
                metro.append({"osm": e["id"], "xy": np.asarray(line.coords), "service": t.get("service", ""),
                              "layer": t.get("layer", "")})
        elif e["type"] == "node" and t.get("railway") == "subway_entrance":
            x, y = tr.transform(e["lon"], e["lat"])
            d = np.hypot(stations_xy[:, 0] - x, stations_xy[:, 1] - y)
            if d.min() <= 300:
                entrances.append({"osm": e["id"], "x": x, "y": y, "name": t.get("name", ""),
                                  "wheelchair": t.get("wheelchair", ""), "station": metro_stops[int(d.argmin())]["stop_id"]})
        elif e["type"] == "node" and t.get("ref") and (t.get("public_transport") == "platform" or t.get("highway") == "bus_stop"):
            platforms.setdefault(t["ref"], {"osm": e["id"], "shelter": t.get("shelter", ""), "bench": t.get("bench", ""),
                                            "departures_board": t.get("departures_board", "")})
    stations = []
    for e in els:
        t = e.get("tags", {})
        if e["type"] == "node" and (t.get("station") == "subway" or t.get("subway") == "yes"):
            x, y = tr.transform(e["lon"], e["lat"])
            stations.append({"osm": e["id"], "x": x, "y": y, "name": t.get("name", "")})
    return {"tram": tram, "metro": metro, "entrances": entrances, "platforms": platforms, "stations": stations}


# ---------------------------------------------------------------------------- load
def load(cur, now: str) -> dict:
    t0 = time.time()
    ver, day = reference_day(cur)
    reason = f"GTT public transport network from GTFS {ver} + OSM ({RUN})"
    print(f"GTFS feed {ver}; weekday counts for {day:%a %d %b %Y}")
    relief = C.Relief(cur)
    bnd = C.comune_boundary()
    g = read_gtfs(cur, day)
    line_by_id = {l["route_id"]: l for l in g["lines"]}
    metro_route = next(l["route_id"] for l in g["lines"] if l["mode"] == "metro")
    metro_shape = max((s for s in g["shapes"].values() if metro_route in s["routes"]), key=lambda s: s["trips"])
    metro_line = metro_shape["line"]
    metro_stops = [s for s in g["stops"] if s["modes"] == ["metro"]]
    osm = read_osm(bnd, metro_line, metro_stops)
    osm_platforms = osm["platforms"]
    print(f"{len(g['lines'])} lines, {len(g['shapes'])} shapes, {len(g['stops'])} stops ({len(metro_stops)} metro); "
          f"OSM: {len(osm['tram'])} tram track parts, {len(osm['metro'])} metro track ways, {len(osm['entrances'])} "
          f"entrances, {len(osm['platforms'])} platforms with ref  [{time.time() - t0:.1f} s]")

    attrs = Attrs()
    co = Rows("cityobject", ["id", "objectclass_id", "gmlid", "name", "description", "envelope", "creation_date",
                             "last_modification_date", "updating_person", "reason_for_update", "lineage"])
    members = collections.defaultdict(list)       # group gml:id -> [(member id, role)]
    member_env = collections.defaultdict(list)    # group gml:id -> [xyz arrays]

    def new_co(oid, oc, gmlid, name, env, lineage, description=None):
        co.add(oid, oc, gmlid, name, description, env, now, now, "cim_wizard_user", reason, lineage)

    # -- appearance, materials, prototypes
    app = W.one(cur, "INSERT INTO citydb.appearance (gmlid, name, description) VALUES (%s, %s, %s) RETURNING id",
                (APPEARANCE, "public transport materials", "GTT stops, metro entrances and stations, tram track beds"))
    mats = {}
    for gid, (name, rgb, transp) in MATERIALS.items():
        mats[gid] = W.one(cur, """INSERT INTO citydb.surface_data (gmlid, name, is_front, objectclass_id, x3d_transparency,
                                    x3d_ambient_intensity, x3d_specular_color, x3d_diffuse_color, x3d_emissive_color, x3d_is_smooth)
                                  VALUES (%s, %s, 1, %s, %s, 0.4, '0.0 0.0 0.0', %s, '0.0 0.0 0.0', 0) RETURNING id""",
                          (gid, name, OC_X3DMATERIAL, transp, " ".join(f"{c:.4f}" for c in rgb)))
        cur.execute("INSERT INTO citydb.appear_to_surface_data (surface_data_id, appearance_id) VALUES (%s, %s)", (mats[gid], app))
    protos = {}
    for pid, by_mat in prototypes().items():
        root = W.one(cur, "SELECT nextval('citydb.surface_geometry_seq')")
        cur.execute("""INSERT INTO citydb.surface_geometry (id, gmlid, parent_id, root_id, is_solid, is_composite,
                         is_triangulated, is_xlink, is_reverse) VALUES (%s, %s, NULL, %s, 0, 0, 0, 0, 0)""", (root, pid, root))
        k = 0
        for mat, polys in by_mat.items():
            for ring in polys:
                sid = W.one(cur, """INSERT INTO citydb.surface_geometry (gmlid, parent_id, root_id, is_solid, is_composite,
                                      is_triangulated, is_xlink, is_reverse, implicit_geometry)
                                    VALUES (%s, %s, %s, 0, 0, 0, 0, 0, ST_GeomFromText(%s)) RETURNING id""",
                            (f"{pid}_{mat[4:]}_{k}", root, root, L.polygon_wkt(ring)))
                cur.execute("INSERT INTO citydb.textureparam (surface_geometry_id, is_texture_parametrization, surface_data_id) "
                            "VALUES (%s, 0, %s)", (sid, mats[mat]))
                k += 1
        protos[pid] = W.one(cur, "INSERT INTO citydb.implicit_geometry (gmlid, relative_brep_id) VALUES (%s, %s) RETURNING id",
                            (pid, root))

    # -- route curves
    gen = Rows("generic_cityobject", ["id", "objectclass_id", "class", "function", "usage", "lod1_other_geom",
                                      "lod2_implicit_rep_id", "lod2_implicit_ref_point", "lod2_implicit_transformation"])
    shape_ids = sorted(g["shapes"])
    oid_shape = dict(zip(shape_ids, ids(cur, "cityobject_seq", len(shape_ids))))
    n_vertices = 0
    for sid in shape_ids:
        s = g["shapes"][sid]
        main = line_by_id[s["routes"][0]] if s["routes"][0] in line_by_id else line_by_id[next(r for r in s["routes"] if r in line_by_id)]
        metro = main["mode"] == "metro"
        geom = s["line"] if metro else s["line"].intersection(bnd)
        xyzs = []
        for xy in parts(geom):
            xy = C.densify(xy, STEP)
            z = drape(relief, xy, -METRO_DEPTH if metro else LIFT_ROUTE)
            xyzs.append(np.column_stack([xy, z]))
        if not xyzs:
            continue
        n_vertices += sum(len(p) for p in xyzs)
        oid = oid_shape[sid]
        allp = np.vstack(xyzs)
        new_co(oid, OC_GENERIC, f"route_{sid}", f"{main['short_name']} → {s['headsign']}", envelope(allp), LIN_ROUTES,
               f"Path of GTT line {main['short_name']} ({main['mode']}), GTFS shape {sid}")
        gen.add(oid, OC_GENERIC, "public transport route", main["mode"], "route variant (GTFS shape)", multiline(xyzs),
                None, None, None)
        for a, v in (("shape_id", sid), ("route_id", ",".join(s["routes"])), ("line", main["short_name"]),
                     ("mode", main["mode"]), ("headsign", s["headsign"])):
            attrs.s(oid, a, v)
        attrs.i(oid, "direction_id", s["direction"])
        attrs.i(oid, "trips_total", s["trips"])
        attrs.i(oid, "trips_weekday", s["trips_day"])
        attrs.r(oid, "length_m", s["length"])
        attrs.r(oid, "length_in_model_m", sum(LineString(p[:, :2]).length for p in xyzs))
        attrs.s(oid, "clipped_to_comune", "no" if metro else ("yes" if s["line"].difference(bnd.buffer(1)).length > 1 else "no"))
        attrs.s(oid, "height_rule", f"relief - {METRO_DEPTH:g} m (rail level)" if metro else f"relief + {LIFT_ROUTE:g} m")
        if metro:
            attrs.s(oid, "estimated", "z (metro depth)")
        for r in s["routes"]:
            if r in line_by_id:
                members[f"line_{r}"].append((oid, "route"))
                member_env[f"line_{r}"].append(allp)
    print(f"route curves: {len(shape_ids)} shapes, {n_vertices:,} draped vertices  [{time.time() - t0:.1f} s]")

    # -- stops (bus, tram, rack railway)
    furn = Rows("city_furniture", ["id", "objectclass_id", "class", "function", "usage", "lod2_implicit_rep_id",
                                   "lod2_implicit_ref_point", "lod2_implicit_transformation"])
    surface_stops = [s for s in g["stops"] if s["modes"] != ["metro"] and s["in_comune"]]
    oids = ids(cur, "cityobject_seq", len(surface_stops))
    sx, sy = np.array([s["x"] for s in surface_stops]), np.array([s["y"] for s in surface_stops])
    z = relief.z_filled(sx, sy)
    off_relief = np.isnan(z)
    z = np.where(off_relief, relief.z_filled(sx, sy, search=FAR), z) + STOP_LIFT
    n_shelter, n_assumed = 0, 0
    for oid, s, zs, off in zip(oids, surface_stops, z, off_relief):
        p = Point(s["x"], s["y"])
        cand = [g["shapes"][k]["line"] for k in s["shapes"] if k in g["shapes"]]
        line = min(cand, key=p.distance) if cand else LineString([(s["x"] - 5, s["y"]), (s["x"] + 5, s["y"])])
        d = line.project(p)
        q = np.asarray(line.interpolate(d).coords[0][:2])
        t = tangent(line, d)
        n = np.array([s["x"], s["y"]]) - q
        if np.linalg.norm(n) > 0.5:
            yv = n / np.linalg.norm(n)                       # local +y: from the road to the stop (shelter back)
            xv = np.array([yv[1], -yv[0]])
        else:
            xv, yv = t, np.array([-t[1], t[0]])
        plat = osm_platforms.get(s["stop_code"]) if s["stop_code"] else None
        shelter = bool(plat) and plat["shelter"] == "yes"
        n_shelter += shelter
        n_assumed += not (plat and plat["shelter"] in ("yes", "no"))
        proto = "proto_stop_shelter" if shelter else "proto_stop_pole"
        modes = sorted(s["modes"])
        func = {("tram",): "tram stop", ("bus",): "bus stop", ("bus", "tram"): "bus and tram stop",
                ("funicular",): "rack railway stop"}.get(tuple(m for m in modes if m != "metro"), " and ".join(modes) + " stop")
        names = sorted({line_by_id[r]["short_name"] for r in s["routes"] if r in line_by_id}, key=lambda v: (len(v), v))
        new_co(oid, OC_FURNITURE, f"stop_{s['stop_id']}", s["stop_name"],
               envelope(np.array([[s["x"], s["y"], zs], [s["x"], s["y"], zs + 2.6]]), pad=2.5), LIN_STOPS, s["stop_desc"])
        furn.add(oid, OC_FURNITURE, "public transport stop", func, "shelter" if shelter else "pole", protos[proto],
                 f"SRID=32632;POINT({s['x']:.3f} {s['y']:.3f} {zs:.3f})", rot(math.atan2(xv[1], xv[0])))
        for a, v in (("stop_id", s["stop_id"]), ("stop_code", s["stop_code"]), ("stop_name", s["stop_name"]),
                     ("stop_desc", s["stop_desc"]), ("lines", ", ".join(names)), ("modes", ", ".join(modes)),
                     ("stop_city", s["stop_city"]), ("shelter", "yes" if shelter else "no"),
                     ("shelter_source", "osm" if plat and plat["shelter"] in ("yes", "no") else "assumed"),
                     ("bench", (plat or {}).get("bench") or "unknown"),
                     ("departures_board", (plat or {}).get("departures_board") or ""),
                     ("osm_node", f"node/{plat['osm']}" if plat else "")):
            attrs.s(oid, a, v)
        attrs.i(oid, "wheelchair_boarding", s["wheelchair"])
        attrs.i(oid, "departures_weekday", s["departures_day"])
        est = ([] if plat and plat["shelter"] in ("yes", "no") else ["shelter"]) + (["z (off the relief)"] if off else [])
        attrs.s(oid, "estimated", ", ".join(est))
        for r in s["routes"]:
            if r in line_by_id:
                members[f"line_{r}"].append((oid, "stop"))
                member_env[f"line_{r}"].append(np.array([[s["x"], s["y"], zs]]))
    print(f"stops: {len(surface_stops):,} ({n_shelter:,} shelters, {n_assumed:,} without an OSM shelter tag)  "
          f"[{time.time() - t0:.1f} s]")

    # -- metro stations and entrances
    tc = Rows("transportation_complex", ["id", "objectclass_id", "class", "function", "usage", "lod0_network",
                                         "lod2_multi_surface_id"])
    st_oids = ids(cur, "cityobject_seq", len(metro_stops))
    station_z = {}
    ml_xyz = None
    for oid, s in zip(st_oids, metro_stops):
        d = metro_line.project(Point(s["x"], s["y"]))
        q = np.asarray(metro_line.interpolate(d).coords[0][:2])
        t = tangent(metro_line, d)
        zg = float(relief.z_filled(np.array([q[0]]), np.array([q[1]]), search=60)[0])
        if math.isnan(zg):          # outside the relief (Collegno): height along the draped metro curve
            if ml_xyz is None:
                xy = C.densify(np.asarray(metro_line.coords)[:, :2], STEP)
                ml_xyz = np.column_stack([xy, drape(relief, xy, 0.0)])
            zg = float(ml_xyz[np.argmin(np.hypot(ml_xyz[:, 0] - q[0], ml_xyz[:, 1] - q[1])), 2])
        zr = zg - METRO_DEPTH
        station_z[s["stop_id"]] = zg
        near = min(osm["stations"], key=lambda o: math.hypot(o["x"] - s["x"], o["y"] - s["y"]))
        osm_name = near["name"] if math.hypot(near["x"] - s["x"], near["y"] - s["y"]) < 300 else ""
        new_co(oid, OC_GENERIC, f"metro_station_{s['stop_id']}", s["stop_name"],
               envelope(np.array([[q[0], q[1], zr - 1], [q[0], q[1], zr + 7]]), pad=30), LIN_METRO,
               "Metro line 1 station hall at rail level (size and depth assumed)")
        gen.add(oid, OC_GENERIC, "metro station", "underground station", "line 1", None, protos["proto_metro_station"],
                f"SRID=32632;POINT({q[0]:.3f} {q[1]:.3f} {zr:.3f})", rot(math.atan2(t[1], t[0])))
        for a, v in (("stop_id", s["stop_id"]), ("stop_code", s["stop_code"]), ("stop_name", s["stop_name"]),
                     ("osm_name", osm_name), ("stop_city", s["stop_city"]), ("line", "M1"),
                     ("estimated", "depth_m, hall size (60 x 16 x 8 m)")):
            attrs.s(oid, a, v)
        attrs.r(oid, "depth_m", METRO_DEPTH)
        attrs.r(oid, "ground_z", zg)
        attrs.i(oid, "departures_weekday", s["departures_day"])
        attrs.i(oid, "wheelchair_boarding", s["wheelchair"])
        for grp in (f"line_{metro_route}", "network_metro"):
            members[grp].append((oid, "station"))
            member_env[grp].append(np.array([[q[0], q[1], zr - 1], [q[0], q[1], zr + 7]]))
    en_oids = ids(cur, "cityobject_seq", len(osm["entrances"]))
    ez = relief.z_filled(np.array([e["x"] for e in osm["entrances"]]), np.array([e["y"] for e in osm["entrances"]]))
    for oid, e, zg in zip(en_oids, osm["entrances"], ez):
        zg = station_z[e["station"]] if math.isnan(zg) else zg
        zs = zg + STOP_LIFT
        new_co(oid, OC_FURNITURE, f"metro_entrance_n{e['osm']}", e["name"] or "metro entrance",
               envelope(np.array([[e["x"], e["y"], zs], [e["x"], e["y"], zs + 3.2]]), pad=0.5), LIN_METRO)
        furn.add(oid, OC_FURNITURE, "public transport", "metro entrance", "line 1", protos["proto_metro_entrance"],
                 f"SRID=32632;POINT({e['x']:.3f} {e['y']:.3f} {zs:.3f})", rot(0.0))
        for a, v in (("osm_node", f"node/{e['osm']}"), ("name", e["name"]), ("wheelchair", e["wheelchair"]),
                     ("station_stop_id", e["station"]), ("line", "M1")):
            attrs.s(oid, a, v)
        for grp in (f"line_{metro_route}", "network_metro"):
            members[grp].append((oid, "entrance"))
            member_env[grp].append(np.array([[e["x"], e["y"], zs]]))
    print(f"metro: {len(metro_stops)} stations, {len(osm['entrances'])} entrances  [{time.time() - t0:.1f} s]")

    # -- metro tracks (lod0Network only, at rail level)
    mt_oids = ids(cur, "cityobject_seq", len(osm["metro"]))
    for oid, m in zip(mt_oids, osm["metro"]):
        xy = C.densify(m["xy"], STEP)
        z = drape(relief, xy, -METRO_DEPTH)
        if np.isnan(z).all():
            z = np.full(len(xy), float(np.nanmean(list(station_z.values()))) - METRO_DEPTH)
        xyz = np.column_stack([xy, z])
        new_co(oid, OC_RAILWAY, f"metro_track_w{m['osm']}", "metro line 1 track", envelope(xyz), LIN_METRO)
        tc.add(oid, OC_RAILWAY, "metro track", "metro", m["service"] or "running track", multiline([xyz]), None)
        attrs.s(oid, "osm_way", f"way/{m['osm']}")
        attrs.s(oid, "estimated", "z (metro depth)")
        attrs.r(oid, "depth_m", METRO_DEPTH)
        attrs.r(oid, "length_m", LineString(m["xy"]).length)
        members["network_metro"].append((oid, "track"))
        member_env["network_metro"].append(xyz)

    # -- tram tracks: Railway + TrafficArea (draped strips)
    ta = Rows("traffic_area", ["id", "objectclass_id", "class", "function", "usage", "surface_material",
                               "lod2_multi_surface_id", "transportation_complex_id"])
    sg = Rows("surface_geometry", ["id", "gmlid", "parent_id", "root_id", "is_solid", "is_composite", "is_triangulated",
                                   "is_xlink", "is_reverse", "geometry", "cityobject_id"])
    tp = Rows("textureparam", ["surface_geometry_id", "is_texture_parametrization", "surface_data_id"])
    tram = osm["tram"]
    rail_ids = ids(cur, "cityobject_seq", 2 * len(tram))
    strips = []
    for k, tw in enumerate(tram):
        xy = C.densify(tw["xy"], STEP)
        keep = np.r_[True, np.hypot(*np.diff(xy, axis=0).T) > 0.01]          # no zero-length segments
        xy = xy[keep]
        t = np.diff(xy, axis=0)
        t = t / np.linalg.norm(t, axis=1, keepdims=True)
        nl = np.column_stack([-t[:, 1], t[:, 0]]) * TRACK_WIDTH / 2
        quads = np.stack([xy[:-1] + nl, xy[:-1] - nl, xy[1:] - nl, xy[1:] + nl], axis=1)      # (m, 4, 2), CCW
        strips.append((xy, quads))
    n_quads = sum(len(q) for _, q in strips)
    sg_ids = iter(ids(cur, "surface_geometry_seq", len(tram) + n_quads))
    for k, (tw, (xy, quads)) in enumerate(zip(tram, strips)):
        rid, tid = rail_ids[2 * k], rail_ids[2 * k + 1]
        gml = f"tram_track_w{tw['osm']}" + (f"_{tw['part']}" if tw["part"] else "")
        z = drape(relief, xy, LIFT_TRACK)
        xyz = np.column_stack([xy, z])
        qz = relief.z_filled(quads[:, :, 0].ravel(), quads[:, :, 1].ravel()).reshape(quads.shape[:2])
        qz = np.where(np.isnan(qz), np.repeat(z[:-1, None], 4, axis=1), qz) + LIFT_TRACK
        new_co(rid, OC_RAILWAY, gml, tw["name"] or "tram track", envelope(xyz, pad=TRACK_WIDTH / 2), LIN_TRAM)
        new_co(tid, OC_TRAFFIC_AREA, f"{gml}_ta", "tram track bed", envelope(np.column_stack([quads.reshape(-1, 2), qz.ravel()])), LIN_TRAM)
        root = next(sg_ids)
        sg.add(root, f"{gml}_ta_ms", None, root, 0, 0, 0, 0, 0, None, tid)
        for qi in range(len(quads)):
            sid = next(sg_ids)
            ring = [(*quads[qi, c], qz[qi, c]) for c in range(4)]
            sg.add(sid, None, root, root, 0, 0, 0, 0, 0,
                   "SRID=32632;" + L.polygon_wkt([tuple(round(v, 3) for v in p) for p in ring]), tid)
            tp.add(sid, 0, mats["mat_tram_track"])
        tc.add(rid, OC_RAILWAY, "tram track", "tram", tw["service"] or "running track", multiline([xyz]), None)
        ta.add(tid, OC_TRAFFIC_AREA, "tram track bed", "tram track bed", tw["service"] or "running track",
               "grooved rail", root, rid)
        attrs.s(rid, "osm_way", f"way/{tw['osm']}")
        attrs.s(rid, "service", tw["service"])
        attrs.s(rid, "gauge_mm", tw["gauge"])
        attrs.s(rid, "electrified", tw["electrified"])
        attrs.r(rid, "length_m", LineString(tw["xy"]).length)
        attrs.r(rid, "track_bed_width_m", TRACK_WIDTH)
        members["network_tram"].append((rid, "track"))
        member_env["network_tram"].append(xyz)
    print(f"tram tracks: {len(tram)} railways, {n_quads:,} track-bed strips; metro tracks: {len(osm['metro'])}  "
          f"[{time.time() - t0:.1f} s]")

    # -- line groups and the two networks
    grp = Rows("cityobjectgroup", ["id", "objectclass_id", "class", "function", "usage"])
    gtc = Rows("group_to_cityobject", ["cityobject_id", "cityobjectgroup_id", "role"])
    groups = [(f"line_{l['route_id']}", l) for l in g["lines"]] + [("network_tram", None), ("network_metro", None)]
    g_oids = ids(cur, "cityobject_seq", len(groups))
    for oid, (gml, l) in zip(g_oids, groups):
        env = envelope(np.vstack(member_env[gml])) if member_env[gml] else None
        if l:
            new_co(oid, OC_GROUP, gml, f"{l['short_name']} – {l['long_name']}", env, LIN_LINES,
                   f"GTT line {l['short_name']} ({l['mode']}, {l['agency_name']})")
            grp.add(oid, OC_GROUP, l["mode"], "public transport line", l["agency_name"])
            for a, v in (("route_id", l["route_id"]), ("short_name", l["short_name"]), ("long_name", l["long_name"]),
                         ("mode", l["mode"]), ("agency_id", l["agency_id"]), ("agency", l["agency_name"]),
                         ("colour", f"#{l['color']}" if l["color"] else ""),
                         ("text_colour", f"#{l['text_color']}" if l["text_color"] else ""),
                         ("reference_weekday", day.isoformat()), ("gtfs_feed_version", ver),
                         ("source", "GTT S.p.A. GTFS (non-commercial use; www.gtt.to.it)")):
                attrs.s(oid, a, v)
            attrs.i(oid, "route_type", l["route_type"])
            attrs.i(oid, "trips_weekday", l["trips_day"])
        else:
            mode = gml.split("_")[1]
            new_co(oid, OC_GROUP, gml, f"GTT {mode} network", env, LIN_LINES,
                   f"Every {mode} track" + (", station and entrance" if mode == "metro" else "") + " in the model")
            grp.add(oid, OC_GROUP, mode, "public transport network", "infrastructure")
            attrs.s(oid, "source", "OpenStreetMap contributors (ODbL)" + ("; GTT GTFS stations" if mode == "metro" else ""))
        seen = set()
        for mid, role in members[gml]:
            if (mid, role) not in seen:
                seen.add((mid, role))
                gtc.add(mid, oid, role)

    # -- write
    out = {}
    for rows in (co, gen, furn, tc, sg, ta, tp, grp, gtc):
        out[rows.table] = rows.copy(cur)
    out["genericattrib"] = attrs.copy(cur)
    print("rows: " + ", ".join(f"{k} {v:,}" for k, v in out.items()) + f"  [{time.time() - t0:.1f} s]")
    return out


def remove(cur) -> None:
    for lineage, classes in MEMBER_LINEAGES + [(LIN_LINES, (OC_GROUP,))]:
        n = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        for oc in classes:
            cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (lineage, oc))
        left = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        if left:
            raise SystemExit(f"{left} objects of lineage {lineage} could not be deleted")
        print(f"removed {n} objects of lineage {lineage}")
    cur.execute("SELECT id, relative_brep_id FROM citydb.implicit_geometry WHERE gmlid = ANY(%s)", (list(prototypes()),))
    pr = cur.fetchall()
    if pr:
        roots = [p[1] for p in pr]
        cur.execute("DELETE FROM citydb.implicit_geometry WHERE id = ANY(%s)", ([p[0] for p in pr],))
        cur.execute("DELETE FROM citydb.textureparam tp USING citydb.surface_geometry s "
                    "WHERE s.id = tp.surface_geometry_id AND s.root_id = ANY(%s)", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE root_id = ANY(%s) AND id <> root_id", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE id = ANY(%s)", (roots,))
    cur.execute("DELETE FROM citydb.textureparam tp USING citydb.surface_data sd "
                "WHERE sd.id = tp.surface_data_id AND sd.gmlid = ANY(%s)", (list(MATERIALS),))
    cur.execute("DELETE FROM citydb.appear_to_surface_data a USING citydb.surface_data sd "
                "WHERE sd.id = a.surface_data_id AND sd.gmlid = ANY(%s)", (list(MATERIALS),))
    cur.execute("DELETE FROM citydb.surface_data WHERE gmlid = ANY(%s)", (list(MATERIALS),))
    cur.execute("DELETE FROM citydb.appearance WHERE gmlid = %s AND cityobject_id IS NULL", (APPEARANCE,))
    print(f"removed {len(pr)} prototypes, {len(MATERIALS)} materials, the appearance")


def counts(cur) -> dict[str, int]:
    return {t: W.one(cur, f"SELECT count(*) FROM citydb.{t}") for t in (
        "cityobject", "generic_cityobject", "city_furniture", "cityobjectgroup", "group_to_cityobject",
        "transportation_complex", "traffic_area", "implicit_geometry", "surface_geometry", "textureparam",
        "surface_data", "appearance", "cityobject_genericattrib")}


def check(cur) -> None:
    cur.execute("""SELECT c.lineage, o.classname, count(*) FROM citydb.cityobject c
                   JOIN citydb.objectclass o ON o.id = c.objectclass_id
                   WHERE c.lineage = ANY(%s) GROUP BY 1, 2 ORDER BY 1, 2""",
                ([LIN_LINES, LIN_ROUTES, LIN_STOPS, LIN_TRAM, LIN_METRO],))
    for r in cur.fetchall():
        print(f"check: {r[0]:24s} {r[1]:22s} {r[2]:6d}")
    cur.execute("""SELECT g.class, count(DISTINCT g.id), count(*) FILTER (WHERE m.role = 'route'),
                          count(*) FILTER (WHERE m.role = 'stop'), count(*) FILTER (WHERE m.role IN ('station', 'entrance', 'track'))
                   FROM citydb.cityobjectgroup g JOIN citydb.cityobject c ON c.id = g.id AND c.lineage = %s
                   LEFT JOIN citydb.group_to_cityobject m ON m.cityobjectgroup_id = g.id GROUP BY 1 ORDER BY 2 DESC""",
                (LIN_LINES,))
    for r in cur.fetchall():
        print(f"check: groups {r[0]:10s} {r[1]:4d} groups: {r[2]} route, {r[3]} stop, {r[4]} station/entrance/track memberships")
    cur.execute("""SELECT g.function, count(*), round(min(ST_Z(f.lod2_implicit_ref_point))::numeric, 1),
                          round(max(ST_Z(f.lod2_implicit_ref_point))::numeric, 1)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = ANY(%s)
                   JOIN citydb.city_furniture g ON g.id = f.id GROUP BY 1 ORDER BY 2 DESC""", ([LIN_STOPS, LIN_METRO],))
    for r in cur.fetchall():
        print(f"check: furniture {r[0]:20s} {r[1]:5d}, z {r[2]}..{r[3]}")
    cur.execute("""SELECT count(*), round(min(ST_ZMin(g.lod1_other_geom))::numeric, 1), round(max(ST_ZMax(g.lod1_other_geom))::numeric, 1)
                   FROM citydb.generic_cityobject g JOIN citydb.cityobject c ON c.id = g.id AND c.lineage = %s""", (LIN_ROUTES,))
    print("check: route curves %s, z %s..%s" % cur.fetchone())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--test-remove", action="store_true")
    a = ap.parse_args()
    if a.test_remove and a.commit:
        ap.error("--test-remove is for dry runs")
    conn = C.connect(app="load_transit_network")
    now = datetime.now(timezone.utc).isoformat()
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            before = counts(cur)
            lineages = [l for l, _ in MEMBER_LINEAGES] + [LIN_LINES]
            existing = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = ANY(%s)", (lineages,))
            if a.revert:
                remove(cur)
            else:
                if existing:
                    if not a.replace:
                        raise SystemExit(f"{existing} transit objects already loaded; use --replace or --revert")
                    remove(cur)
                load(cur, now)
                check(cur)
                if a.test_remove:
                    remove(cur)
                    after = counts(cur)
                    diff = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
                    print("test-remove: row counts identical to before" if not diff else f"test-remove: DIFFERENT {diff}")
        if a.commit:
            conn.commit()
            print("committed")
        else:
            conn.rollback()
            print("dry run: rolled back (use --commit)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
