"""Load "Noi" (Luigi Stoisa, 1998), the Luci d'Artista Christmas lights of Via Garibaldi, into the live 3DCityDB
(65432) as CityGML 2.0 city furniture, with two Energy ADE schedules (installation, lighting) and the Dynamizers
that follow them: the arches are there from 20 November to 10 February, and lit red at night while they are.

Model (3DCityDB 4.4.0, the same pattern as the street lamps in ../load_street_lamps.py):

  frn:CityFurniture noi_garibaldi_<01..15>                                       (lineage luci_artista_noi)
    class "festive lighting", function "light art installation", usage "Luci d'Artista"
    lod2ImplicitRepresentation -> proto_noi_arch   (tube polygons -> mat_noi_tube, frame -> mat_noi_frame)
      referencePoint = the street surface below the centre of the arch (midway between the facades)
      transformationMatrix = rotation about z: the arch plane across the street
    lod2Geometry = MultiSurface of the suspension cables to the facades (this arch's street width) -> mat_noi_frame
    gen attributes: artwork, artist, artwork_year, event, installed_period, installation_schedule,
                    lighting_schedule, light_source, arch_index, ..., estimated (which values are assumptions)

  nrg3:ScheduleLibrary SL_luci_artista                                     (lineage luci_artista_schedules)
    nrg3:AtomicSchedule SCH_noi_installation (typicalYear) -> RegularTimeSeries TS_noi_installation_2026:
        365 daily values, 1 = installed (every year from 20 Nov to 10 Feb), 0 = not there
    nrg3:AtomicSchedule SCH_noi_lighting (typicalYear) -> RegularTimeSeries TS_noi_lighting_2026:
        8,760 hourly values, 1 = lit: installed, and night (the EPW daylight illuminance of the WeatherStation
        WD_WS_Torino_Caselle_160590_daylightIlluminance below 1,000 lx, the rule of the street lamps and windows)

  dym:Dynamizer (lineage dyn_luci_artista_noi; TimeseriesML TVP, ConstSucc, cycle P1Y; one point per change)
    DYN_noi_light            //app:X3DMaterial[@gml:id='mat_noi_tube']/app:emissiveColor  red while SCH_noi_lighting = 1
    DYN_noi_installed_tube   //app:X3DMaterial[@gml:id='mat_noi_tube']/app:transparency   0 installed, 1 not there
    DYN_noi_installed_frame  //app:X3DMaterial[@gml:id='mat_noi_frame']/app:transparency  (frame and cables)

What is known and what is estimated:
  - MuseoTorino: arches 8 m wide, red fluorescent tubes, 1998, pairs of a man and a woman whose heads
    interpenetrate at the top of each arch. Guida Torino (2025/26): 15 pairs. Turinoise, Piemonte Weekend,
    Viaggiapiccoli (2026/27): in Via Garibaldi; season 23 Oct 2026 - 10 Jan 2027; indicative hours 18:00-23:45.
  - The schedules are the user's scenario (2 Dec 2026): installed 20 Nov - 10 Feb, lit at night. They replace
    the published season and hours, which the first load (2 Dec 2026) used.
  - Estimated: where along the street the 15 arches hang (evenly, Piazza Castello to Piazza Statuto, away from
    crossings and the street lamps), their height (toes 5.3 m, heads 9.3 m, read from a photo), the outline of
    the figures, the frame and the cables.

Via Garibaldi is the OSM axis (ways 667863901, 196500632, 152186221, 395600341); the facades are the ground
surfaces of the buildings in the database.

Run from the repo root in the webgis env (password: PGPASSWORD or citydb_gateway/.env):
  python cim-database/public_lighting/luci_artista/load_noi.py                      # dry run (rolls back)
  python cim-database/public_lighting/luci_artista/load_noi.py --commit
  python cim-database/public_lighting/luci_artista/load_noi.py --replace --commit   # after changing geometry/schedules
  python cim-database/public_lighting/luci_artista/load_noi.py --revert [--commit]
  --test-remove (dry run only): load, check, remove again and compare row counts.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import numpy as np
import psycopg2
from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, unary_union

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import load_street_lamps as S  # noqa: E402  (W helpers, ground_heights, rotation, upsert_material, polygon_wkt)
import noi_geometry as G  # noqa: E402

W = S.W
AXIS_WAYS = (667863901, 196500632, 152186221, 395600341)   # Via Giuseppe Garibaldi, Piazza Castello -> Piazza Statuto
ROADS_FILE = HERE.parent / "data/overpass_lit_roads_geom.json"
ARCHES_FILE = HERE.parent / "data/noi_arches.geojson"
OC_FURNITURE, OC_DYNAMIZER, OC_ATOMIC_TS = S.OC_FURNITURE, S.OC_DYNAMIZER, S.OC_ATOMIC_TS
OC_REGULAR_TS, OC_ATOMIC_SCHED, OC_SCHED_LIBRARY = W.OC_REGULAR_TS, W.OC_ATOMIC_SCHED, W.OC_SCHED_LIBRARY
LINEAGE = "luci_artista_noi"
LINEAGE_DYN = "dyn_luci_artista_noi"
LINEAGE_SCHED = "luci_artista_schedules"
LIBRARY = "SL_luci_artista"
SCH_INSTALL, SCH_LIGHT = "SCH_noi_installation", "SCH_noi_lighting"
APPEARANCE = "noi_materials"
MAT_TUBE, MAT_FRAME = "mat_noi_tube", "mat_noi_frame"
PROTO = "proto_noi_arch"
RUN = "noi_via_garibaldi_v2"
REASON = f"Luci d'Artista 'Noi' (Luigi Stoisa) in Via Garibaldi, installation and lighting schedules ({RUN})"
TUBE_RGB = (0.72, 0.20, 0.16)      # red-coated tube by day
FRAME_RGB = (0.30, 0.31, 0.32)     # galvanised steel frame and cables
LIGHT_ON = (1.0, 0.165, 0.078)     # #ff2a14, red tube lit
LIGHT_OFF = (0.0, 0.0, 0.0)
COUNT = 15                         # Guida Torino: "quindici coppie"
INSTALLED = ((11, 20), (2, 10))    # installed every year from 20 Nov to 10 Feb (the user's scenario, 2 Dec 2026)
STATION = S.STATION                # Torino Caselle EPW in the database: night = daylight illuminance < 1,000 lx
TZ = ZoneInfo("Europe/Rome")
UTC1 = timezone(timedelta(hours=1))  # EPW hours are local standard time
YEAR = 2026
SOURCES = ("MuseoTorino https://www.museotorino.it/view/s/554b148d59d64d78b5612211f2e46cbf (8 m arches, red "
           "fluorescent tubes, 1998); Guida Torino https://www.guidatorino.com/luci-artista-torino-2025-mappa/ "
           "(15 pairs); Piemonte Weekend https://www.piemonteweekend.it/articoli/luci-artista-torino/ (2026-2027: Via "
           "Garibaldi, 23 Oct - 10 Jan, about 18:00-23:45); schedules: the user's scenario (installed 20 Nov - "
           "10 Feb, lit at night)")


# ---------------------------------------------------------------------------- where the arches hang
def axis_line() -> LineString:
    """Via Garibaldi centre line in EPSG:32632, from Piazza Castello (s = 0) to Piazza Statuto."""
    if ROADS_FILE.exists():
        ways = {e["id"]: e for e in json.loads(ROADS_FILE.read_text())["elements"] if e["type"] == "way"}
    else:
        q = f"[out:json][timeout:60];way(id:{','.join(map(str, AXIS_WAYS))});out geom;"
        req = urllib.request.Request("https://overpass-api.de/api/interpreter", data=q.encode(),
                                     headers={"User-Agent": "CIM-wizard cim-database/public_lighting/luci_artista (research)"})
        ways = {e["id"]: e for e in json.load(urllib.request.urlopen(req, timeout=90))["elements"]}
    tr = Transformer.from_crs(4326, 32632, always_xy=True)
    lines = []
    for wid in AXIS_WAYS:
        g = ways[wid]["geometry"]
        xs, ys = tr.transform([p["lon"] for p in g], [p["lat"] for p in g])
        lines.append(LineString(zip(xs, ys)))
    line = linemerge(lines)
    if line.geom_type != "LineString":
        raise SystemExit(f"Via Garibaldi ways do not join into one line: {line.geom_type}")
    if line.coords[0][0] < line.coords[-1][0]:      # start at the east end (Piazza Castello)
        line = LineString(list(line.coords)[::-1])
    return line


def facades(cur, axis: LineString):
    cur.execute("""SELECT ST_AsBinary(ST_Force2D(s.geometry))
                   FROM citydb.thematic_surface ts
                   JOIN citydb.surface_geometry s ON s.root_id = ts.lod2_multi_surface_id AND s.geometry IS NOT NULL
                   WHERE ts.objectclass_id = 35 AND s.geometry && ST_Buffer(ST_GeomFromText(%s, 32632), 30)""",
                (axis.wkt,))
    polys = [wkb.loads(bytes(r[0])).buffer(0) for r in cur.fetchall()]
    print(f"facades: {len(polys)} building ground surfaces within 30 m of the street")
    return unary_union(polys)


def frame_at(axis: LineString, s: float):
    p = axis.interpolate(s)
    a, b = axis.interpolate(max(s - 1.0, 0.0)), axis.interpolate(min(s + 1.0, axis.length))
    t = np.array([b.x - a.x, b.y - a.y]); t /= np.linalg.norm(t)
    return np.array([p.x, p.y]), t, np.array([-t[1], t[0]])        # point, tangent, left normal


def facade_distances(fp, axis: LineString, s: float, reach: float = 12.0):
    """Distance from the axis to the first facade on the left and on the right (None if none within reach)."""
    p, _, n = frame_at(axis, s)
    if fp.contains(Point(*p)):
        return None, None
    out = []
    for sg in (1, -1):
        ray = LineString([tuple(p), tuple(p + sg * reach * n)])
        hit = ray.intersection(fp.boundary)
        geoms = [g for g in getattr(hit, "geoms", [hit]) if not g.is_empty]
        out.append(min((Point(*p).distance(g) for g in geoms), default=None))
    return tuple(out)


def place_arches(cur, axis: LineString, fp, count: int, start: float, end: float) -> list[dict]:
    """`count` arches from s = start to s = length - end, evenly spaced over the stretches where an arch can hang:
    facades on both sides, 9-16 m apart, for 1.5 m either side, and no street lamp of the street within 2.5 m.
    Cross streets and the front of the Chiesa dei Santi Martiri (not among the buildings in the database) are
    skipped, so the arches there are as far apart as everywhere else plus the gap."""
    cur.execute("""SELECT ST_X(f.lod2_implicit_ref_point), ST_Y(f.lod2_implicit_ref_point)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
                   WHERE ST_DWithin(f.lod2_implicit_ref_point, ST_GeomFromText(%s, 32632), 8)""", (S.LINEAGE, axis.wkt))
    lamp_s = np.array([axis.project(Point(x, y)) for x, y in cur.fetchall()])
    print(f"street lamps within 8 m of the axis: {len(lamp_s)}")
    grid = np.arange(0.0, axis.length, 0.5)
    dist = [facade_distances(fp, axis, s) for s in grid]
    ok = np.array([l is not None and r is not None and 9.0 <= l + r <= 16.0 for l, r in dist])
    good = ok & np.roll(ok, 3) & np.roll(ok, -3)           # +-1.5 m
    good[:3] = good[-3:] = False
    if len(lamp_s):
        good &= np.min(np.abs(grid[:, None] - lamp_s[None, :]), axis=1) >= 2.5
    good &= (grid >= start) & (grid <= axis.length - end)
    idx = np.nonzero(good)[0]
    if len(idx) < count:
        raise SystemExit(f"only {len(idx)} places for {count} arches")
    # even spacing along the usable length only (the usable 0.5 m steps, counted)
    arches = []
    for k, i in enumerate(idx[np.round(np.linspace(0, len(idx) - 1, count)).astype(int)]):
        s = float(grid[i])
        dl, dr = dist[i]
        p, t, n = frame_at(axis, s)
        c = p + n * (dl - dr) / 2                            # midway between the facades
        az = (math.degrees(math.atan2(n[0], n[1])) + 360) % 360   # prototype +x (the woman's side) -> left normal
        arches.append({"index": k + 1, "gmlid": f"noi_garibaldi_{k + 1:02d}", "s": round(s, 1),
                       "x": round(float(c[0]), 3), "y": round(float(c[1]), 3), "width": round(dl + dr, 2),
                       "azimuth": round(az, 2)})
    return arches


# ---------------------------------------------------------------------------- the two schedules
def installed_on(day: date) -> bool:
    (m0, d0), (m1, d1) = INSTALLED
    return (day.month, day.day) >= (m0, d0) or (day.month, day.day) <= (m1, d1)


def daylight(cur) -> tuple[datetime, list[float]]:
    """Hourly daylight illuminance (lx) of the WeatherStation's typical year, from its first hour (UTC+1)."""
    cur.execute("""SELECT t.period_begin, t.time_interval, t.time_interval_unit, t.values_list, t.interpolation_type
                   FROM citydb.ng3_weather_data w JOIN citydb.ng3_time_series t ON t.id = w.time_series_id
                   JOIN citydb.cityobject c ON c.id = w.id WHERE c.gmlid = %s""", (f"WD_{STATION}_daylightIlluminance",))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"WD_{STATION}_daylightIlluminance not found: load the weather first "
                         "(cim-database/dynamizer/windows/load_window_lights.py)")
    begin, step, unit, values, interp = row
    assert float(step) == 1.0 and unit == "hour" and interp == "averageInSucceedingInterval", (step, unit, interp)
    return begin.astimezone(UTC1), [float(v) for v in values.split()]


