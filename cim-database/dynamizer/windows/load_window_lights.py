"""Put the Torino weather file (EPW) and EUReCA's schedules in the live 3DCityDB, and give the windows of
every building a light colour that changes with the time of day: light blue by day, yellow at night
while the lights are on, dark blue once they are off. The states come from lights.py.

Model in the live 3DCityDB 4.4.0 (65432), CityGML 2.0 + Energy ADE 3.0 + Dynamizer ADE 1.0:

  nrg3:WeatherStation WS_Torino_Caselle_160590                      (lineage weather_torino_epw)
    nrg3:weatherData WD_..._airTemperature, humidity, globalSolarIrradiance, ... (10)
      timeDependentValues -> nrg3:RegularTimeSeries, 8760 hourly values of the EPW

  nrg3:ScheduleLibrary SL_eureca                                     (lineage eureca_schedules)
    nrg3:CompositeSchedule SCH_eureca_<use>_<lighting|occupancy>_week
      scheduleComponent weekDay x5, saturday x1, sunday x1
        -> nrg3:AtomicSchedule SCH_eureca_<use>_<q>_<day type> -> RegularTimeSeries, 24 hourly values

  bldg:Building b_<n>   gen:stringAttribute window_light_class = residential_g3
    bldg:Window ... polygon -> app:X3DMaterial mat_window_residential_g3  (global appearance window_lights,
                                                                            diffuseColor = day colour)
                                     ^
  dym:Dynamizer DYN_window_light_residential_g3                     (lineage dyn_window_lights_torino)
    attributeRef  //app:X3DMaterial[@gml:id='mat_window_residential_g3']/app:diffuseColor
    dynamicData -> dym:AtomicTimeseries: TimeseriesML TVP, one point where the state changes,
                   interpolation ConstSucc (a colour holds until the next point), state in the comment;
                   one year, cycle P1Y; gen attributes weatherStation and schedule name its inputs.

So one Dynamizer per light class (3 uses x 4 groups = 12), not per window: all windows of a class share
the class material. Nothing else changes: walls, roofs and the window geometry stay as they are.

Run from the repo root in the webgis env. The password comes from PGPASSWORD, else from
citydb_gateway/.env (CITYDB_PASSWORD). The EPW is downloaded once to windows/weather/.
  python cim-database/dynamizer/windows/load_window_lights.py                    # dry run (rolls back)
  python cim-database/dynamizer/windows/load_window_lights.py --commit           # first load
  python cim-database/dynamizer/windows/load_window_lights.py --replace --commit # after a change
  python cim-database/dynamizer/windows/load_window_lights.py --revert --commit  # remove all of it
  ... --classes-json out.json   also writes {class: [building numbers]} for the web viewer
"""
from __future__ import annotations

import argparse
import io
import json
import os
import statistics
import sys
import time
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lights as L  # noqa: E402

REPO = Path(__file__).resolve().parents[3]

OC_WEATHER_STATION, OC_WEATHER_DATA, OC_REGULAR_TS = 11130, 11043, 11021
OC_ATOMIC_SCHED, OC_COMPOSITE_SCHED, OC_SCHED_COMPONENT, OC_SCHED_LIBRARY = 11031, 11033, 11034, 11143
OC_DYNAMIZER, OC_ATOMIC_TS, OC_X3DMATERIAL, OC_WINDOW = 12000, 12003, 53, 38
GENATTR_STRING, GENATTR_INTEGER, GENATTR_REAL = 1, 2, 3

LINEAGE_WEATHER = "weather_torino_epw"
LINEAGE_SCHED = "eureca_schedules"
LINEAGE_DYN = "dyn_window_lights_torino"
APPEARANCE = "window_lights"
ATTR = "window_light_class"
RUN = "window_lights_torino_v1"
REASON = f"window light class + Dynamizer from EPW and EUReCA schedules ({RUN})"
CODELISTS = "cim-database/CityGml_ADE_SChema/codelists/"
SCHEDULE_CODESPACE = "EUReCA Schedules_total.xlsx"
QUANTITIES = {"Lighting": "lighting", "Occupancy (Total)": "occupancy"}
# a reference week (Monday 5 to Sunday 11 January) for the typical-day series of the schedules
REF_DAY = {"weekDay": 5, "saturday": 10, "sunday": 11}
INSTANT = {"airTemperature", "humidity", "windSpeed", "windDirection", "cloudiness"}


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


