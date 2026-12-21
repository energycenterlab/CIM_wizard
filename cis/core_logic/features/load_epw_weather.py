import csv
from pathlib import Path

import pandas as pd

from ._window_lights import EPW_COLUMNS


def load_epw_weather(epw_path: str | Path, year: int = 2025) -> pd.DataFrame:
    """Hourly EnergyPlus weather (EPW) as a DataFrame of 8760 rows, indexed by the start of each hour.

    EPW rows are in the file's local standard time (Torino: UTC+1); row i covers
    [1 Jan `year` + i h, + 1 h). `year` must not be a leap year. Columns: dry_bulb_C, rel_hum_pct,
    ghi_W_m2, dni_W_m2, dhi_W_m2, gh_illum_lx (outdoor illuminance, decides day or night), ir_horiz_W_m2,
    wind_speed_m_s, wind_dir_deg, total_sky_cover. `attrs` keep the station: city, wmo, lat, lon, tz,
    elevation, source and file name.
    """
    if (year % 4 == 0 and year % 100 != 0) or year % 400 == 0:
        raise ValueError(f"{year} is a leap year: the EPW has 8760 hours, pick a non-leap year")
    with open(epw_path, newline="", encoding="latin-1") as handle:
        rows = list(csv.reader(handle))
    location = rows[0]
    if location[0] != "LOCATION":
        raise ValueError(f"{epw_path} is not an EPW file")
    data = rows[8:]
    if len(data) != 8760:
        raise ValueError(f"{epw_path}: {len(data)} hourly rows, expected 8760")
    tz_hours = float(location[8])
    index = pd.date_range(f"{year}-01-01", periods=8760, freq="h", tz=f"Etc/GMT{-int(tz_hours):+d}")
    weather = pd.DataFrame({name: [float(r[col]) for r in data] for col, name in EPW_COLUMNS.items()}, index=index)
    weather.index.name = "hour_start"
    weather.attrs = {"city": location[1], "country": location[3], "source": location[4], "wmo": location[5],
                     "lat": float(location[6]), "lon": float(location[7]), "tz": tz_hours,
                     "elevation": float(location[9]), "file": Path(epw_path).name, "year": year}
    return weather