def schedules(cur) -> dict:
    """The installation schedule (daily, 0/1) and the lighting schedule (hourly, 0/1) for the EPW year."""
    begin, lux = daylight(cur)
    if begin.year != YEAR or (begin.month, begin.day, begin.hour) != (1, 1, 0):
        raise SystemExit(f"the weather year starts {begin}, expected {YEAR}-01-01 00:00 UTC+1")
    days = [date(YEAR, 1, 1) + timedelta(days=i) for i in range((date(YEAR + 1, 1, 1) - date(YEAR, 1, 1)).days)]
    install = [1 if installed_on(d) else 0 for d in days]
    hours = [begin + timedelta(hours=i) for i in range(len(lux))]
    light = [1 if installed_on(t.date()) and v < S.lights.DAY_LUX else 0 for t, v in zip(hours, lux)]
    return {"begin": begin, "days": days, "install": install, "hours": hours, "light": light}


def frames_of(times: list[datetime], values: list[int], step: timedelta, names: dict[int, str]):
    """Step-series keyframes: the first time of each run of equal values, plus the end."""
    out = []
    for t, v in zip(times, values):
        if not out or out[-1][1] != names[v]:
            out.append((t, names[v]))
    out.append((times[-1] + step, names[values[-1]]))
    return out


def tvp_xml(ts_gmlid: str, frames, values: dict[str, str], uom: str) -> str:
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
           f'<tsml:uom code="1">{escape(uom)}</tsml:uom>'
           '</tsml:PointMetadata></tsml:defaultPointMetadata>']
    for t, s in frames:
        out.append(f'<tsml:point><tsml:TimeValuePair><tsml:time>{t.isoformat()}</tsml:time>'
                   f'<tsml:value>{values[s]}</tsml:value>'
                   f'<tsml:comment>{escape(s)}</tsml:comment></tsml:TimeValuePair></tsml:point>')
    out.append("</tsml:TimeseriesTVP>")
    return "".join(out)


