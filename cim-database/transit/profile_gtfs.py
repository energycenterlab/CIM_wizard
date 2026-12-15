"""Profile GTT's static GTFS for the Torino twin: modes, lines, stops in the Comune, service per day, fleet.

Answers the phase-0 questions of .agents/plans/arch-torino-transit.md: how many metro, tram and bus lines,
which of them enter the Comune di Torino, how many stops and trips, how many vehicles run at once, what the
shapes cover, what the fleet is, and how much of it a `cim_transit` schema would hold. With --rt-check it also
reads one GTFS-RT VehiclePositions snapshot and checks that its trip, route and vehicle ids match the static
feed and how far the GPS points sit from their trip's shape.

  python cim-database/transit/profile_gtfs.py --download              # fetch the zip, then profile
  python cim-database/transit/profile_gtfs.py [ZIP] [--rt-check] [--dates 20261201 20261205 20261206]

Inputs:  ZIP (default data/gtfs_raw/gtt_gtfs.zip), cim-database/torino_boundary.geojson (OSM relation 43992).
Outputs (data/profile/, git-ignored): report.md, routes.csv, fleet.csv, preview.png.
Licence of the data: GTT terms, non-commercial only; credit "Data source: GTT S.p.A. – Gruppo Torinese
Trasporti" with a link to https://www.gtt.to.it.
"""
from __future__ import annotations

import argparse
import struct
import sys
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ZIP_URL = "https://www.gtt.to.it/open_data/gtt_gtfs.zip"
VP_URL = "https://percorsieorari.gtt.to.it/das_gtfsrt/vehicle_position.aspx"
UA = "gtfs-profiler/0.1 (research, non-commercial)"
ROME = ZoneInfo("Europe/Rome")
MODES = {0: "tram", 1: "metro", 2: "rail", 3: "bus", 4: "ferry", 5: "cable tram", 6: "aerial lift",
         7: "funicular", 11: "trolleybus", 12: "monorail"}
MODE_ORDER = ["metro", "tram", "bus", "rail", "funicular", "cable tram", "trolleybus", "other"]
COLOURS = {"metro": "#d62728", "tram": "#ff7f0e", "bus": "#7f7f7f", "rail": "#1f77b4"}
TO_UTM = Transformer.from_crs(4326, 32632, always_xy=True)


# ---------------------------------------------------------------- reading

def read(z: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame:
    if name not in z.namelist():
        return pd.DataFrame()
    with z.open(name) as f:
        return pd.read_csv(f, dtype=str, keep_default_na=False, encoding="utf-8-sig", **kw)


def secs(s: pd.Series) -> pd.Series:
    """'HH:MM:SS' (hours may exceed 24) -> seconds since service-day midnight; blank -> NaN."""
    p = s.str.split(":", expand=True)
    if p.shape[1] < 3:
        return pd.Series(np.nan, index=s.index)
    return (pd.to_numeric(p[0], errors="coerce") * 3600 + pd.to_numeric(p[1], errors="coerce") * 60
            + pd.to_numeric(p[2], errors="coerce"))


def services_on(cal: pd.DataFrame, cd: pd.DataFrame, d: date) -> set[str]:
    ds, wd = d.strftime("%Y%m%d"), d.strftime("%A").lower()
    on = set(cal.loc[(cal.start_date <= ds) & (cal.end_date >= ds) & (cal[wd] == "1"), "service_id"])
    ex = cd[cd.date == ds]
    on |= set(ex.loc[ex.exception_type == "1", "service_id"])
    on -= set(ex.loc[ex.exception_type == "2", "service_id"])
    return on


def hms(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}"


# ---------------------------------------------------------------- GTFS-RT (wire format, no bindings)

def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return r, i


def _fields(b: bytes):
    i = 0
    while i < len(b):
        k, i = _varint(b, i)
        f, t = k >> 3, k & 7
        if t == 0:
            v, i = _varint(b, i)
        elif t == 1:
            v, i = b[i:i + 8], i + 8
        elif t == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif t == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f"wire type {t}")
        yield f, t, v


