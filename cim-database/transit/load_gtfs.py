"""Load GTT's static GTFS into the `cim_transit` schema of the live 3DCityDB database (65432).

The whole feed goes in (all 216 lines, 1.4 M stop_times, ~150 MB), as plain relational tables next to `citydb` and
`cim_ts`. The CityGML objects (load_transit_network.py) and the gateway read from here; the realtime archiver of
phase 2 will refer to the same trip, route, stop and vehicle ids.

Tables (cim_transit.gtfs_*, one feed version at a time; gtfs_feed says which):
  gtfs_feed, gtfs_agency, gtfs_routes (+ mode, enters_comune), gtfs_calendar, gtfs_calendar_dates,
  gtfs_shapes (LineString in EPSG:32632 and 4326, length_m), gtfs_trips, gtfs_stops (Point 32632, in_comune,
  stop_city), gtfs_stop_times (arrival_s / departure_s: seconds after the service day's midnight, may pass 86,400),
  gtfs_vehicle_categories, gtfs_vehicles (category ids with the agency suffix, as in the categories file).
The rest of the zip (fares, timetables, trips_booking) is not loaded.

  python cim-database/transit/load_gtfs.py                         # dry run: load, report, roll back
  python cim-database/transit/load_gtfs.py --commit                # first load
  python cim-database/transit/load_gtfs.py --replace --commit      # a newer feed (drops gtfs_* only)
  python cim-database/transit/load_gtfs.py --drop --commit         # remove the gtfs_* tables

Data: GTT S.p.A., non-commercial use only (https://www.gtt.to.it/gtt_gtfs_license.html).
"""
from __future__ import annotations

import argparse
import io
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

import transit_common as C

ZIP = C.DATA / "gtfs_raw/gtt_gtfs.zip"
TABLES = ["gtfs_stop_times", "gtfs_trips", "gtfs_shapes", "gtfs_stops", "gtfs_calendar_dates", "gtfs_calendar",
          "gtfs_routes", "gtfs_agency", "gtfs_vehicles", "gtfs_vehicle_categories", "gtfs_feed"]

DDL = """
CREATE SCHEMA IF NOT EXISTS cim_transit;
COMMENT ON SCHEMA cim_transit IS 'GTT public transport: static GTFS (gtfs_*) and, later, realtime observations';
CREATE TABLE cim_transit.gtfs_feed (feed_version text PRIMARY KEY, publisher text, start_date date, end_date date,
  source_url text, zip_bytes bigint, loaded_at timestamptz NOT NULL DEFAULT now(), licence text);
CREATE TABLE cim_transit.gtfs_agency (agency_id text PRIMARY KEY, agency_name text, agency_url text,
  agency_timezone text, agency_phone text);
CREATE TABLE cim_transit.gtfs_routes (route_id text PRIMARY KEY, agency_id text REFERENCES cim_transit.gtfs_agency,
  short_name text, long_name text, route_desc text, route_type int, mode text, color text, text_color text,
  sort_order int, enters_comune boolean);
CREATE TABLE cim_transit.gtfs_calendar (service_id text PRIMARY KEY, monday boolean, tuesday boolean,
  wednesday boolean, thursday boolean, friday boolean, saturday boolean, sunday boolean, start_date date, end_date date);
CREATE TABLE cim_transit.gtfs_calendar_dates (service_id text, date date, exception_type smallint,
  PRIMARY KEY (service_id, date));
CREATE TABLE cim_transit.gtfs_shapes (shape_id text PRIMARY KEY, n_points int, length_m double precision,
  geom geometry(LineString, 32632), geom_wgs84 geometry(LineString, 4326));
CREATE TABLE cim_transit.gtfs_trips (trip_id text PRIMARY KEY, route_id text REFERENCES cim_transit.gtfs_routes,
  service_id text, direction_id smallint, shape_id text REFERENCES cim_transit.gtfs_shapes, block_id text,
  headsign text, wheelchair_accessible smallint);
CREATE TABLE cim_transit.gtfs_stops (stop_id text PRIMARY KEY, stop_code text, stop_name text, stop_desc text,
  location_type smallint, parent_station text, wheelchair_boarding smallint, stop_city text, in_comune boolean,
  lon double precision, lat double precision, geom geometry(Point, 32632));
CREATE TABLE cim_transit.gtfs_stop_times (trip_id text REFERENCES cim_transit.gtfs_trips ON DELETE CASCADE,
  stop_sequence int, stop_id text REFERENCES cim_transit.gtfs_stops, arrival_s int, departure_s int,
  pickup_type smallint, drop_off_type smallint, timepoint smallint, PRIMARY KEY (trip_id, stop_sequence));
CREATE TABLE cim_transit.gtfs_vehicle_categories (vehicle_category_id text PRIMARY KEY, name text, max_capacity int,
  seating_capacity int, length_m double precision, width_m double precision, vehicle_type_code int);
CREATE TABLE cim_transit.gtfs_vehicles (vehicle_id text PRIMARY KEY, label text, license_plate text,
  vehicle_category_id text REFERENCES cim_transit.gtfs_vehicle_categories, onboard_avm_model text, num_carriages int);
"""
INDEXES = """
CREATE INDEX ON cim_transit.gtfs_stop_times (stop_id);
CREATE INDEX ON cim_transit.gtfs_trips (route_id);
CREATE INDEX ON cim_transit.gtfs_trips (shape_id);
CREATE INDEX ON cim_transit.gtfs_trips (service_id);
CREATE INDEX ON cim_transit.gtfs_stops USING gist (geom);
CREATE INDEX ON cim_transit.gtfs_shapes USING gist (geom);
"""