# ---------------------------------------------------------------------------- load
def new_cityobject(cur, oc: int, gmlid: str, name: str, lineage: str, description: str | None = None,
                   envelope: str | None = None) -> int:
    return W.one(cur, """INSERT INTO citydb.cityobject (objectclass_id, gmlid, name, description, envelope, creation_date,
                           last_modification_date, updating_person, reason_for_update, lineage)
                         VALUES (%s, %s, %s, %s, ST_GeomFromText(%s, 32632), now(), now(), current_user, %s, %s)
                         RETURNING id""", (oc, gmlid, name, description, envelope, REASON, lineage))


def insert_surfaces(cur, root_gmlid: str, polygons: list[tuple[str, list, int]], *, implicit: bool,
                    cityobject: int | None = None) -> int:
    """A MultiSurface root and one polygon row per (suffix, ring, material); returns the root id."""
    root = W.one(cur, "SELECT nextval('citydb.surface_geometry_seq')")
    cur.execute("""INSERT INTO citydb.surface_geometry (id, gmlid, parent_id, root_id, is_solid, is_composite,
                     is_triangulated, is_xlink, is_reverse, cityobject_id) VALUES (%s, %s, NULL, %s, 0, 0, 0, 0, 0, %s)""",
                (root, root_gmlid, root, cityobject))
    col = "implicit_geometry" if implicit else "geometry"
    for suffix, ring, mat in polygons:
        wkt = S.polygon_wkt(ring)
        geom = f"ST_GeomFromText(%s)" if implicit else "ST_GeomFromText(%s, 32632)"
        sid = W.one(cur, f"""INSERT INTO citydb.surface_geometry (gmlid, parent_id, root_id, is_solid, is_composite,
                               is_triangulated, is_xlink, is_reverse, {col}, cityobject_id)
                             VALUES (%s, %s, %s, 0, 0, 0, 0, 0, {geom}, %s) RETURNING id""",
                    (f"{root_gmlid}_{suffix}", root, root, wkt, cityobject))
        cur.execute("INSERT INTO citydb.textureparam (surface_geometry_id, is_texture_parametrization, surface_data_id) "
                    "VALUES (%s, 0, %s)", (sid, mat))
    return root