def add_genattr(cur, co_id: int, name: str, *, string=None, integer=None, real=None):
    dtype = GENATTR_INTEGER if integer is not None else GENATTR_REAL if real is not None else GENATTR_STRING
    cur.execute(
        """WITH n AS (SELECT nextval('citydb.cityobject_genericatt_seq') AS id)
           INSERT INTO citydb.cityobject_genericattrib
             (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, intval, realval, cityobject_id)
           SELECT n.id, NULL, n.id, %s, %s, %s, %s, %s, %s FROM n""",
        (name, dtype, string, integer, real, co_id))


def new_cityobject(cur, oc: int, gmlid: str, name: str | None, lineage: str, description: str | None = None,
                   envelope_wkt: str | None = None) -> int:
    return one(cur,
               """INSERT INTO citydb.cityobject
                    (objectclass_id, gmlid, name, description, envelope, creation_date, last_modification_date,
                     updating_person, reason_for_update, lineage)
                  VALUES (%s, %s, %s, %s, ST_GeomFromText(%s, 32632), now(), now(), current_user, %s, %s)
                  RETURNING id""",
               (oc, gmlid, name, description, envelope_wkt, REASON, lineage))


def regular_ts(cur, gmlid: str, name: str, lineage: str, *, begin: datetime, end: datetime, values: list[float],
               uom: str, interpolation: str, acquisition: str, source: str) -> int:
    ts = new_cityobject(cur, OC_REGULAR_TS, gmlid, name, lineage)
    text = " ".join(f"{v:g}" for v in values)
    cur.execute("""INSERT INTO citydb.ng3_time_series
                     (id, objectclass_id, acquisition_method, acquisition_method_codespace, interpolation_type,
                      source, period_begin, period_end, time_interval, time_interval_unit, values_list,
                      values_list_uom)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, 'hour', %s, %s)""",
                (ts, OC_REGULAR_TS, acquisition, CODELISTS + "AcquisitionMethodValue.xml", interpolation,
                 source, begin, end, text, uom))
    return ts


# ---------------------------------------------------------------------------- weather
def load_weather(cur, epw: L.Epw, year: int) -> str:
    """WeatherStation + one WeatherData (RegularTimeSeries of 8760 values) per EPW quantity."""
    station = f"WS_{epw.city.split('.')[0].replace('-', '_')}_{epw.wmo}"
    cur.execute("""SELECT ST_X(p), ST_Y(p) FROM (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 32632) p) q""",
                (epw.lon, epw.lat))
    x, y = cur.fetchone()
    z = epw.elevation
    env = (f"POLYGON Z(({x - 1} {y - 1} {z}, {x + 1} {y - 1} {z}, {x + 1} {y + 1} {z}, {x - 1} {y + 1} {z}, "
           f"{x - 1} {y - 1} {z}))")
    point = f"POINT Z({x} {y} {z})"
    title = f"{epw.city.replace('.', ' ')} (WMO {epw.wmo})"
    period = next((c for c in epw.comments if "Period of Record" in c), "")
    sid = new_cityobject(cur, OC_WEATHER_STATION, station, title, LINEAGE_WEATHER,
                         f"Typical year (TMYx) from the EPW {epw.path.name}; {period}", env)
    # nrg3:weatherData is an Energy ADE property of the city object: its row lives in ng3_cityobject
    cur.execute("INSERT INTO citydb.ng3_cityobject (id) VALUES (%s)", (sid,))
    for name, value in (("epwFile", epw.path.name), ("epwSource", L.EPW_ZIP_URL if epw.path.name == L.EPW_NAME else ""),
                        ("wmo", epw.wmo), ("dataSource", epw.source), ("periodOfRecord", period[:3990]),
                        ("timeZone", f"UTC{epw.tz:+g} (EPW local standard time, no summer time)"),
                        ("yearMappedTo", str(year)), ("run", RUN)):
        if value:
            add_genattr(cur, sid, name, string=value)
    for name, value in (("latitude", epw.lat), ("longitude", epw.lon), ("elevation_m", epw.elevation)):
        add_genattr(cur, sid, name, real=value)

    start = L.year_start(epw, year)
    for col, wtype, uom, desc in L.EPW_FIELDS:
        values = epw.series("direct_horiz" if col is None else
                            "total_sky_cover_okta" if wtype == "cloudiness" else L.EPW_COLUMN_NAMES[col])
        # EPW: radiation and illuminance are totals over the hour before the time stamp; the other
        # values are read at the time stamp (the end of each hour).
        if wtype in INSTANT:
            begin, interp = start + timedelta(hours=1), "continuous"
        else:
            begin, interp = start, "averageInSucceedingInterval"
        source = (f"EPW {epw.path.name}, {desc}" + (f" (column {col + 1})" if col is not None else "") +
                  f"; hourly, local standard time UTC{epw.tz:+g}; typical year placed in {year}")
        ts = regular_ts(cur, f"TS_{station}_{wtype}", f"{desc}, {title}", LINEAGE_WEATHER,
                        begin=begin, end=begin + timedelta(hours=8760), values=values, uom=uom,
                        interpolation=interp, acquisition="measurement", source=source)
        wd = new_cityobject(cur, OC_WEATHER_DATA, f"WD_{station}_{wtype}", f"{desc}, {title}", LINEAGE_WEATHER)
        cur.execute("""INSERT INTO citydb.ng3_weather_data
                         (id, type, type_codespace, value_type, value_type_codespace, yearly_value, yearly_value_uom,
                          time_series_id, cityobject_id, position)
                       VALUES (%s, %s, %s, 'average', %s, %s, %s, %s, %s, ST_GeomFromText(%s, 32632))""",
                    (wd, wtype, CODELISTS + "WeatherDataTypeValue.xml", CODELISTS + "WeatherValueTypeValue.xml",
                     round(statistics.fmean(values), 3), uom, ts, sid, point))
    print(f"weather: {station} with {len(L.EPW_FIELDS)} WeatherData x 8760 hours ({epw.path.name})")
    return station