def vehicle_positions(data: bytes) -> tuple[int | None, pd.DataFrame]:
    """FeedMessage -> (header timestamp, one row per VehiclePosition)."""
    header_ts, rows = None, []
    for f, _, v in _fields(data):
        if f == 1:
            header_ts = next((w for g, _, w in _fields(v) if g == 3), None)
        elif f == 2:
            for g, _, w in _fields(v):
                if g != 4:
                    continue
                r = {}
                for h, _, x in _fields(w):
                    if h == 1:
                        td = {k: y for k, _, y in _fields(x)}
                        r["trip_id"] = td.get(1, b"").decode()
                        r["route_id"] = td.get(5, b"").decode()
                    elif h == 2:
                        pos = {k: struct.unpack("<f", y)[0] for k, t, y in _fields(x) if t == 5}
                        r["lat"], r["lon"], r["bearing"] = pos.get(1), pos.get(2), pos.get(3)
                    elif h == 5:
                        r["ts"] = x
                    elif h == 8:
                        r["vehicle_id"] = next((y.decode() for k, _, y in _fields(x) if k == 1), "")
                rows.append(r)
    df = pd.DataFrame(rows)
    df[["lat", "lon", "bearing"]] = df[["lat", "lon", "bearing"]].astype(float)
    return header_ts, df[df.lat.notna() & df.lon.notna()].reset_index(drop=True)


