"""Window light states of the Torino buildings, from an EPW weather file and EUReCA's lighting schedules.

A building's windows are in one of three states every hour of the year:

  day    light blue   the EPW says it is light outside (global horizontal illuminance >= DAY_LUX)
  lit    yellow       dark outside and the building's lights are on
  dark   dark blue    dark outside and the lights are off (people asleep, office closed)

"Lights on" comes from EUReCA's hourly lighting schedule of the building's use (Schedules_total.xlsx,
column "Lighting", W/m2), read in local clock time (Europe/Rome, with summer time) and by day type
(weekday, Saturday, Sunday). EUReCA gives a lighting power, not on/off, so the power is read as the
share of buildings with the lights on: the use's highest value = every building, half of it = half of
them. Each building belongs to one of GROUPS groups (a hash of its id); group k has its lights on
while the share is at least (k + 0.5) / GROUPS. With the residential profile that means: all lights
on from 16:00 to 22:00, a quarter of the buildings dark from 22:00, all dark from midnight to 06:00,
three quarters lit again from 06:00 until it is light outside.

So one light class = (EUReCA use, group): 3 uses x 4 groups = 12 classes, and every building's
windows follow its class. The same functions feed the database loader (load_window_lights.py) and
the checks in its README.

  python lights.py extract "Schedules_total (2).xlsx"   # rewrite eureca_lighting.csv from the workbook
  python lights.py summary                              # hours per state and changes per class
"""
from __future__ import annotations

import csv
import io
import sys
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
SCHEDULE_CSV = HERE / "eureca_lighting.csv"
WEATHER_DIR = HERE / "weather"   # git-ignored: the EPW is downloaded here

# Latest TMYx (typical meteorological year from 2011-2025 hourly records) for Torino on
# climate.onebuilding.org. Caselle airport (WMO 160590) is the reference station for Torino;
# Torino Aeritalia (160595) is the other one in the city area: pass --epw to use it.
EPW_ZIP_URL = ("https://climate.onebuilding.org/WMO_Region_6_Europe/ITA_Italy/PM_Piedmont/"
               "ITA_PM_Torino-Caselle.AP.160590_TMYx.2011-2025.zip")
EPW_NAME = "ITA_PM_Torino-Caselle.AP.160590_TMYx.2011-2025.epw"

LOCAL_TZ = ZoneInfo("Europe/Rome")
DAY_LUX = 1000.0   # outdoor global horizontal illuminance above which windows show daylight
GROUPS = 4

# CityGML bldg:function of the Torino buildings -> EUReCA archetype (sheet of Schedules_total.xlsx)
USES = {
    "residential building": "residential",
    "office building": "services",
    "building for education and research": "school",
}
USE_LABELS = {"residential": "homes", "services": "offices", "school": "education and research"}

# sRGB 0-255. Day: sky reflected in the glass; lit: warm indoor light; dark: unlit glass at night.
STATE_RGB = {"day": (168, 207, 232), "lit": (255, 201, 77), "dark": (30, 46, 82)}
STATE_LABELS = {"day": "daylight", "lit": "lights on", "dark": "lights off"}
DAY_TYPES = ("weekDay", "saturday", "sunday")   # Energy ADE ScheduleTypeValue codes

# EPW data columns (0-based) that go into the CityGML as Energy ADE WeatherData:
#   (EPW column, WeatherDataTypeValue, unit, description)
# directSolarIrradiance is on a horizontal surface in the Energy ADE, so it is GHI - DHI here
# (the EPW's own column is direct NORMAL irradiance).
EPW_FIELDS = [
    (6, "airTemperature", "degC", "dry bulb temperature"),
    (8, "humidity", "%", "relative humidity"),
    (13, "globalSolarIrradiance", "W/m2", "global horizontal irradiance (GHI)"),
    (None, "directSolarIrradiance", "W/m2", "direct horizontal irradiance = GHI - DHI"),
    (15, "diffuseSolarIrradiance", "W/m2", "diffuse horizontal irradiance (DHI)"),
    (12, "downwardTerrestrialRadiation", "W/m2", "horizontal infrared radiation from the sky"),
    (16, "daylightIlluminance", "lx", "global horizontal illuminance"),
    (21, "windSpeed", "m/s", "wind speed"),
    (20, "windDirection", "deg", "wind direction (0 = north, 90 = east)"),
    (22, "cloudiness", "okta", "total sky cover, EPW tenths x 0.8"),
]
EPW_COLUMN_NAMES = {6: "dry_bulb", 8: "rel_hum", 12: "ir_horiz", 13: "ghi", 14: "dni", 15: "dhi",
                    16: "gh_illum", 20: "wind_dir", 21: "wind_speed", 22: "total_sky_cover"}


