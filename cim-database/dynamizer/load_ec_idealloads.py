"""Load the Energy Center EnergyPlus run (EC_IdealLoads.csv) into the live 3DCityDB as
Energy ADE thermal zones + Dynamizer ADE objects, with the values in cim_ts.

What it writes (one transaction; --commit to keep it, otherwise it rolls back):
  - an ng3_building hook row for the Energy Center building, if missing;
  - 41 energy:ThermalZone (objectclass 11081, gml:id TZ_<name> = the GLB gmlid) under it,
    each with a dym_cityobject hook row and one gen:measureAttribute per series
    (static value = the run's annual mean, overridden over time by the Dynamizer);
  - cim_ts.series (one per CSV column) and cim_ts.observation (UTC, interval end);
  - one dym:Dynamizer per series (objectclass 12000) with a SensorConnection whose
    sensorid is the cim_ts series id, plus generic attributes observationProperty, uom, run.

Run from the repo root, with the webgis env and the DB password in PGPASSWORD:
  PGPASSWORD=... python cim-database/dynamizer/load_ec_idealloads.py            # dry run
  PGPASSWORD=... python cim-database/dynamizer/load_ec_idealloads.py --commit   # keep it
  ... --replace --commit   # reload the same run (deletes its Dynamizers and series first)
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import psycopg2

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CSV = REPO / "env_info_modeler/core_logic/dani_datasets/EC_IdealLoads.csv"
DEFAULT_IDF = REPO / "env_info_modeler/core_logic/landmarks/dani/EC_IdealLoads.idf"
CIM_TS_SQL = Path(__file__).resolve().parent / "sql/cim_ts.sql"

OC_THERMAL_ZONE = 11081   # Energy ADE 3.0 beta 7, table ng3_building_partition
OC_DYNAMIZER = 12000      # Dynamizer ADE 1.0
GENATTR_MEASURE = 6       # 3DCityDB 4.x cityobject_genericattrib.datatype
GENATTR_STRING = 1
GENATTR_INTEGER = 2

# EnergyPlus variable -> (cim_ts property, CityGML generic attribute name, UCUM unit)
VARIABLES = {
    "Zone Air Temperature": ("air_temperature", "airTemperature", "Cel"),
    "Zone Thermostat Heating Setpoint Temperature": ("heating_setpoint", "heatingSetpoint", "Cel"),
    "Zone Thermostat Cooling Setpoint Temperature": ("cooling_setpoint", "coolingSetpoint", "Cel"),
    "Zone Ideal Loads Supply Air Sensible Heating Rate":
        ("ideal_supply_sensible_heating", "idealSupplySensibleHeating", "W"),
    "Zone Ideal Loads Supply Air Total Cooling Rate":
        ("ideal_supply_total_cooling", "idealSupplyTotalCooling", "W"),
    "Zone Ideal Loads Zone Sensible Heating Rate":
        ("ideal_zone_sensible_heating", "idealZoneSensibleHeating", "W"),
    "Zone Ideal Loads Zone Sensible Cooling Rate":
        ("ideal_zone_sensible_cooling", "idealZoneSensibleCooling", "W"),
}
HEADER = re.compile(r"^(?P<key>[^:]+):(?P<var>.+?) \[(?P<unit>[^\]]*)\]\((?P<freq>[^)]*)\)$")
STAMP = re.compile(r"^\s*(\d{2})/(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\s*$")


@dataclass
class Series:
    column: str
    zone: str            # gml:id, e.g. TZ_LAB
    zone_name: str       # EnergyPlus name, e.g. TZ LAB
    property: str
    attr: str
    uom: str
    values: pd.Series | None = None
    series_id: int | None = None


def pr_to_zone(idf: Path) -> dict[str, str]:
    """ZoneHVAC:IdealLoadsAirSystem name -> zone name, via EquipmentList + EquipmentConnections."""
    text = re.sub(r"!-[^\n]*", "", idf.read_text(encoding="latin-1"))
    eq_list, conn = {}, {}
    for cls, body in re.findall(r"^\s*([A-Za-z:]+),(.*?);", text, flags=re.S | re.M):
        f = [x.strip() for x in body.replace("\n", "").split(",")]
        if cls.lower() == "zonehvac:equipmentlist":
            eq_list[f[0]] = [f[i + 1] for i in range(len(f) - 1)
                             if f[i].lower() == "zonehvac:idealloadsairsystem"]
        elif cls.lower() == "zonehvac:equipmentconnections":
            conn[f[1]] = f[0]
    return {pr: zone for eq, zone in conn.items() for pr in eq_list.get(eq, [])}


def read_run(csv: Path, idf: Path, year: int, utc_offset_h: float) -> tuple[pd.DatetimeIndex, list[Series]]:
    df = pd.read_csv(csv)
    stamps = df.iloc[:, 0].astype(str)
    # The annual run starts at the last "01/01 00:15"; the rows before it are design days.
    starts = [i for i, s in enumerate(stamps) if STAMP.match(s) and STAMP.match(s).groups()[:4] == ("01", "01", "00", "15")]
    if not starts:
        sys.exit("no annual run found (no 01/01 00:15 row)")
    first = starts[-1]
    df = df.iloc[first:].reset_index(drop=True)
    print(f"dropped {first} design-day rows; annual rows: {len(df)}")

    tz = timezone(timedelta(hours=utc_offset_h))
    times = []
    for s in df.iloc[:, 0].astype(str):
        mo, d, h, mi, se = map(int, STAMP.match(s).groups())
        local = datetime(year, mo, d, tzinfo=tz) + timedelta(hours=h, minutes=mi, seconds=se)  # 24:00 rolls over
        times.append(local.astimezone(timezone.utc))
    idx = pd.DatetimeIndex(times)
    steps = set(idx.to_series().diff().dropna().unique())
    if steps != {pd.Timedelta(minutes=15)}:
        sys.exit(f"timestamps are not a regular 15-minute series: {steps}")

    pr_map = pr_to_zone(idf)
    out = []
    for col in df.columns[1:]:
        m = HEADER.match(col.strip())  # the last header ends with a space
        if not m or m["var"] not in VARIABLES:
            sys.exit(f"unexpected column: {col}")
        key = m["key"].strip()
        zone_name = key if key.startswith("TZ ") else pr_map[key]
        prop, attr, uom = VARIABLES[m["var"]]
        s = Series(col, zone_name.replace(" ", "_"), zone_name, prop, attr, uom)
        s.values = pd.to_numeric(df[col], errors="raise").astype(float)
        out.append(s)
    return idx, out


def connect(args) -> psycopg2.extensions.connection:
    conn = psycopg2.connect(host=args.host, port=args.port, dbname=args.dbname, user=args.user,
                            application_name="load_ec_idealloads")
    conn.autocommit = False
    return conn


def one(cur, sql, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return None if row is None else row[0]


def add_genattr(cur, co_id: int, name: str, datatype: int, *, real=None, unit=None, string=None, integer=None):
    cur.execute(
        """WITH n AS (SELECT nextval('citydb.cityobject_genericatt_seq') AS id)
           INSERT INTO citydb.cityobject_genericattrib
             (id, parent_genattrib_id, root_genattrib_id, attrname, datatype, strval, intval, realval, unit, cityobject_id)
           SELECT n.id, NULL, n.id, %s, %s, %s, %s, %s, %s, %s FROM n""",
        (name, datatype, string, integer, real, unit, co_id))


def new_cityobject(cur, oc: int, gmlid: str, name: str, lineage: str, reason: str) -> int:
    return one(cur,
               """INSERT INTO citydb.cityobject
                    (objectclass_id, gmlid, name, creation_date, last_modification_date,
                     updating_person, reason_for_update, lineage)
                  VALUES (%s, %s, %s, now(), now(), current_user, %s, %s) RETURNING id""",
               (oc, gmlid, name, reason, lineage))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--idf", type=Path, default=DEFAULT_IDF)
    ap.add_argument("--run", default="ec_idealloads_2025")
    ap.add_argument("--year", type=int, default=2025, help="RunPeriod has no year; 1 Jan 2025 is a Wednesday as in the IDF")
    ap.add_argument("--utc-offset", type=float, default=1.0, help="Site:Location time zone (EnergyPlus reports standard time)")
    ap.add_argument("--building", default="bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6")
    ap.add_argument("--zone-lineage", default="ec_zones_eplus_v1")
    ap.add_argument("--gateway", default="http://130.192.238.11:8012/api/v1")
    ap.add_argument("--host", default="130.192.238.11")
    ap.add_argument("--port", type=int, default=65432)
    ap.add_argument("--dbname", default="citydb")
    ap.add_argument("--user", default="cim_wizard_user")
    ap.add_argument("--replace", action="store_true", help="delete this run's Dynamizers and series first")
    ap.add_argument("--commit", action="store_true", help="commit (default: roll back after the checks)")
    args = ap.parse_args()

    t0 = time.time()
    times, series = read_run(args.csv, args.idf, args.year, args.utc_offset)
    zones = sorted({s.zone: s.zone_name for s in series}.items())
    print(f"{len(series)} series, {len(zones)} zones, {len(times)} steps "
          f"{times[0].isoformat()} .. {times[-1].isoformat()} (UTC, interval end)")
    dyn_lineage = f"dyn_{args.run}"
    reason = f"EnergyPlus {args.csv.name} via Dynamizer ADE ({args.run})"
    start_local = datetime(args.year, 1, 1, tzinfo=timezone(timedelta(hours=args.utc_offset)))
    end_local = datetime(args.year + 1, 1, 1, tzinfo=timezone(timedelta(hours=args.utc_offset)))

    conn = connect(args)
    cur = conn.cursor()
    try:
        cur.execute(CIM_TS_SQL.read_text())
        existing = one(cur, "SELECT count(*) FROM cim_ts.series WHERE run = %s", (args.run,))
        if existing:
            if not args.replace:
                sys.exit(f"run {args.run} already has {existing} series; use --replace")
            n_dyn = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s AND objectclass_id = %s",
                        (dyn_lineage, OC_DYNAMIZER))
            cur.execute("SELECT citydb.del_cityobjects_by_lineage(%s, %s)", (dyn_lineage, OC_DYNAMIZER))
            cur.execute("DELETE FROM cim_ts.series WHERE run = %s", (args.run,))
            print(f"replaced: removed {n_dyn} Dynamizers and {existing} series of {args.run}")

        bldg = one(cur, "SELECT id FROM citydb.cityobject WHERE gmlid = %s AND objectclass_id = 26", (args.building,))
        if bldg is None:
            sys.exit(f"building {args.building} not found")
        cur.execute("INSERT INTO citydb.ng3_building (id) VALUES (%s) ON CONFLICT (id) DO NOTHING", (bldg,))

        # zones: reuse by gml:id under this building, else create
        by_zone = {}
        for s in series:
            by_zone.setdefault(s.zone, []).append(s)
        zone_ids, created = {}, 0
        for gmlid, name in zones:
            zid = one(cur, """SELECT c.id FROM citydb.cityobject c JOIN citydb.ng3_building_partition p ON p.id = c.id
                              WHERE c.gmlid = %s AND c.objectclass_id = %s AND p.building_id = %s""",
                      (gmlid, OC_THERMAL_ZONE, bldg))
            props = {s.property: s for s in by_zone[gmlid]}
            heated = "heating_setpoint" in props and props["heating_setpoint"].values.max() > 0 and \
                "ideal_zone_sensible_heating" in props
            cooled = "cooling_setpoint" in props and props["cooling_setpoint"].values.max() > 0 and \
                "ideal_zone_sensible_cooling" in props
            if zid is None:
                zid = new_cityobject(cur, OC_THERMAL_ZONE, gmlid, name, args.zone_lineage,
                                     f"EnergyPlus thermal zone from {args.idf.name}")
                cur.execute("""INSERT INTO citydb.ng3_building_partition
                                 (id, objectclass_id, building_id, is_heated, is_cooled,
                                  coincides_with_lod2_hull, coincides_with_lod3_hull)
                               VALUES (%s, %s, %s, %s, %s, 0, 0)""",
                            (zid, OC_THERMAL_ZONE, bldg, int(heated), int(cooled)))
                created += 1
            cur.execute("INSERT INTO citydb.dym_cityobject (id) VALUES (%s) ON CONFLICT (id) DO NOTHING", (zid,))
            # static values the Dynamizers override: this run's annual mean
            cur.execute("DELETE FROM citydb.cityobject_genericattrib WHERE cityobject_id = %s AND attrname = ANY(%s)",
                        (zid, [s.attr for s in by_zone[gmlid]]))
            for s in by_zone[gmlid]:
                add_genattr(cur, zid, s.attr, GENATTR_MEASURE, real=round(float(s.values.mean()), 3), unit=s.uom)
            zone_ids[gmlid] = zid
        print(f"zones: {created} created, {len(zones) - created} reused")

        # series + observations
        ts_iso = [t.strftime("%Y-%m-%d %H:%M:%S+00") for t in times]
        for s in series:
            s.series_id = one(cur, """INSERT INTO cim_ts.series
                                        (feature_gmlid, property, uom, run, source, source_detail, step, ts_meaning)
                                      VALUES (%s, %s, %s, %s, 'simulation', %s, interval '15 minutes', 'interval_end')
                                      RETURNING id""",
                              (s.zone, s.property, s.uom, args.run, f"{args.csv.name}: {s.column}"))
            buf = io.StringIO()
            for t, v in zip(ts_iso, s.values.tolist()):  # Python floats: repr is exact
                buf.write(f"{s.series_id},{t},{v!r}\n")
            buf.seek(0)
            cur.copy_expert("COPY cim_ts.observation (series_id, ts, value) FROM STDIN WITH (FORMAT csv)", buf)
        print(f"observations copied ({time.time() - t0:.0f} s so far)")

        # Dynamizers
        for s in series:
            sc = one(cur, """INSERT INTO citydb.dym_sensorconnection
                               (sensorid, servicetype, linktoobservation, linktosensorml, sensorlocation)
                             VALUES (%s, 'CIM-TS (PostgreSQL cim_ts)', %s, NULL, %s) RETURNING id""",
                     (str(s.series_id), f"{args.gateway}/dynamizer/series/{s.series_id}", f"#{s.zone}"))
            dyn_gmlid = f"DYN_{s.zone}_{s.property}_{args.run}"
            did = new_cityobject(cur, OC_DYNAMIZER, dyn_gmlid, f"{s.property} of {s.zone} ({args.run})",
                                 dyn_lineage, reason)
            cur.execute("""INSERT INTO citydb.dym_dynamizer
                             (id, attributeref, starttime, endtime, cityobject_dynamizers_id, linktosensor_id)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
                        (did,
                         f"//nrg3:ThermalZone[@gml:id='{s.zone}']/gen:measureAttribute[@name='{s.attr}']/gen:value",
                         start_local.isoformat(), end_local.isoformat(), zone_ids[s.zone], sc))
            add_genattr(cur, did, "observationProperty", GENATTR_STRING, string=s.property)
            add_genattr(cur, did, "uom", GENATTR_STRING, string=s.uom)
            add_genattr(cur, did, "run", GENATTR_STRING, string=args.run)
            add_genattr(cur, did, "source", GENATTR_STRING, string="simulation")
            add_genattr(cur, did, "cimTsSeriesId", GENATTR_INTEGER, integer=s.series_id)

        # checks inside the transaction
        n_obs = one(cur, "SELECT count(*) FROM cim_ts.observation o JOIN cim_ts.series s ON s.id = o.series_id WHERE s.run = %s",
                    (args.run,))
        n_dyn = one(cur, "SELECT count(*) FROM citydb.cityobject WHERE lineage = %s AND objectclass_id = %s",
                    (dyn_lineage, OC_DYNAMIZER))
        n_zone = one(cur, "SELECT count(*) FROM citydb.ng3_building_partition WHERE building_id = %s", (bldg,))
        assert n_obs == len(series) * len(times), (n_obs, len(series) * len(times))
        assert n_dyn == len(series), n_dyn
        probe = next(s for s in series if s.zone == "TZ_LAB" and s.property == "air_temperature")
        i = list(times).index(pd.Timestamp("2025-07-21T13:00:00Z"))
        db_val = one(cur, """SELECT o.value FROM cim_ts.observation o
                             JOIN citydb.dym_sensorconnection sc ON sc.sensorid = o.series_id::text
                             JOIN citydb.dym_dynamizer d ON d.linktosensor_id = sc.id
                             JOIN citydb.cityobject z ON z.id = d.cityobject_dynamizers_id
                             WHERE z.gmlid = 'TZ_LAB' AND d.attributeref LIKE '%%airTemperature%%'
                               AND o.ts = '2025-07-21T13:00:00Z'""")
        assert abs(db_val - probe.values.iloc[i]) < 1e-9, (db_val, probe.values.iloc[i])
        print(f"checks: {n_zone} zones under the building, {n_dyn} Dynamizers, {n_obs:,} observations; "
              f"TZ_LAB air temperature 2025-07-21 14:00 local = {db_val:.3f} Cel via Dynamizer = CSV")

        if args.commit:
            conn.commit()
            print(f"COMMITTED in {time.time() - t0:.0f} s")
        else:
            conn.rollback()
            print(f"dry run: rolled back after {time.time() - t0:.0f} s (use --commit to keep)")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