# ---------------------------------------------------------------- profile

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip", nargs="?", default=str(HERE / "data/gtfs_raw/gtt_gtfs.zip"))
    ap.add_argument("--out", default=str(HERE / "data/profile"))
    ap.add_argument("--boundary", default=str(REPO / "cim-database/torino_boundary.geojson"))
    ap.add_argument("--dates", nargs="*", help="YYYYMMDD reference days (default: first Tue, Sat, Sun of the feed)")
    ap.add_argument("--download", action="store_true", help=f"fetch {ZIP_URL} to ZIP first")
    ap.add_argument("--rt-check", action="store_true", help="also read one live VehiclePositions snapshot")
    a = ap.parse_args()
    zpath, out = Path(a.zip), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    if a.download:
        zpath.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(urllib.request.Request(ZIP_URL, headers={"User-Agent": UA}), timeout=120) as r:
            zpath.write_bytes(r.read())
        print(f"downloaded {zpath} ({zpath.stat().st_size / 1e6:.1f} MB)")

    z = zipfile.ZipFile(zpath)
    files = {i.filename: i.file_size for i in z.infolist()}
    feed = read(z, "feed_info.txt").iloc[0]
    agency = read(z, "agency.txt").set_index("agency_id")
    routes = read(z, "routes.txt")
    routes["mode"] = routes.route_type.astype(int).map(MODES).fillna("other")
    trips = read(z, "trips.txt", usecols=["route_id", "service_id", "trip_id", "direction_id", "shape_id",
                                          "block_id", "trip_headsign"])
    stops = read(z, "stops.txt")
    sattr = read(z, "stop_attributes.txt")
    cal, cd = read(z, "calendar.txt"), read(z, "calendar_dates.txt")
    veh, vcat = read(z, "vehicles.txt"), read(z, "vehicle_categories.txt")
    print("reading stop_times ...", flush=True)
    st = read(z, "stop_times.txt", usecols=["trip_id", "arrival_time", "departure_time", "stop_id",
                                            "stop_sequence", "shape_dist_traveled"])
    print(f"  {len(st):,} rows", flush=True)

    # reference days
    if a.dates:
        days = [datetime.strptime(d, "%Y%m%d").date() for d in a.dates]
    else:
        start = datetime.strptime(feed.feed_start_date, "%Y%m%d").date()
        days = [next(start + timedelta(k) for k in range(7) if (start + timedelta(k)).weekday() == wd) for wd in (1, 5, 6)]
    day_lbl = {d: d.strftime("%a %d %b") for d in days}

    # stops inside the Comune
    bnd = gpd.read_file(a.boundary).to_crs(32632).union_all()
    sx, sy = TO_UTM.transform(stops.stop_lon.astype(float).values, stops.stop_lat.astype(float).values)
    stops["x"], stops["y"] = sx, sy
    stops["in_comune"] = gpd.GeoSeries(gpd.points_from_xy(sx, sy), crs=32632).within(bnd).values
    if not sattr.empty:
        stops = stops.merge(sattr, on="stop_id", how="left")

    # stop_times joined to route and mode
    rmode = routes.set_index("route_id")["mode"]
    trips["mode"] = trips.route_id.map(rmode)
    trips["agency_id"] = trips.route_id.map(routes.set_index("route_id")["agency_id"])
    st = st.merge(trips[["trip_id", "route_id", "mode"]], on="trip_id", how="left")
    for c in ("trip_id", "stop_id", "route_id", "mode"):
        st[c] = st[c].astype("category")
    st["in_comune"] = st.stop_id.map(stops.set_index("stop_id")["in_comune"]).astype(bool)
    st["dep_s"], st["arr_s"] = secs(st.departure_time), secs(st.arrival_time)
    tt = st.groupby("trip_id", observed=True).agg(start=("dep_s", "min"), end=("arr_s", "max"), n_stops=("stop_id", "size"))
    trips = trips.join(tt, on="trip_id")

    # per route
    g = st.groupby("route_id", observed=True)
    routes = routes.set_index("route_id")
    routes["stops"] = g.stop_id.nunique()
    routes["stops_in_comune"] = st[st.in_comune].groupby("route_id", observed=True).stop_id.nunique()
    routes["enters_comune"] = routes.stops_in_comune.fillna(0) > 0
    routes["stop_times_rows"] = g.size()
    day_trips = {}
    for d in days:
        act = trips[trips.service_id.isin(services_on(cal, cd, d))]
        day_trips[d] = act
        routes[f"trips_{d:%Y%m%d}"] = act.groupby("route_id").size()

    # shapes -> lines in UTM 32N
    print("building shapes ...", flush=True)
    sh = read(z, "shapes.txt")
    sh["seq"] = sh.shape_pt_sequence.astype(int)
    sh = sh.sort_values(["shape_id", "seq"])
    sh["x"], sh["y"] = TO_UTM.transform(sh.shape_pt_lon.astype(float).values, sh.shape_pt_lat.astype(float).values)
    lines = {sid: LineString(np.column_stack([grp.x.values, grp.y.values]))
             for sid, grp in sh.groupby("shape_id", sort=False) if len(grp) > 1}
    shape_route = trips.groupby("shape_id").route_id.agg(lambda s: s.mode().iat[0])
    shp = pd.DataFrame({"shape_id": list(lines)})
    shp["route_id"] = shp.shape_id.map(shape_route)
    shp["mode"] = shp.route_id.map(rmode).fillna("unused")
    shp["km"] = [lines[s].length / 1000 for s in shp.shape_id]
    clipped = {s: lines[s].intersection(bnd) for s in shp.shape_id}
    shp["km_in_comune"] = [clipped[s].length / 1000 for s in shp.shape_id]
    routes["shapes"] = shp.groupby("route_id").size()
    routes["longest_shape_km"] = shp.groupby("route_id").km.max().round(2)
    corridor_km = {m: unary_union([clipped[s] for s in grp.shape_id if not clipped[s].is_empty]).length / 1000
                   for m, grp in shp[shp.km_in_comune > 0].groupby("mode")}

    # vehicles in service over a day (trips running at time t), with the previous day's after-midnight trips
    grid = np.arange(0, 24 * 3600 + 1, 300)

    def running(d: date, t_grid: np.ndarray) -> pd.DataFrame:
        prev = trips[trips.service_id.isin(services_on(cal, cd, d - timedelta(1)))]
        cur = day_trips.get(d)
        if cur is None:
            cur = trips[trips.service_id.isin(services_on(cal, cd, d))]
        both = pd.concat([cur[["mode", "start", "end"]],
                          prev[["mode", "start", "end"]].assign(start=prev.start - 86400, end=prev.end - 86400)])
        res = {}
        for m, grp in both.groupby("mode"):
            s, e = grp.start.values[:, None], grp.end.values[:, None]
            res[m] = ((s <= t_grid) & (e >= t_grid)).sum(axis=0)
        return pd.DataFrame(res, index=t_grid)

    curves = {d: running(d, grid) for d in days}

    # fleet
    fleet = pd.DataFrame()
    if not veh.empty and not vcat.empty:
        # GTT: vehicles.txt says "34", vehicle_categories.txt says "34U" (the agency suffix of the vehicle id)
        if not veh.vehicle_category_id.isin(vcat.vehicle_category_id).mean() > 0.5:
            veh["vehicle_category_id"] = veh.vehicle_category_id + veh.vehicle_id.str[-1]
        fleet = veh.merge(vcat, on="vehicle_category_id", how="left")
        fleet["agency_id"] = fleet.vehicle_id.str[-1]

    # ------------------------------------------------------------ live check
    rt = None
    if a.rt_check:
        print("reading GTFS-RT VehiclePositions ...", flush=True)
        with urllib.request.urlopen(urllib.request.Request(VP_URL, headers={"User-Agent": UA}), timeout=30) as r:
            hdr, vp = vehicle_positions(r.read())
        vp["mode"] = vp.route_id.map(rmode).fillna("unknown route")
        known_trips = set(trips.trip_id)
        vp["trip_known"] = vp.trip_id.isin(known_trips)
        vp["vehicle_known"] = vp.vehicle_id.isin(set(veh.vehicle_id)) if not veh.empty else False
        vx, vy = TO_UTM.transform(vp.lon.values, vp.lat.values)
        vp["in_comune"] = gpd.GeoSeries(gpd.points_from_xy(vx, vy), crs=32632).within(bnd).values
        tshape = trips.set_index("trip_id").shape_id
        dist = []
        for x, y, tid in zip(vx, vy, vp.trip_id):
            s = tshape.get(tid)
            dist.append(lines[s].distance(Point(x, y)) if s in lines else np.nan)
        vp["dist_to_shape_m"] = dist
        if not fleet.empty:
            vp = vp.merge(fleet[["vehicle_id", "vehicle_category_name", "vehicle_length"]], on="vehicle_id", how="left")
        now = datetime.fromtimestamp(hdr, timezone.utc).astimezone(ROME)
        t_now = now.hour * 3600 + now.minute * 60 + now.second
        sched_now = running(now.date(), np.array([t_now])).iloc[0]
        rt = dict(header=now, vp=vp, sched_now=sched_now, fix_age=(hdr - vp.ts).median() if "ts" in vp else None)

    # ------------------------------------------------------------ outputs
    rcols = ["agency_id", "mode", "route_short_name", "route_long_name", "route_color", "enters_comune", "stops",
             "stops_in_comune", "shapes", "longest_shape_km", "stop_times_rows"] + [f"trips_{d:%Y%m%d}" for d in days]
    routes[rcols].sort_values(["agency_id", "mode", "route_short_name"]).to_csv(out / "routes.csv")
    if not fleet.empty:
        (fleet.groupby(["agency_id", "vehicle_category_id", "vehicle_category_name", "vehicle_length",
                        "vehicle_type_code", "max_capacity"], dropna=False).size().rename("vehicles")
         .reset_index().sort_values("vehicles", ascending=False).to_csv(out / "fleet.csv", index=False))
    preview(out / "preview.png", bnd, shp, clipped, stops, curves, day_lbl, rt)
    report(out / "report.md", locals())
    print(f"wrote {out}/report.md, routes.csv, fleet.csv, preview.png")