def to_world(arch: dict, z0: float, pts: np.ndarray) -> np.ndarray:
    """Prototype coordinates (x across, y along, z up) -> EPSG:32632 for one arch (rotation as its matrix)."""
    t = math.radians(90.0 - arch["azimuth"])
    c, s = math.cos(t), math.sin(t)
    pts = np.asarray(pts, float)
    return np.column_stack([arch["x"] + c * pts[:, 0] - s * pts[:, 1], arch["y"] + s * pts[:, 0] + c * pts[:, 1],
                            z0 + pts[:, 2]])


def envelope_wkt(P: np.ndarray) -> str:
    (x0, y0, z0), (x1, y1, z1) = P.min(axis=0), P.max(axis=0)
    return (f"POLYGON Z(({x0} {y0} {z0},{x1} {y0} {z0},{x1} {y1} {z1},{x0} {y1} {z1},{x0} {y0} {z0}))")


DYNAMIZERS = ("DYN_noi_light", "DYN_noi_installed_tube", "DYN_noi_installed_frame")


def regular_ts(cur, gmlid: str, name: str, begin: datetime, end: datetime, values: list[int], unit: str,
               source: str) -> int:
    ts = new_cityobject(cur, OC_REGULAR_TS, gmlid, name, LINEAGE_SCHED)
    cur.execute("""INSERT INTO citydb.ng3_time_series
                     (id, objectclass_id, acquisition_method, acquisition_method_codespace, interpolation_type,
                      source, period_begin, period_end, time_interval, time_interval_unit, values_list, values_list_uom)
                   VALUES (%s, %s, 'estimation', %s, 'constantInSucceedingInterval', %s, %s, %s, 1, %s, %s, '1')""",
                (ts, OC_REGULAR_TS, W.CODELISTS + "AcquisitionMethodValue.xml", source, begin, end, unit,
                 " ".join(str(v) for v in values)))
    return ts