# ---------------------------------------------------------------------------- weather
@dataclass
class Epw:
    path: Path
    city: str
    state: str
    country: str
    source: str
    wmo: str
    lat: float
    lon: float
    tz: float
    elevation: float
    comments: list[str]
    columns: dict[str, list[float]] = field(default_factory=dict)

    @property
    def utc_offset(self) -> timezone:
        return timezone(timedelta(hours=self.tz))

    def series(self, name: str) -> list[float]:
        if name == "direct_horiz":
            return [max(0.0, g - d) for g, d in zip(self.columns["ghi"], self.columns["dhi"])]
        if name == "total_sky_cover_okta":
            return [round(v * 0.8, 1) for v in self.columns["total_sky_cover"]]
        return self.columns[name]


def ensure_epw(path: Path | None = None) -> Path:
    """The EPW to use: `path` if given, else the Caselle TMYx in weather/, downloaded once."""
    if path is not None:
        return path
    target = WEATHER_DIR / EPW_NAME
    if not target.exists():
        WEATHER_DIR.mkdir(parents=True, exist_ok=True)
        print(f"downloading {EPW_ZIP_URL}", file=sys.stderr)
        with urllib.request.urlopen(EPW_ZIP_URL, timeout=60) as r:
            data = r.read()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            target.write_bytes(z.read(EPW_NAME))
    return target


def read_epw(path: Path) -> Epw:
    with open(path, newline="", encoding="latin-1") as f:
        rows = list(csv.reader(f))
    loc = rows[0]
    assert loc[0] == "LOCATION", f"{path} is not an EPW file"
    comments = [r[1] for r in rows[:8] if r and r[0].startswith("COMMENTS") and len(r) > 1]
    data = rows[8:]
    if len(data) != 8760:
        raise SystemExit(f"{path}: {len(data)} hourly rows, expected 8760 (one non-leap year)")
    epw = Epw(path=path, city=loc[1], state=loc[2], country=loc[3], source=loc[4], wmo=loc[5],
              lat=float(loc[6]), lon=float(loc[7]), tz=float(loc[8]), elevation=float(loc[9]), comments=comments)
    for col, name in EPW_COLUMN_NAMES.items():
        epw.columns[name] = [float(r[col]) for r in data]
    return epw


def year_start(epw: Epw, year: int) -> datetime:
    """EPW row i covers [start + i h, start + (i+1) h) in the file's local standard time."""
    if (year % 4 == 0 and year % 100 != 0) or year % 400 == 0:
        raise SystemExit(f"{year} is a leap year: the EPW has 8760 hours, pick a non-leap year")
    return datetime(year, 1, 1, tzinfo=epw.utc_offset)


def daylight(epw: Epw, lux: float = DAY_LUX) -> list[bool]:
    return [v >= lux for v in epw.columns["gh_illum"]]