def preview(path, bnd, shp, clipped, stops, curves, day_lbl, rt) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(16, 8), gridspec_kw={"width_ratios": [1.1, 1]})
    gpd.GeoSeries([bnd]).boundary.plot(ax=ax, color="black", lw=0.8)
    for m, lw, z in (("bus", 0.4, 1), ("tram", 1.6, 2), ("metro", 2.6, 3)):
        geoms = [clipped[s] for s in shp.loc[shp["mode"] == m, "shape_id"] if not clipped[s].is_empty]
        if geoms:
            gpd.GeoSeries(geoms).plot(ax=ax, color=COLOURS[m], lw=lw, zorder=z, label=m)
    inc = stops[stops.in_comune]
    ax.scatter(inc.x, inc.y, s=0.6, c="#2ca02c", zorder=4, label="stops")
    if rt is not None:
        vx, vy = TO_UTM.transform(rt["vp"].lon.values, rt["vp"].lat.values)
        ax.scatter(vx, vy, s=9, c="#9467bd", marker="^", zorder=5, label=f"live vehicles {rt['header']:%H:%M}")
    minx, miny, maxx, maxy = bnd.bounds
    ax.set_xlim(minx - 500, maxx + 500)
    ax.set_ylim(miny - 500, maxy + 500)
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.legend(loc="lower left", fontsize=8)
    ax.set_title("GTT shapes inside the Comune di Torino (EPSG:32632)")
    styles = ["-", "--", ":"]
    for (d, c), ls in zip(curves.items(), styles):
        for m in [m for m in MODE_ORDER if m in c]:
            bx.plot(c.index / 3600, c[m], ls=ls, color=COLOURS.get(m, "#17becf"), label=f"{m}, {day_lbl[d]}")
    if rt is not None:
        h = rt["header"].hour + rt["header"].minute / 60
        for m, n in rt["vp"].groupby("mode").size().items():
            if m in COLOURS:
                bx.scatter([h], [n], color=COLOURS[m], marker="^", s=50, zorder=5)
        bx.annotate("live GPS (▲)", (h, rt["vp"].shape[0]), fontsize=8)
    bx.set_xlim(0, 24)
    bx.set_xticks(range(0, 25, 2))
    bx.set_xlabel("hour (local)")
    bx.set_ylabel("trips running")
    bx.set_title("Scheduled trips running at once, all GTT agencies")
    bx.grid(alpha=0.3)
    bx.legend(fontsize=7, ncol=2)
    fig.text(0.01, 0.01, "Data source: GTT S.p.A. – Gruppo Torinese Trasporti (www.gtt.to.it), non-commercial use",
             fontsize=7, color="#555")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def report(path: Path, v: dict) -> None:
    routes, trips, stops, st, shp, days, curves = (v[k] for k in ("routes", "trips", "stops", "st", "shp", "days", "curves"))
    agency, feed, files, fleet, rt, day_lbl = v["agency"], v["feed"], v["files"], v["fleet"], v["rt"], v["day_lbl"]
    corridor_km = v["corridor_km"]
    L = []
    w = L.append
    w("# GTT static GTFS profile\n")
    w(f"Feed version **{feed.feed_version}**, valid {feed.feed_start_date} – {feed.feed_end_date}, "
      f"publisher {feed.feed_publisher_name}. Zip {v['zpath'].stat().st_size / 1e6:.1f} MB; profiled "
      f"{datetime.now(ROME):%Y-%m-%d %H:%M} by `cim-database/transit/profile_gtfs.py`.\n")
    w("Data source: GTT S.p.A. – Gruppo Torinese Trasporti (https://www.gtt.to.it). Non-commercial use only.\n")

    w("## Files\n")
    w("| File | MB | Rows |\n|---|---:|---:|")
    counts = {"routes.txt": len(routes), "trips.txt": len(trips), "stops.txt": len(stops), "stop_times.txt": len(st),
              "shapes.txt": len(v["sh"])}
    for n, s in files.items():
        w(f"| {n} | {s / 1e6:.1f} | {counts.get(n, '')} |")
    w("")

    w("## Lines by agency and mode\n")
    dcols = [f"trips_{d:%Y%m%d}" for d in days]
    w("| Agency | Mode | Lines | Enter the Comune | Stops in the Comune | " + " | ".join(f"Trips {day_lbl[d]}" for d in days) + " |")
    w("|---|---|---:|---:|---:|" + "---:|" * len(days))
    for (ag, m), grp in routes.groupby(["agency_id", "mode"]):
        sic = st[st.in_comune & st.route_id.isin(grp.index)].stop_id.nunique()
        w(f"| {ag} {agency.loc[ag, 'agency_name'] if ag in agency.index else ''} | {m} | {len(grp)} | "
          f"{int(grp.enters_comune.sum())} | {sic:,} | " + " | ".join(f"{int(grp[c].fillna(0).sum()):,}" for c in dcols) + " |")
    w("")
    w(f"- Stops in the file: {len(stops):,}. Inside the Comune: {int(stops.in_comune.sum()):,}. "
      f"With no stop_times: {len(set(stops.stop_id) - set(st.stop_id.astype(str))):,}.")
    if "stop_city" in stops:
        top = stops.stop_city.value_counts().head(6)
        w("- `stop_attributes.stop_city` (top): " + ", ".join(f"{k or '(blank)'} {n:,}" for k, n in top.items()) + ".")
    if "location_type" in stops:
        w("- `location_type`: " + ", ".join(f"'{k}' {n:,}" for k, n in stops.location_type.value_counts().items()) + ".")
    w("")

    w("## Metro and tram lines\n")
    w("| Line | Mode | Name | Colour | Stops | Shapes | Longest shape km | " + " | ".join(day_lbl[d] for d in days) + " |")
    w("|---|---|---|---|---:|---:|---:|" + "---:|" * len(days))
    for rid, r in routes[routes["mode"].isin(["metro", "tram", "funicular", "rail"])].sort_values(["mode", "route_short_name"]).iterrows():
        w(f"| {r.route_short_name} (`{rid}`) | {r['mode']} | {r.route_long_name} | #{r.route_color} | {int(r.stops or 0)} | "
          f"{int(r.shapes or 0)} | {r.longest_shape_km} | " + " | ".join(f"{int(r[c]) if pd.notna(r[c]) else 0}" for c in dcols) + " |")
    w("")
    metro = routes[routes["mode"] == "metro"].index
    if len(metro):
        mt = trips[trips.route_id.isin(metro)]
        longest = mt.sort_values("n_stops", ascending=False).iloc[0]
        seq = (st[st.trip_id == longest.trip_id].assign(seq=lambda d: d.stop_sequence.astype(int)).sort_values("seq")
               .stop_id.astype(str).map(stops.set_index("stop_id").stop_name))
        w(f"**Metro**: {len(seq)} stations on the longest trip (`{longest.trip_id}`, headsign {longest.trip_headsign}):")
        w(", ".join(s.replace("Fermata ", "") for s in seq) + ".\n")
        d0 = days[0]
        md = day_trips_of(v, d0, metro)
        for dirn, grp in md.groupby("direction_id"):
            dep = np.sort(grp.start.dropna().values)
            peak = dep[(dep >= 7.5 * 3600) & (dep <= 9 * 3600)]
            hw = np.median(np.diff(peak)) / 60 if len(peak) > 2 else float("nan")
            w(f"- {day_lbl[d0]}, direction {dirn}: {len(dep)} departures, first {hms(dep.min())}, last {hms(dep.max())}, "
              f"median headway 07:30–09:00 {hw:.1f} min.")
        w("")

    w("## Vehicles running at once (scheduled)\n")
    w("Trips whose first departure ≤ t ≤ last arrival, all agencies, including the previous day's after-midnight trips.\n")
    w("| Day | Mode | 08:00 | 12:45 | 18:00 | 23:00 | Max (time) |\n|---|---|---:|---:|---:|---:|---|")
    for d, c in curves.items():
        for m in [m for m in MODE_ORDER if m in c]:
            s = c[m]
            w(f"| {day_lbl[d]} | {m} | {s.loc[8 * 3600]} | {s.loc[12 * 3600 + 2700]} | {s.loc[18 * 3600]} | {s.loc[23 * 3600]} | "
              f"{s.max()} ({hms(s.idxmax())}) |")
    w("")

    w("## Shapes\n")
    w("| Mode | Shapes | Total km | km inside the Comune | Distinct corridor km in the Comune (union, approx.) |\n|---|---:|---:|---:|---:|")
    for m, grp in shp.groupby("mode"):
        w(f"| {m} | {len(grp):,} | {grp.km.sum():,.0f} | {grp.km_in_comune.sum():,.0f} | {corridor_km.get(m, 0):,.0f} |")
    w("")
    fill = (st.shape_dist_traveled != "").mean() * 100
    w(f"- `shape_dist_traveled` is filled on {fill:.1f}% of stop_times rows, so stop positions along a shape have to "
      f"be computed (project each stop on its trip's shape).")
    w(f"- Shape points: {len(v['sh']):,}; median spacing "
      f"{np.median(np.hypot(np.diff(v['sh'].x.values), np.diff(v['sh'].y.values))):.0f} m (within shapes and across, rough).")
    over = (st.arr_s > 24 * 3600).sum()
    w(f"- stop_times after 24:00: {over:,} rows ({over / len(st) * 100:.1f}%).")
    w(f"- Trips without a shape: {int((trips.shape_id == '').sum()):,}. Shapes with no trip: {int((shp['mode'] == 'unused').sum()):,}.")
    w("")

    if not fleet.empty:
        w("## Fleet (`vehicles.txt` + `vehicle_categories.txt`)\n")
        w(f"{len(fleet):,} vehicles. Biggest categories:\n")
        w("| Agency | Category | Length m | Type code | Max capacity | Vehicles |\n|---|---|---:|---|---:|---:|")
        top = (fleet.groupby(["agency_id", "vehicle_category_name", "vehicle_length", "vehicle_type_code", "max_capacity"],
                             dropna=False).size().sort_values(ascending=False).head(25))
        for (ag, nm, ln, tc, cap), n in top.items():
            w(f"| {ag} | {nm} | {ln} | {tc} | {cap} | {n} |")
        w("\nFull table: `fleet.csv`.\n")

    w("## Size of a `cim_transit` schema\n")
    enter = routes[routes.enters_comune].index
    rows_in = int(st.route_id.isin(enter).sum())
    w(f"- Lines that enter the Comune: {len(enter)} of {len(routes)}; their stop_times: {rows_in:,} rows "
      f"({rows_in / len(st) * 100:.0f}%), about {rows_in * 110 / 1e6:,.0f} MB in Postgres with indexes (110 B/row, rough).")
    w(f"- Their trips: {int(trips.route_id.isin(enter).sum()):,}; shapes: {int(shp.route_id.isin(enter).sum()):,}.")
    w("")

    if rt is not None:
        vp = rt["vp"]
        w(f"## Live check ({rt['header']:%a %d %b %Y %H:%M:%S %Z})\n")
        w(f"- VehiclePositions: {len(vp)} vehicles, median fix age {rt['fix_age']:.0f} s.")
        w(f"- `trip_id` found in trips.txt: {int(vp.trip_known.sum())} ({vp.trip_known.mean() * 100:.0f}%); blank: "
          f"{int((vp.trip_id == '').sum())}. `route_id` found: {int(vp.route_id.isin(routes.index).sum())}. "
          f"Vehicle id found in vehicles.txt: {int(vp.vehicle_known.sum())}.")
        w(f"- Inside the Comune: {int(vp.in_comune.sum())}.")
        d = vp.dist_to_shape_m.dropna()
        if len(d):
            w(f"- Distance from the GPS point to its trip's shape: median {d.median():.0f} m, p90 {d.quantile(.9):.0f} m, "
              f"> 100 m: {int((d > 100).sum())} of {len(d)}, > 10 km (GPS outliers): {int((d > 10_000).sum())}, "
              f"max {d.max() / 1000:,.0f} km.")
        w("\n| Mode | Live GPS | Scheduled running now | Share |\n|---|---:|---:|---:|")
        live = vp.groupby("mode").size()
        for m in sorted(set(live.index) | set(rt["sched_now"].index)):
            n, s = int(live.get(m, 0)), int(rt["sched_now"].get(m, 0))
            w(f"| {m} | {n} | {s} | {n / s * 100:.0f}% |" if s else f"| {m} | {n} | {s} | – |")
        if "vehicle_category_name" in vp:
            w("\nLive vehicles by fleet category: " + ", ".join(
                f"{k} {n}" for k, n in vp.vehicle_category_name.fillna("(not in vehicles.txt)").value_counts().head(12).items()) + ".")
        w("")
    path.write_text("\n".join(L) + "\n")


def day_trips_of(v: dict, d: date, route_ids) -> pd.DataFrame:
    act = v["day_trips"][d]
    return act[act.route_id.isin(route_ids)]


if __name__ == "__main__":
    sys.exit(main())