# ---------------------------------------------------------------------------- schedules
def load_schedules(cur, sched, year: int) -> dict[str, str]:
    """ScheduleLibrary with EUReCA's lighting and occupancy profiles; returns {use: lighting week gmlid}."""
    lib = new_cityobject(cur, OC_SCHED_LIBRARY, "SL_eureca", "EUReCA schedules", LINEAGE_SCHED,
                         "Hourly profiles of EUReCA's Schedules_total.xlsx (sheets "
                         + ", ".join(sorted(set(L.USES.values()))) + "), one typical day per day type, "
                         "repeated as a week starting on Monday; values in local clock time")
    cur.execute("INSERT INTO citydb.ng3_library (id, objectclass_id, type, author, source) VALUES (%s, %s, %s, %s, %s)",
                (lib, OC_SCHED_LIBRARY, "schedules", "EUReCA",
                 "Schedules_total.xlsx, copied to cim-database/dynamizer/windows/eureca_lighting.csv"))
    tz = L.LOCAL_TZ
    weeks, n = {}, 0
    for use in dict.fromkeys(L.USES.values()):
        for q, qs in QUANTITIES.items():
            atomic = {}
            for dt in L.DAY_TYPES:
                gid = f"SCH_eureca_{use}_{qs}_{dt}"
                begin = datetime(year, 1, REF_DAY[dt], tzinfo=tz)
                ts = regular_ts(cur, f"TS_eureca_{use}_{qs}_{dt}", f"EUReCA {use} {qs}, {dt}", LINEAGE_SCHED,
                                begin=begin, end=begin + timedelta(days=1), values=sched[(use, q, dt)],
                                uom="W/m2", interpolation="constantInSucceedingInterval", acquisition="estimation",
                                source=f"EUReCA Schedules_total.xlsx, sheet {use}, column {q}, {dt} rows "
                                       f"(a typical day; the date only fixes the day type)")
                sid = new_cityobject(cur, OC_ATOMIC_SCHED, gid, f"EUReCA {use} {qs}, {dt}", LINEAGE_SCHED)
                cur.execute("""INSERT INTO citydb.ng3_schedule
                                 (id, objectclass_id, library_code, library_code_codespace, type, type_codespace,
                                  start_time, time_interval, time_interval_unit, time_series_id, library_id)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'day', %s, %s)""",
                            (sid, OC_ATOMIC_SCHED, f"{use}/{q}/{dt}", SCHEDULE_CODESPACE, dt,
                             CODELISTS + "ScheduleTypeValue.xml", dtime(0), ts, lib))
                atomic[dt] = sid
                n += 1
            wid = f"SCH_eureca_{use}_{qs}_week"
            week = new_cityobject(cur, OC_COMPOSITE_SCHED, wid, f"EUReCA {use} {qs}, week (Monday to Sunday)",
                                  LINEAGE_SCHED)
            cur.execute("""INSERT INTO citydb.ng3_schedule
                             (id, objectclass_id, library_code, library_code_codespace, type, type_codespace,
                              start_time, time_interval, time_interval_unit, library_id)
                           VALUES (%s, %s, %s, %s, 'typicalWeek', %s, %s, 7, 'day', %s)""",
                        (week, OC_COMPOSITE_SCHED, f"{use}/{q}/week", SCHEDULE_CODESPACE,
                         CODELISTS + "ScheduleTypeValue.xml", dtime(0), lib))
            for k, (dt, reps) in enumerate((("weekDay", 5), ("saturday", 1), ("sunday", 1)), 1):
                comp = new_cityobject(cur, OC_SCHED_COMPONENT, f"{wid}_c{k}", f"{dt} x{reps}", LINEAGE_SCHED)
                cur.execute("""INSERT INTO citydb.ng3_schedule_component
                                 (id, type, type_codespace, repetitions, parent_schedule_id, schedule_id)
                               VALUES (%s, %s, %s, %s, %s, %s)""",
                            (comp, dt, CODELISTS + "ScheduleTypeValue.xml", reps, week, atomic[dt]))
            if qs == "lighting":
                weeks[use] = wid
    print(f"schedules: SL_eureca with {n} day schedules and {len(QUANTITIES) * len(weeks)} week schedules")
    return weeks