def read(z: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame:
    with z.open(name) as f:
        return pd.read_csv(f, dtype=str, keep_default_na=False, encoding="utf-8-sig", **kw)


def secs(s: pd.Series) -> pd.Series:
    p = s.str.split(":", expand=True)
    return (pd.to_numeric(p[0], errors="coerce") * 3600 + pd.to_numeric(p[1], errors="coerce") * 60
            + pd.to_numeric(p[2], errors="coerce")).astype("Int64")


def num(s: pd.Series, kind=float):
    v = pd.to_numeric(s.where(s != ""), errors="coerce")
    return v.astype("Int64") if kind is int else v


def ymd(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, format="%Y%m%d").dt.strftime("%Y-%m-%d")


def copy(cur, table: str, df: pd.DataFrame) -> int:
    buf = io.StringIO()
    df.to_csv(buf, sep="\t", header=False, index=False, na_rep="\\N")
    buf.seek(0)
    cur.copy_expert(f"COPY cim_transit.{table} ({', '.join(df.columns)}) FROM STDIN WITH (FORMAT text)", buf)
    return len(df)


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Text columns: no tabs, newlines or backslashes that would break COPY text format; '' -> NULL."""
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = df[c].str.replace(r"[\t\r\n\\]", " ", regex=True).replace("", None)
    return df


def load(cur, zpath: Path) -> None:
    t0 = time.time()
    z = zipfile.ZipFile(zpath)
    feed = read(z, "feed_info.txt").iloc[0]
    bnd = C.comune_boundary()
    to_utm = Transformer.from_crs(4326, 32632, always_xy=True)
    cur.execute(DDL)

    copy(cur, "gtfs_feed", clean(pd.DataFrame([{
        "feed_version": feed.feed_version, "publisher": feed.feed_publisher_name,
        "start_date": ymd(pd.Series([feed.feed_start_date]))[0], "end_date": ymd(pd.Series([feed.feed_end_date]))[0],
        "source_url": "https://www.gtt.to.it/open_data/gtt_gtfs.zip", "zip_bytes": zpath.stat().st_size,
        "licence": "GTT S.p.A. GTFS licence: non-commercial use, attribution (https://www.gtt.to.it/gtt_gtfs_license.html)"}])))
    ag = read(z, "agency.txt")
    copy(cur, "gtfs_agency", clean(ag[["agency_id", "agency_name", "agency_url", "agency_timezone", "agency_phone"]]))

    # stops (+ in the Comune, stop_city)
    st = read(z, "stops.txt")
    sa = read(z, "stop_attributes.txt") if "stop_attributes.txt" in z.namelist() else pd.DataFrame(columns=["stop_id", "stop_city"])
    st = st.merge(sa, on="stop_id", how="left")
    lon, lat = st.stop_lon.astype(float).values, st.stop_lat.astype(float).values
    x, y = to_utm.transform(lon, lat)
    import shapely
    st["in_comune"] = shapely.contains_xy(bnd, x, y)
    st["geom"] = [f"SRID=32632;POINT({a:.3f} {b:.3f})" for a, b in zip(x, y)]
    stops = pd.DataFrame({"stop_id": st.stop_id, "stop_code": st.stop_code, "stop_name": st.stop_name,
                          "stop_desc": st.stop_desc, "location_type": num(st.location_type, int),
                          "parent_station": st.parent_station, "wheelchair_boarding": num(st.wheelchair_boarding, int),
                          "stop_city": st.stop_city, "in_comune": st.in_comune, "lon": lon, "lat": lat, "geom": st.geom})

    # stop_times first (needed for enters_comune)
    sti = read(z, "stop_times.txt", usecols=["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence",
                                             "pickup_type", "drop_off_type", "timepoint"])
    trips = read(z, "trips.txt")
    in_c = set(st.loc[st.in_comune, "stop_id"])
    route_of = trips.set_index("trip_id").route_id
    entering = set(route_of[sti.loc[sti.stop_id.isin(in_c), "trip_id"].unique()])

    r = read(z, "routes.txt")
    routes = pd.DataFrame({"route_id": r.route_id, "agency_id": r.agency_id, "short_name": r.route_short_name,
                           "long_name": r.route_long_name, "route_desc": r.route_desc,
                           "route_type": num(r.route_type, int), "mode": r.route_type.astype(int).map(C.MODES).fillna("other"),
                           "color": r.route_color, "text_color": r.route_text_color,
                           "sort_order": num(r.route_sort_order, int), "enters_comune": r.route_id.isin(entering)})
    copy(cur, "gtfs_routes", clean(routes))

    cal = read(z, "calendar.txt")
    for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
        cal[d] = cal[d] == "1"
    cal["start_date"], cal["end_date"] = ymd(cal.start_date), ymd(cal.end_date)
    copy(cur, "gtfs_calendar", clean(cal[["service_id", "monday", "tuesday", "wednesday", "thursday", "friday",
                                          "saturday", "sunday", "start_date", "end_date"]]))
    cd = read(z, "calendar_dates.txt")
    cd["date"], cd["exception_type"] = ymd(cd.date), num(cd.exception_type, int)
    copy(cur, "gtfs_calendar_dates", clean(cd[["service_id", "date", "exception_type"]]))

    sh = read(z, "shapes.txt")
    sh["seq"] = sh.shape_pt_sequence.astype(int)
    sh = sh.sort_values(["shape_id", "seq"])
    sh["lon"], sh["lat"] = sh.shape_pt_lon.astype(float), sh.shape_pt_lat.astype(float)
    sh["x"], sh["y"] = to_utm.transform(sh.lon.values, sh.lat.values)
    rows = []
    for sid, g in sh.groupby("shape_id", sort=False):
        if len(g) < 2:
            continue
        xy = np.column_stack([g.x.values, g.y.values])
        rows.append({"shape_id": sid, "n_points": len(g), "length_m": float(np.hypot(*np.diff(xy, axis=0).T).sum()),
                     "geom": "SRID=32632;LINESTRING(" + ",".join(f"{a:.3f} {b:.3f}" for a, b in xy) + ")",
                     "geom_wgs84": "SRID=4326;LINESTRING(" + ",".join(f"{a:.6f} {b:.6f}" for a, b in zip(g.lon, g.lat)) + ")"})
    copy(cur, "gtfs_shapes", clean(pd.DataFrame(rows)))
    print(f"routes {len(routes)} ({len(entering)} enter the Comune), shapes {len(rows)}  [{time.time() - t0:.1f} s]")

    copy(cur, "gtfs_trips", clean(pd.DataFrame({
        "trip_id": trips.trip_id, "route_id": trips.route_id, "service_id": trips.service_id,
        "direction_id": num(trips.direction_id, int), "shape_id": trips.shape_id, "block_id": trips.block_id,
        "headsign": trips.trip_headsign, "wheelchair_accessible": num(trips.wheelchair_accessible, int)})))
    copy(cur, "gtfs_stops", clean(stops))
    n = copy(cur, "gtfs_stop_times", pd.DataFrame({
        "trip_id": sti.trip_id, "stop_sequence": sti.stop_sequence.astype(int), "stop_id": sti.stop_id,
        "arrival_s": secs(sti.arrival_time), "departure_s": secs(sti.departure_time),
        "pickup_type": num(sti.pickup_type, int), "drop_off_type": num(sti.drop_off_type, int),
        "timepoint": num(sti.timepoint, int)}))
    print(f"trips {len(trips):,}, stops {len(stops):,} ({int(stops.in_comune.sum()):,} in the Comune), "
          f"stop_times {n:,}  [{time.time() - t0:.1f} s]")

    vc = read(z, "vehicle_categories.txt")
    copy(cur, "gtfs_vehicle_categories", clean(pd.DataFrame({
        "vehicle_category_id": vc.vehicle_category_id, "name": vc.vehicle_category_name,
        "max_capacity": num(vc.max_capacity, int), "seating_capacity": num(vc.seating_capacity, int),
        "length_m": num(vc.vehicle_length), "width_m": num(vc.vehicle_width),
        "vehicle_type_code": num(vc.vehicle_type_code, int)})))
    ve = read(z, "vehicles.txt")
    cat = ve.vehicle_category_id
    if not cat.isin(vc.vehicle_category_id).mean() > 0.5:      # GTT: "34" here, "34U" in the categories file
        cat = cat + ve.vehicle_id.str[-1]
    copy(cur, "gtfs_vehicles", clean(pd.DataFrame({
        "vehicle_id": ve.vehicle_id, "label": ve.label, "license_plate": ve.license_plate,
        "vehicle_category_id": cat.where(cat.isin(vc.vehicle_category_id)), "onboard_avm_model": ve.onboard_avm_model,
        "num_carriages": num(ve.num_carriages, int)})))
    cur.execute(INDEXES)
    for t in TABLES:
        cur.execute(f"ANALYZE cim_transit.{t}")
    print(f"vehicles {len(ve):,}, categories {len(vc)}; indexes built  [{time.time() - t0:.1f} s]")


def check(cur) -> None:
    cur.execute("""SELECT r.mode, count(DISTINCT r.route_id), count(DISTINCT t.trip_id),
                          count(DISTINCT t.trip_id) FILTER (WHERE t.shape_id IS NULL)
                   FROM cim_transit.gtfs_routes r JOIN cim_transit.gtfs_trips t USING (route_id)
                   WHERE r.enters_comune GROUP BY 1 ORDER BY 2 DESC""")
    for m, nr, nt, ns in cur.fetchall():
        print(f"check: {m:10s} {nr:4d} lines entering the Comune, {nt:6d} trips, {ns} without shape")
    cur.execute("""SELECT count(*) FROM cim_transit.gtfs_stop_times st
                   LEFT JOIN cim_transit.gtfs_trips t USING (trip_id) WHERE t.trip_id IS NULL""")
    print(f"check: stop_times without trip: {cur.fetchone()[0]}")
    cur.execute("SELECT pg_size_pretty(sum(pg_total_relation_size(c.oid))) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'cim_transit' AND c.relkind = 'r'")
    print(f"check: cim_transit size {cur.fetchone()[0]}")


def drop(cur) -> None:
    for t in TABLES:
        cur.execute(f"DROP TABLE IF EXISTS cim_transit.{t} CASCADE")
    print(f"dropped {len(TABLES)} gtfs_* tables (schema cim_transit kept)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip", nargs="?", default=str(ZIP))
    ap.add_argument("--commit", action="store_true")
    ap.add_argument("--replace", action="store_true", help="drop the gtfs_* tables first")
    ap.add_argument("--drop", action="store_true", help="only drop the gtfs_* tables")
    a = ap.parse_args()
    conn = C.connect(app="load_gtfs")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('cim_transit.gtfs_feed') IS NOT NULL")
            exists = cur.fetchone()[0]
            if a.drop:
                drop(cur)
            else:
                if exists:
                    cur.execute("SELECT feed_version, loaded_at FROM cim_transit.gtfs_feed")
                    old = cur.fetchall()
                    if not a.replace:
                        raise SystemExit(f"cim_transit.gtfs_* already holds feed {old}; use --replace")
                    drop(cur)
                load(cur, Path(a.zip))
                check(cur)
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