def load_schedules(cur, sch: dict) -> None:
    """ScheduleLibrary SL_luci_artista with the installation (daily) and lighting (hourly) schedules of Noi."""
    lib = new_cityobject(cur, OC_SCHED_LIBRARY, LIBRARY, "Luci d'Artista schedules", LINEAGE_SCHED,
                         "Schedules of the Luci d'Artista works in the database: Noi (Via Garibaldi) is installed "
                         "every year from 20 Nov to 10 Feb and lit at night while installed")
    cur.execute("INSERT INTO citydb.ng3_library (id, objectclass_id, type, author, source) VALUES (%s, %s, %s, %s, %s)",
                (lib, OC_SCHED_LIBRARY, "schedules", "CIM wizard",
                 "user scenario of 2 Dec 2026; night from the EPW daylight illuminance of " + STATION))
    begin_day = datetime(YEAR, 1, 1, tzinfo=TZ)
    for gid, code, name, desc, begin, end, values, unit, source in (
            (SCH_INSTALL, "noi/installation", "Noi installation (1 = installed)",
             "1 every day from 20 November to 10 February (the arches hang over Via Garibaldi), else 0",
             begin_day, datetime(YEAR + 1, 1, 1, tzinfo=TZ), sch["install"], "day",
             "user scenario: installed every year from 20 Nov to 10 Feb; days in Europe/Rome"),
            (SCH_LIGHT, "noi/lighting", "Noi lighting (1 = lit)",
             f"1 every hour the arches are installed and it is night (daylight illuminance of {STATION} below "
             f"{S.lights.DAY_LUX:g} lx), else 0",
             sch["begin"], sch["begin"] + timedelta(hours=len(sch["light"])), sch["light"], "hour",
             f"user scenario (lit at night while installed); night = WD_{STATION}_daylightIlluminance < "
             f"{S.lights.DAY_LUX:g} lx; hours in local standard time (UTC+1), as the EPW")):
        ts = regular_ts(cur, gid.replace("SCH_", "TS_") + f"_{YEAR}", f"{name}, {YEAR}", begin, end, values, unit, source)
        sid = new_cityobject(cur, OC_ATOMIC_SCHED, gid, name, LINEAGE_SCHED, desc)
        cur.execute("""INSERT INTO citydb.ng3_schedule
                         (id, objectclass_id, library_code, library_code_codespace, type, type_codespace,
                          start_time, time_interval, time_interval_unit, time_series_id, library_id)
                       VALUES (%s, %s, %s, %s, 'typicalYear', %s, %s, 1, 'year', %s, %s)""",
                    (sid, OC_ATOMIC_SCHED, code, LIBRARY, W.CODELISTS + "ScheduleTypeValue.xml", dtime(0), ts, lib))


def dynamizer(cur, gmlid: str, name: str, desc: str, material: str, attr: str, frames, values: dict[str, str],
              uom: str, strings: list[tuple[str, str]], integers: list[tuple[str, int]]) -> None:
    ts_gmlid = gmlid.replace("DYN_", "TS_") + f"_{YEAR}"
    ts = new_cityobject(cur, OC_ATOMIC_TS, ts_gmlid, f"{name} ({YEAR}, repeats yearly)", LINEAGE_DYN)
    cur.execute("INSERT INTO citydb.dym_timeseries (id, objectclass_id) VALUES (%s, %s)", (ts, OC_ATOMIC_TS))
    cur.execute("INSERT INTO citydb.dym_atomictimeseries (id, dynamicdatatvp) VALUES (%s, %s)",
                (ts, tvp_xml(ts_gmlid, frames, values, uom)))
    dyn = new_cityobject(cur, OC_DYNAMIZER, gmlid, name, LINEAGE_DYN, desc)
    cur.execute("""INSERT INTO citydb.dym_dynamizer (id, attributeref, cityobject_dynamizers_id, dynamicdata_id, starttime, endtime)
                   VALUES (%s, %s, NULL, %s, %s, %s)""",
                (dyn, f"//app:X3DMaterial[@gml:id='{material}']/app:{attr}", ts, frames[0][0], frames[-1][0]))
    for k, v in [("interpolation", "ConstSucc (each value holds until the next point)"), ("cycle", "P1Y"),
                 ("targetMaterial", material), ("scheduleLibrary", LIBRARY), ("artwork", "Noi (Luigi Stoisa, 1998)"),
                 ("run", RUN), ("source", "schedule"),
                 ("sourceDetail", "cim-database/public_lighting/luci_artista/load_noi.py")] + strings:
        W.add_genattr(cur, dyn, k, string=v)
    for k, v in integers:
        W.add_genattr(cur, dyn, k, integer=int(v))