# ---------------------------------------------------------------------------- schedules
def extract(xlsx: Path, out: Path = SCHEDULE_CSV) -> None:
    """Copy the Lighting and Occupancy columns of the three uses from EUReCA's workbook to a CSV.
    Rows are hour-ending as in the workbook: hour 1 = 00:00-01:00 local clock time."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    lines = []
    for use in sorted(set(USES.values())):
        rows = list(wb[use].iter_rows(values_only=True))
        hdr = rows[0]
        li, oc = hdr.index("Lighting"), hdr.index("Occupancy (Total)")
        assert rows[1][li] == "[W/m²]", rows[1][li]
        for d, dt in enumerate(DAY_TYPES):
            for h in range(24):
                r = rows[2 + d * 24 + h]
                lines.append((use, dt, h + 1, float(r[li]), float(r[oc])))
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["use", "day_type", "hour_ending", "lighting_W_m2", "occupancy_W_m2"])
        w.writerows(lines)
    print(f"{out}: {len(lines)} rows from {xlsx}")


def read_schedules(path: Path = SCHEDULE_CSV) -> dict[tuple[str, str, str], list[float]]:
    """{(use, quantity, day_type): 24 values}, quantity 'Lighting' or 'Occupancy (Total)';
    index h = the hour from h:00 to h+1:00."""
    out: dict[tuple[str, str, str], list[float]] = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            for q, col in (("Lighting", "lighting_W_m2"), ("Occupancy (Total)", "occupancy_W_m2")):
                out.setdefault((r["use"], q, r["day_type"]), [0.0] * 24)[int(r["hour_ending"]) - 1] = float(r[col])
    return out


def day_type(local: datetime) -> str:
    return {5: "saturday", 6: "sunday"}.get(local.weekday(), "weekDay")


# ---------------------------------------------------------------------------- classes
def class_id(use: str, group: int) -> str:
    return f"{use}_g{group + 1}"


def all_classes() -> list[tuple[str, str, int]]:
    """[(class id, use, group)] in a fixed order."""
    return [(class_id(u, g), u, g) for u in dict.fromkeys(USES.values()) for g in range(GROUPS)]


def group_of(building_number: int) -> int:
    """Group 0..GROUPS-1 of a building, from its numeric id (b_<n>): Knuth's multiplicative hash,
    so neighbouring ids do not fall in the same group."""
    return ((building_number * 2654435761) & 0xFFFFFFFF) * GROUPS >> 32


def light_share(sched, use: str, dtype: str, hour: int) -> float:
    lighting = [v for (u, q, _), vals in sched.items() if u == use and q == "Lighting" for v in vals]
    top = max(lighting) or 1.0
    return sched[(use, "Lighting", dtype)][hour] / top


def lights_on(share: float, group: int) -> bool:
    return share >= (group + 0.5) / GROUPS


def hourly_states(epw: Epw, sched, year: int, use: str, group: int, lux: float = DAY_LUX):
    """[(start of the hour, state)] for the 8760 hours of `year` (start times in the EPW's local
    standard time; the schedule is read in Europe/Rome clock time, so summer time shifts it)."""
    start = year_start(epw, year)
    light = daylight(epw, lux)
    out = []
    for i in range(8760):
        t = start + timedelta(hours=i)
        if light[i]:
            out.append((t, "day"))
            continue
        local = t.astimezone(LOCAL_TZ)
        share = light_share(sched, use, day_type(local), local.hour)
        out.append((t, "lit" if lights_on(share, group) else "dark"))
    return out


def keyframes(states) -> list[tuple[datetime, str]]:
    """Only the hours where the state changes, plus the end of the year (for a step series:
    each value holds until the next point)."""
    out = []
    for t, s in states:
        if not out or out[-1][1] != s:
            out.append((t, s))
    out.append((states[-1][0] + timedelta(hours=1), states[-1][1]))
    return out


def srgb01(state: str) -> tuple[float, float, float]:
    return tuple(round(c / 255, 4) for c in STATE_RGB[state])


def summary(epw_path: Path | None = None, year: int = 2026) -> None:
    epw = read_epw(ensure_epw(epw_path))
    sched = read_schedules()
    print(f"{epw.city} (WMO {epw.wmo}) {epw.lat}, {epw.lon}, UTC{epw.tz:+g}; {sum(daylight(epw))} daylight hours")
    for cid, use, g in all_classes():
        st = hourly_states(epw, sched, year, use, g)
        counts = {s: sum(1 for _, x in st if x == s) for s in STATE_RGB}
        print(f"  {cid:15s} {counts}  keyframes {len(keyframes(st))}")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "extract":
        extract(Path(sys.argv[2]))
    elif len(sys.argv) >= 2 and sys.argv[1] == "summary":
        summary(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    else:
        print(__doc__)