# ---------------------------------------------------------------------------- windows
def mat_gmlid(cls: str) -> str:
    return f"mat_window_{cls}"


def rgb_text(rgb) -> str:
    return " ".join(f"{c:.4f}" for c in rgb)


def tvp_xml(ts_gmlid: str, frames) -> str:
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
    for t, state in frames:
        out.append(f'<tsml:point><tsml:TimeValuePair><tsml:time>{t.isoformat()}</tsml:time>'
                   f'<tsml:value>{rgb_text(L.srgb01(state))}</tsml:value>'
                   f'<tsml:comment>{escape(state)}</tsml:comment></tsml:TimeValuePair></tsml:point>')
    out.append("</tsml:TimeseriesTVP>")
    return "".join(out)


def read_buildings(cur) -> list[tuple[int, int, str]]:
    """[(id, building number, class)] of the b_<n> buildings with a function the classes know."""
    cur.execute("""SELECT b.id, substr(c.gmlid, 3)::bigint, b.function
                   FROM citydb.building b JOIN citydb.cityobject c ON c.id = b.id
                   WHERE c.gmlid ~ '^b_[0-9]+$'""")
    out, unknown = [], {}
    for bid, num, function in cur.fetchall():
        use = L.USES.get(function)
        if use is None:
            unknown[function] = unknown.get(function, 0) + 1
            continue
        out.append((bid, num, L.class_id(use, L.group_of(num))))
    if unknown:
        print(f"buildings without a light class (function not mapped): {unknown}")
    return out