def load(cur, a) -> list[dict]:
    t0 = time.time()
    axis = axis_line()
    print(f"Via Garibaldi axis: {axis.length:.0f} m")
    fp = facades(cur, axis)
    arches = place_arches(cur, axis, fp, a.count, a.start, a.end)
    z = S.ground_heights(cur, arches)
    for i, ar in enumerate(arches):
        ar["z"] = z[i]
    gaps = np.diff([ar["s"] for ar in arches])
    print(f"{len(arches)} arches, s {arches[0]['s']:.0f}..{arches[-1]['s']:.0f} m, spacing {gaps.min():.0f}-{gaps.max():.0f} m "
          f"(mean {gaps.mean():.0f}); street {min(x['width'] for x in arches):.1f}-{max(x['width'] for x in arches):.1f} m "
          f"wide; ground z {min(z.values()):.2f}..{max(z.values()):.2f}  [{time.time() - t0:.1f} s]")

    app = W.one(cur, "INSERT INTO citydb.appearance (gmlid, name, description) VALUES (%s, %s, %s) RETURNING id",
                (APPEARANCE, "Noi (Luci d'Artista) materials",
                 "Red tube and steel frame of the Noi arches in Via Garibaldi; Dynamizers of lineage "
                 f"{LINEAGE_DYN} change their emissiveColor and transparency"))
    mat_tube = S.upsert_material(cur, app, MAT_TUBE, "Noi red fluorescent tube (emissive while lit: DYN_noi_light; "
                                 "transparent while not installed: DYN_noi_installed_tube)", TUBE_RGB)
    mat_frame = S.upsert_material(cur, app, MAT_FRAME, "Noi steel frame and suspension cables (transparent while not "
                                  "installed: DYN_noi_installed_frame)", FRAME_RGB)
    tubes, frames_ = G.tube_polygons(), G.frame_polygons()
    root = insert_surfaces(cur, PROTO, [(f"t{k}", q, mat_tube) for k, q in enumerate(tubes)] +
                           [(f"f{k}", q, mat_frame) for k, q in enumerate(frames_)], implicit=True)
    proto = W.one(cur, "INSERT INTO citydb.implicit_geometry (gmlid, relative_brep_id) VALUES (%s, %s) RETURNING id", (PROTO, root))
    tube_len = sum(float(np.sum(np.hypot(*np.diff(np.vstack([p, p[:1]]), axis=0).T))) for p in (G.outline(-1), G.outline(1)))
    proto_pts = np.array([v for q in tubes + frames_ for v in q])
    print(f"prototype {PROTO}: {len(tubes)} tube + {len(frames_)} frame quads, {tube_len:.1f} m of tube per arch")

    for ar in arches:
        wires = G.wire_polygons(ar["width"])
        wire_world = [to_world(ar, ar["z"], np.array(q)) for q in wires]
        allp = np.vstack([to_world(ar, ar["z"], proto_pts)] + wire_world)
        co = new_cityobject(cur, OC_FURNITURE, ar["gmlid"], f"Noi (Luigi Stoisa), arch {ar['index']} of {len(arches)}",
                            LINEAGE, "Luci d'Artista: a man and a woman in red fluorescent tube, heads together over "
                                     "Via Garibaldi", envelope_wkt(allp))
        brep = insert_surfaces(cur, f"{ar['gmlid']}_cables",
                               [(f"c{k}", [tuple(np.round(v, 3)) for v in q], mat_frame) for k, q in enumerate(wire_world)],
                               implicit=False, cityobject=co)
        cur.execute("""INSERT INTO citydb.city_furniture (id, objectclass_id, class, function, usage, lod2_brep_id,
                         lod2_implicit_rep_id, lod2_implicit_ref_point, lod2_implicit_transformation)
                       VALUES (%s, %s, 'festive lighting', 'light art installation', 'Luci d''Artista', %s, %s,
                               ST_SetSRID(ST_MakePoint(%s, %s, %s), 32632), %s)""",
                    (co, OC_FURNITURE, brep, proto, ar["x"], ar["y"], ar["z"], S.rotation(ar["azimuth"])))
        ar["id"] = co
        for name, v in (("artwork", "Noi"), ("artist", "Luigi Stoisa"), ("event", "Luci d'Artista 2026-2027 (29th edition)"),
                        ("installed_period", "every year from 20 Nov to 10 Feb"),
                        ("installation_schedule", SCH_INSTALL), ("lighting_schedule", SCH_LIGHT),
                        ("light_source", "red fluorescent tube"), ("light_colour", "red"),
                        ("figures", "a man (north-east side) and a woman (south-west side), heads interpenetrating"),
                        ("street", "Via Giuseppe Garibaldi"), ("dynamizer", ", ".join(DYNAMIZERS)),
                        ("estimated", "position,toe_height_m,head_height_m,figure_outline,frame,cables"),
                        ("source", SOURCES)):
            W.add_genattr(cur, co, name, string=v)
        for name, v in (("artwork_year", 1998), ("arch_index", ar["index"]), ("arch_count", len(arches))):
            W.add_genattr(cur, co, name, integer=v)
        for name, v in (("span_m", G.SPAN), ("toe_height_m", G.FOOT_Z), ("head_height_m", G.APEX_Z),
                        ("tube_length_m", round(tube_len, 1)), ("street_width_m", ar["width"]),
                        ("distance_from_piazza_castello_m", ar["s"])):
            W.add_genattr(cur, co, name, real=float(v))
    print(f"{len(arches)} frn:CityFurniture with cables  [{time.time() - t0:.1f} s]")

    sch = schedules(cur)
    load_schedules(cur, sch)
    n_arch = len(arches)
    light = frames_of(sch["hours"], sch["light"], timedelta(hours=1), {1: "on", 0: "off"})
    on_h = sum(sch["light"])
    dynamizer(cur, "DYN_noi_light", f"Noi red light ({n_arch} arches, Via Garibaldi)",
              "The red tubes of Noi are lit while SCH_noi_lighting is 1: installed (20 Nov - 10 Feb) and night",
              MAT_TUBE, "emissiveColor", light,
              {"on": " ".join(f"{c:.4f}" for c in LIGHT_ON), "off": " ".join(f"{c:.4f}" for c in LIGHT_OFF)},
              "X3D colour (app:Color): red green blue, 0..1",
              [("observationProperty", "noi_light"), ("uom", "X3D RGB 0..1"), ("states", "on=#ff2a14 (lit red); off=#000000"),
               ("schedule", SCH_LIGHT), ("weatherStation", STATION),
               ("weatherData", f"WD_{STATION}_daylightIlluminance"),
               ("rule", f"on while installed (20 Nov - 10 Feb) and the daylight illuminance is below "
                        f"{S.lights.DAY_LUX:g} lx (hourly, UTC+1)")],
              [("archCount", n_arch), ("hoursOnPerYear", on_h)])
    days = [datetime(d.year, d.month, d.day, tzinfo=TZ) for d in sch["days"]]
    inst = frames_of(days, sch["install"], timedelta(days=1), {1: "installed", 0: "not installed"})
    for mat, part in ((MAT_TUBE, "tube"), (MAT_FRAME, "frame")):
        dynamizer(cur, f"DYN_noi_installed_{part}", f"Noi installed: {part} ({n_arch} arches, Via Garibaldi)",
                  f"The {part} of Noi is there (transparency 0) while SCH_noi_installation is 1, 20 Nov - 10 Feb; "
                  "else fully transparent (1): not installed",
                  mat, "transparency", inst, {"installed": "0.0000", "not installed": "1.0000"},
                  "X3D transparency 0..1 (1 = not there)",
                  [("observationProperty", "noi_installed"), ("uom", "X3D transparency 0..1"),
                   ("states", "installed=0 (there); not installed=1 (fully transparent)"),
                   ("schedule", SCH_INSTALL), ("rule", "installed every year from 20 Nov to 10 Feb")],
                  [("archCount", n_arch), ("daysInstalledPerYear", sum(sch["install"]))])
    print(f"schedules: {SCH_INSTALL} installed {sum(sch['install'])} days, {SCH_LIGHT} lit {on_h} h a year; "
          f"Dynamizers: DYN_noi_light {len(light)} points, DYN_noi_installed_tube/frame {len(inst)} points  "
          f"[{time.time() - t0:.1f} s]")
    return arches


