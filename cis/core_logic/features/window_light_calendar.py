from collections.abc import Iterable

import numpy as np
import pandas as pd

from ._window_lights import DAY_LUX, GROUPS, LOCAL_TZ, class_id, hex_of, rgb01

DAY_TYPES = {5: "saturday", 6: "sunday"}


def window_light_calendar(
    weather: pd.DataFrame,
    lighting: pd.DataFrame,
    light_classes: Iterable[str] | None = None,
    groups: int = GROUPS,
    day_lux: float = DAY_LUX,
) -> pd.DataFrame:
    """Hourly window state of every light class for the weather's year, as change points.

    `weather` from `load_epw_weather`, `lighting` from `load_eureca_lighting`. Day while the EPW
    illuminance >= `day_lux`; otherwise lit or dark from the use's lighting share at that local
    clock hour and day type (see `assign_window_light_classes`). Only the hours where a class changes
    state are kept, plus the end of the year: a step series (each value holds until the next one),
    the data of the window Dynamizers. Columns: light_class, time, state, hex, r, g, b.
    """
    daylight = weather["gh_illum_lx"].to_numpy() >= day_lux
    local = weather.index.tz_convert(LOCAL_TZ)
    day_type = np.array([DAY_TYPES.get(d, "weekDay") for d in local.dayofweek])
    hour = local.hour.to_numpy()
    wanted = set(light_classes) if light_classes is not None else None
    rows = []
    for use, schedule in lighting.groupby("use"):
        top = schedule["lighting_W_m2"].max() or 1.0
        share_of = {(r.day_type, r.hour_ending - 1): r.lighting_W_m2 / top for r in schedule.itertuples()}
        share = np.array([share_of[(d, h)] for d, h in zip(day_type, hour)])
        for group in range(groups):
            cls = class_id(use, group)
            if wanted is not None and cls not in wanted:
                continue
            states = np.where(daylight, "day", np.where(share >= (group + 0.5) / groups, "lit", "dark"))
            change = np.r_[True, states[1:] != states[:-1]]
            times = list(weather.index[change]) + [weather.index[-1] + pd.Timedelta(hours=1)]
            values = list(states[change]) + [states[-1]]
            rows += [{"light_class": cls, "time": t, "state": s} for t, s in zip(times, values)]
    calendar = pd.DataFrame(rows)
    calendar["hex"] = calendar["state"].map(hex_of)
    calendar[["r", "g", "b"]] = pd.DataFrame(calendar["state"].map(rgb01).tolist(), index=calendar.index)
    return calendar