def load_windows(cur, epw: L.Epw, sched, year: int, station: str, weeks: dict[str, str]) -> None:
    t0 = time.time()
    app = one(cur, """INSERT INTO citydb.appearance (gmlid, name, description)
                      VALUES (%s, %s, %s) RETURNING id""",
              (APPEARANCE, "window light classes",
               "One X3DMaterial per window light class (EUReCA use x group); the class Dynamizer changes its colour"))
    mats = {}
    for cid, use, g in L.all_classes():
        mats[cid] = one(cur, """INSERT INTO citydb.surface_data
                                  (gmlid, name, is_front, objectclass_id, x3d_ambient_intensity, x3d_specular_color,
                                   x3d_diffuse_color, x3d_emissive_color, x3d_is_smooth)
                                VALUES (%s, %s, 1, %s, 0.4, '0.0 0.0 0.0', %s, '0.0 0.0 0.0', 0) RETURNING id""",
                        (mat_gmlid(cid), f"windows of {L.USE_LABELS[use]}, group {g + 1} (day colour; changed over "
                                         f"the day by DYN_window_light_{cid})", OC_X3DMATERIAL,
                         rgb_text(L.srgb01("day"))))
        cur.execute("INSERT INTO citydb.appear_to_surface_data (surface_data_id, appearance_id) VALUES (%s, %s)",
                    (mats[cid], app))

    blds = read_buildings(cur)
    cur.execute("CREATE TEMP TABLE tmp_win_cls (id bigint PRIMARY KEY, num bigint, cls text, mat bigint) ON COMMIT DROP")
    cur.copy_expert("COPY tmp_win_cls FROM STDIN",
                    io.StringIO("".join(f"{b}\t{n}\t{c}\t{mats[c]}\n" for b, n, c in blds)))
    cur.execute("ANALYZE tmp_win_cls")
    cur.execute("DELETE FROM citydb.cityobject_genericattrib g USING tmp_win_cls t "
                "WHERE g.cityobject_id = t.id AND g.attrname = %s", (ATTR,))
    cur.execute("""INSERT INTO citydb.cityobject_genericattrib
                     (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, cityobject_id)
                   SELECT x.gid, NULL, x.gid, %s, %s, x.cls, x.id
                   FROM (SELECT nextval('citydb.cityobject_genericatt_seq') AS gid, id, cls FROM tmp_win_cls) x""",
                (ATTR, GENATTR_STRING))
    print(f"buildings: {cur.rowcount} {ATTR} attributes  [{time.time() - t0:.1f} s]")

    cur.execute("""INSERT INTO citydb.textureparam (surface_geometry_id, is_texture_parametrization, surface_data_id)
                   SELECT sg.id, 0, t.mat
                   FROM citydb.opening o
                   JOIN citydb.opening_to_them_surface ots ON ots.opening_id = o.id
                   JOIN citydb.thematic_surface ts ON ts.id = ots.thematic_surface_id
                   JOIN tmp_win_cls t ON t.id = ts.building_id
                   JOIN citydb.surface_geometry sg ON sg.root_id = o.lod3_multi_surface_id AND sg.geometry IS NOT NULL
                   WHERE o.objectclass_id = %s""", (OC_WINDOW,))
    print(f"windows: {cur.rowcount} window polygons -> their class material  [{time.time() - t0:.1f} s]")
    cur.execute("""SELECT m.cls, (SELECT count(*) FROM tmp_win_cls t WHERE t.cls = m.cls),
                          (SELECT count(*) FROM citydb.textureparam tp WHERE tp.surface_data_id = m.mat)
                   FROM (SELECT DISTINCT cls, mat FROM tmp_win_cls) m""")
    counts = {c: (b, w) for c, b, w in cur.fetchall()}

    start = L.year_start(epw, year)
    for cid, use, g in L.all_classes():
        frames = L.keyframes(L.hourly_states(epw, sched, year, use, g))
        ts_gmlid = f"TS_window_light_{cid}_{year}"
        ts = new_cityobject(cur, OC_ATOMIC_TS, ts_gmlid, f"window light state of {cid} ({year})", LINEAGE_DYN)
        cur.execute("INSERT INTO citydb.dym_timeseries (id, objectclass_id) VALUES (%s, %s)", (ts, OC_ATOMIC_TS))
        cur.execute("INSERT INTO citydb.dym_atomictimeseries (id, dynamicdatatvp) VALUES (%s, %s)",
                    (ts, tvp_xml(ts_gmlid, frames)))
        n_b, n_w = counts.get(cid, (0, 0))
        dyn = new_cityobject(cur, OC_DYNAMIZER, f"DYN_window_light_{cid}",
                             f"window colour of {L.USE_LABELS[use]}, group {g + 1} ({n_b} buildings)", LINEAGE_DYN,
                             f"Light blue while the EPW daylight illuminance is >= {L.DAY_LUX:g} lx, else yellow while "
                             f"EUReCA's {use} lighting schedule has this group's lights on, else dark blue")
        cur.execute("""INSERT INTO citydb.dym_dynamizer
                         (id, attributeref, cityobject_dynamizers_id, dynamicdata_id, starttime, endtime)
                       VALUES (%s, %s, NULL, %s, %s, %s)""",
                    (dyn, f"//app:X3DMaterial[@gml:id='{mat_gmlid(cid)}']/app:diffuseColor", ts,
                     start, start + timedelta(hours=8760)))
        legend = "; ".join(f"{s}={'#%02x%02x%02x' % L.STATE_RGB[s]} ({L.STATE_LABELS[s]})" for s in L.STATE_RGB)
        for name, value in (("observationProperty", "window_light_state"), ("uom", "X3D RGB 0..1"),
                            ("interpolation", "ConstSucc (each colour holds until the next point)"),
                            ("cycle", "P1Y"), ("colourClass", cid), ("use", use), ("label", L.USE_LABELS[use]),
                            ("group", str(g + 1)), ("targetMaterial", mat_gmlid(cid)), ("states", legend),
                            ("weatherStation", station), ("schedule", weeks[use]), ("run", RUN), ("source", "model"),
                            ("sourceDetail", f"cim-database/dynamizer/windows/lights.py: EPW daylight "
                                             f"(>= {L.DAY_LUX:g} lx) + EUReCA lighting schedule, lights on while "
                                             f"lighting / max >= ({g + 1} - 0.5) / {L.GROUPS}; clock time "
                                             f"Europe/Rome; weekdays exact for {year}")):
            add_genattr(cur, dyn, name, string=value)
        add_genattr(cur, dyn, "buildingCount", integer=n_b)
        add_genattr(cur, dyn, "windowCount", integer=n_w)
    print(f"{len(mats)} materials, {len(mats)} Dynamizers + AtomicTimeseries (lineage {LINEAGE_DYN})  "
          f"[{time.time() - t0:.1f} s]")