def remove(cur) -> None:
    for lineage, classes in ((LINEAGE_DYN, (OC_DYNAMIZER, OC_ATOMIC_TS)),
                             (LINEAGE_SCHED, (OC_ATOMIC_SCHED, OC_REGULAR_TS, OC_SCHED_LIBRARY)),
                             (LINEAGE, (OC_FURNITURE,))):
        n = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        for oc in classes:
            cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (lineage, oc))
        if W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,)):
            raise SystemExit(f"objects of lineage {lineage} could not be deleted")
        print(f"removed {n} objects of lineage {lineage}")
    cur.execute("SELECT id, relative_brep_id FROM citydb.implicit_geometry WHERE gmlid = %s", (PROTO,))
    protos = cur.fetchall()
    if protos:
        roots = [p[1] for p in protos]
        cur.execute("DELETE FROM citydb.implicit_geometry WHERE id = ANY(%s)", ([p[0] for p in protos],))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE root_id = ANY(%s) AND id <> root_id", (roots,))
        cur.execute("DELETE FROM citydb.surface_geometry WHERE id = ANY(%s)", (roots,))
    cur.execute("""DELETE FROM citydb.appear_to_surface_data a USING citydb.surface_data sd
                   WHERE sd.id = a.surface_data_id AND sd.gmlid IN (%s, %s)""", (MAT_TUBE, MAT_FRAME))
    cur.execute("DELETE FROM citydb.surface_data WHERE gmlid IN (%s, %s)", (MAT_TUBE, MAT_FRAME))
    cur.execute("DELETE FROM citydb.appearance WHERE gmlid = %s AND cityobject_id IS NULL", (APPEARANCE,))
    print(f"removed {len(protos)} prototype, 2 materials, the appearance")


def counts(cur) -> dict[str, int]:
    return {t: W.one(cur, f"SELECT count(*) FROM citydb.{t}") for t in (
        "cityobject", "city_furniture", "implicit_geometry", "surface_geometry", "textureparam", "surface_data",
        "appearance", "appear_to_surface_data", "dym_dynamizer", "dym_timeseries", "dym_atomictimeseries",
        "ng3_library", "ng3_schedule", "ng3_time_series", "cityobject_genericattrib")}


