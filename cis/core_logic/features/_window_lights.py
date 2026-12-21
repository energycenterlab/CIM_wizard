"""Window light states from an EPW weather file and EUReCA lighting schedules.

From cim-database/dynamizer/windows/lights.py (the window Dynamizers on 3DCityDB 65432):
every hour a building's windows are

  day    light blue   outdoor global horizontal illuminance >= DAY_LUX (EPW)
  lit    yellow       dark outside and the building's lights are on
  dark   dark blue    dark outside and the lights are off

"Lights on" reads EUReCA's hourly lighting power (W/m2) of the building's use as the share of
buildings with the lights on (the use's maximum = all of them), in Europe/Rome clock time and by day
type. Each building is in one of GROUPS groups; group k is lit while the share >= (k + 0.5) / GROUPS.
"""
from __future__ import annotations

from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Europe/Rome")
DAY_LUX = 1000.0
GROUPS = 4
# building use (pipeline building_type / DBGT landuse) -> EUReCA schedule sheet
USES = {"residential": "residential", "residenziale": "residential",
        "office": "services", "services": "services", "educational": "school", "school": "school"}
STATE_RGB = {"day": (168, 207, 232), "lit": (255, 201, 77), "dark": (30, 46, 82)}
STATE_LABELS = {"day": "daylight", "lit": "lights on", "dark": "lights off"}
EPW_COLUMNS = {6: "dry_bulb_C", 8: "rel_hum_pct", 12: "ir_horiz_W_m2", 13: "ghi_W_m2", 14: "dni_W_m2",
               15: "dhi_W_m2", 16: "gh_illum_lx", 20: "wind_dir_deg", 21: "wind_speed_m_s", 22: "total_sky_cover"}


def hex_of(state: str) -> str:
    return "#{:02x}{:02x}{:02x}".format(*STATE_RGB[state])


def rgb01(state: str) -> tuple[float, float, float]:
    return tuple(round(c / 255, 4) for c in STATE_RGB[state])


def class_id(use: str, group: int) -> str:
    return f"{use}_g{group + 1}"