# ---------------------------------------------------------------------------- remove / check
def remove(cur) -> None:
    for lineage, classes in ((LINEAGE_DYN, (OC_DYNAMIZER, OC_ATOMIC_TS)),
                             (LINEAGE_SCHED, (OC_SCHED_COMPONENT, OC_COMPOSITE_SCHED, OC_ATOMIC_SCHED,
                                              OC_REGULAR_TS, OC_SCHED_LIBRARY)),
                             (LINEAGE_WEATHER, (OC_WEATHER_DATA, OC_REGULAR_TS, OC_WEATHER_STATION))):
        n = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        for oc in classes:
            cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (lineage, oc))
        left = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s", (lineage,))
        if left:
            raise SystemExit(f"{left} objects of lineage {lineage} could not be deleted")
        print(f"removed {n} objects of lineage {lineage}")
    cur.execute("""DELETE FROM citydb.textureparam tp USING citydb.surface_data sd
                   WHERE sd.id = tp.surface_data_id AND sd.gmlid LIKE 'mat\\_window\\_%%'""")
    tp = cur.rowcount
    cur.execute("""DELETE FROM citydb.appear_to_surface_data a USING citydb.surface_data sd
                   WHERE sd.id = a.surface_data_id AND sd.gmlid LIKE 'mat\\_window\\_%%'""")
    cur.execute("DELETE FROM citydb.surface_data WHERE gmlid LIKE 'mat\\_window\\_%%'")
    mats = cur.rowcount
    cur.execute("DELETE FROM citydb.appearance WHERE gmlid = %s AND cityobject_id IS NULL", (APPEARANCE,))
    cur.execute("DELETE FROM citydb.cityobject_genericattrib WHERE attrname = %s", (ATTR,))
    print(f"removed {tp} window material links, {mats} materials, {cur.rowcount} {ATTR} attributes")


def counts(cur) -> dict[str, int]:
    out = {}
    for t in ("ng3_time_series", "ng3_weather_data", "ng3_schedule", "ng3_schedule_component", "ng3_library",
              "dym_dynamizer", "dym_atomictimeseries", "textureparam", "surface_data", "appearance"):
        out[t] = one(cur, f"SELECT count(*) FROM citydb.{t}")
    out["genattr"] = one(cur, "SELECT count(*) FROM citydb.cityobject_genericattrib WHERE attrname = %s", (ATTR,))
    return out