def check(cur) -> None:
    cur.execute("""SELECT c.gmlid, ST_Z(f.lod2_implicit_ref_point), ig.gmlid,
                          (SELECT count(*) FROM citydb.surface_geometry s WHERE s.root_id = f.lod2_brep_id AND s.geometry IS NOT NULL),
                          (SELECT count(*) FROM citydb.surface_geometry s JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id
                            WHERE s.root_id = f.lod2_brep_id)
                   FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = %s
                   JOIN citydb.implicit_geometry ig ON ig.id = f.lod2_implicit_rep_id ORDER BY c.gmlid""", (LINEAGE,))
    rows = cur.fetchall()
    bad = [r[0] for r in rows if r[2] != PROTO or not r[3] or r[3] != r[4]]
    print(f"check: {len(rows)} arches on {PROTO}, cable polygons {sum(r[3] for r in rows)} (all with a material: "
          f"{not bad}), ground z {min(r[1] for r in rows):.2f}..{max(r[1] for r in rows):.2f}")
    cur.execute("""SELECT sd.gmlid, count(*) FROM citydb.implicit_geometry ig
                   JOIN citydb.surface_geometry s ON s.root_id = ig.relative_brep_id AND s.implicit_geometry IS NOT NULL
                   JOIN citydb.textureparam tp ON tp.surface_geometry_id = s.id JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id
                   WHERE ig.gmlid = %s GROUP BY 1 ORDER BY 1""", (PROTO,))
    print("check: prototype polygons " + ", ".join(f"{g} {n}" for g, n in cur.fetchall()))
    cur.execute("""SELECT c.gmlid, s.type, t.time_interval_unit, array_length(string_to_array(t.values_list, ' '), 1),
                          (SELECT count(*) FROM unnest(string_to_array(t.values_list, ' ')) v WHERE v = '1')
                   FROM citydb.ng3_schedule s JOIN citydb.cityobject c ON c.id = s.id AND c.lineage = %s
                   JOIN citydb.ng3_time_series t ON t.id = s.time_series_id
                   JOIN citydb.ng3_library l ON l.id = s.library_id ORDER BY 1""", (LINEAGE_SCHED,))
    sched = cur.fetchall()
    print("check: schedules " + "; ".join(f"{g} ({ty}) {n} {u}s, {ones} at 1" for g, ty, u, n, ones in sched))
    cur.execute("""SELECT c.gmlid, d.attributeref FROM citydb.dym_dynamizer d JOIN citydb.cityobject c ON c.id = d.id
                   WHERE c.lineage = %s ORDER BY 1""", (LINEAGE_DYN,))
    dyns = cur.fetchall()
    print("check: Dynamizers " + "; ".join(f"{g} -> {r}" for g, r in dyns))
    if len(sched) != 2 or sorted(g for g, _ in dyns) != sorted(DYNAMIZERS):
        raise SystemExit("check failed: schedules or Dynamizers missing")
    if bad or len(rows) == 0:
        raise SystemExit(f"check failed: {bad or 'no arches'}")


def write_geojson(arches: list[dict]) -> None:
    tr = Transformer.from_crs(32632, 4326, always_xy=True)
    feats = []
    for ar in arches:
        lon, lat = tr.transform(ar["x"], ar["y"])
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 7), round(lat, 7)]},
                      "properties": {k: ar[k] for k in ("gmlid", "index", "s", "width", "azimuth", "x", "y", "z")}})
    ARCHES_FILE.parent.mkdir(exist_ok=True)
    ARCHES_FILE.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, indent=1))
    print(f"wrote {ARCHES_FILE}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--count", type=int, default=COUNT, help="number of arches (default 15)")
    ap.add_argument("--start", type=float, default=25.0, help="first arch, m from Piazza Castello along the axis")
    ap.add_argument("--end", type=float, default=25.0, help="last arch, m before the end of the street (Piazza Statuto)")
    ap.add_argument("--replace", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--test-remove", action="store_true")
    a = ap.parse_args()
    if a.test_remove and a.commit:
        ap.error("--test-remove is for dry runs")
    conn = psycopg2.connect(host=a.host, port=a.port, dbname="citydb", user="cim_wizard_user", password=W.password(),
                            application_name="load_noi")
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            before = counts(cur)
            existing = W.one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = ANY(%s)",
                             ([LINEAGE, LINEAGE_DYN, LINEAGE_SCHED],))
            existing += W.one(cur, "SELECT count(*) FROM citydb.implicit_geometry WHERE gmlid = %s", (PROTO,))
            arches = None
            if a.revert or (existing and a.replace):
                remove(cur)
            elif existing:
                raise SystemExit(f"{existing} objects of a previous load exist: use --replace or --revert")
            if not a.revert:
                arches = load(cur, a)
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
            if arches:
                write_geojson(arches)
        else:
            conn.rollback()
            print("dry run: rolled back (use --commit to keep it)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