def check(cur) -> None:
    cur.execute("""
        SELECT a.strval, count(DISTINCT b.id), count(DISTINCT tp.surface_geometry_id),
               bool_and(sd.gmlid = 'mat_window_' || a.strval),
               (SELECT count(*) FROM citydb.dym_dynamizer d JOIN citydb.cityobject dc ON dc.id = d.id
                 WHERE dc.lineage = %s AND d.attributeref LIKE '%%''mat_window_' || a.strval || '''%%')
        FROM citydb.building b
        JOIN citydb.cityobject_genericattrib a ON a.cityobject_id = b.id AND a.attrname = %s
        JOIN citydb.thematic_surface ts ON ts.building_id = b.id
        JOIN citydb.opening_to_them_surface ots ON ots.thematic_surface_id = ts.id
        JOIN citydb.opening o ON o.id = ots.opening_id AND o.objectclass_id = %s
        JOIN citydb.surface_geometry sg ON sg.root_id = o.lod3_multi_surface_id AND sg.geometry IS NOT NULL
        JOIN citydb.textureparam tp ON tp.surface_geometry_id = sg.id
        JOIN citydb.surface_data sd ON sd.id = tp.surface_data_id AND sd.gmlid LIKE 'mat\\_window\\_%%'
        GROUP BY 1 ORDER BY 1""", (LINEAGE_DYN, ATTR, OC_WINDOW))
    rows = cur.fetchall()
    for r in rows:
        print(f"check: {r[0]:15s} {r[1]:6d} buildings {r[2]:8d} windows  material ok={r[3]}  Dynamizers={r[4]}")
    bad = [r for r in rows if not r[3] or r[4] != 1]
    total = one(cur, "SELECT count(*) FROM citydb.opening WHERE objectclass_id = %s", (OC_WINDOW,))
    print(f"check: {sum(r[2] for r in rows)} of {total} windows have a light material; broken chains: {bad or 'none'}")
    if bad:
        raise SystemExit("check failed")
    cur.execute("""SELECT w.type, length(t.values_list) - length(replace(t.values_list, ' ', '')) + 1, w.yearly_value,
                          w.yearly_value_uom
                   FROM citydb.ng3_weather_data w JOIN citydb.ng3_time_series t ON t.id = w.time_series_id
                   JOIN citydb.cityobject c ON c.id = w.id WHERE c.lineage = %s ORDER BY 1""", (LINEAGE_WEATHER,))
    print("check: weather " + ", ".join(f"{t} {n} values (mean {v:g} {u})" for t, n, v, u in cur.fetchall()))


def write_classes_json(cur, path: Path) -> None:
    cur.execute("""SELECT g.strval, substr(c.gmlid, 3)::bigint FROM citydb.cityobject_genericattrib g
                   JOIN citydb.cityobject c ON c.id = g.cityobject_id WHERE g.attrname = %s ORDER BY 1, 2""", (ATTR,))
    out: dict[str, list[int]] = {}
    for cls, num in cur.fetchall():
        out.setdefault(cls, []).append(num)
    path.write_text(json.dumps({"attribute": ATTR, "lineage": LINEAGE_DYN, "classes": out}, separators=(",", ":")))
    print(f"{path}: {sum(len(v) for v in out.values())} buildings in {len(out)} classes")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, default=2026, help="calendar year the Dynamizers carry (cycle P1Y)")
    ap.add_argument("--epw", type=Path, help=f"EPW file (default: {L.EPW_NAME}, downloaded once)")
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--dbname", default="citydb")
    ap.add_argument("--user", default="cim_wizard_user")
    ap.add_argument("--replace", action="store_true", help="remove a previous load first")
    ap.add_argument("--revert", action="store_true", help="remove everything this script loads")
    ap.add_argument("--classes-json", type=Path, help="write {class: [building numbers]} for the viewer")
    ap.add_argument("--commit", action="store_true", help="commit (default: roll back after the checks)")
    ap.add_argument("--test-remove", action="store_true", help="dry run only: load, check, then remove again")
    a = ap.parse_args()
    if a.test_remove and a.commit:
        ap.error("--test-remove is for dry runs")

    conn = psycopg2.connect(host=a.host, port=a.port, dbname=a.dbname, user=a.user, password=password(),
                            application_name="load_window_lights")
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET search_path = citydb, public")
            before = counts(cur)
            existing = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = ANY(%s)",
                           ([LINEAGE_DYN, LINEAGE_SCHED, LINEAGE_WEATHER],))
            if a.revert or (existing and a.replace):
                remove(cur)
            elif existing:
                raise SystemExit(f"{existing} objects of a previous load exist: use --replace or --revert")
            if not a.revert:
                if one(cur, "SELECT count(*) FROM citydb.objectclass WHERE id IN (%s, %s, %s)",
                       (OC_DYNAMIZER, OC_WEATHER_STATION, OC_SCHED_LIBRARY)) != 3:
                    raise SystemExit("Energy ADE or Dynamizer ADE is not registered in this database")
                epw = L.read_epw(L.ensure_epw(a.epw))
                sched = L.read_schedules()
                station = load_weather(cur, epw, a.year)
                weeks = load_schedules(cur, sched, a.year)
                load_windows(cur, epw, sched, a.year, station, weeks)
                check(cur)
                if a.classes_json:
                    write_classes_json(cur, a.classes_json)
                if a.test_remove:  # dry-run check that remove() leaves the database as it was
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
