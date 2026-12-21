import numpy as np
import pandas as pd

from ._street_lamps import LIGHT_OFF, LIGHT_ON
from ._window_lights import DAY_LUX


def street_lamp_light_calendar(weather: pd.DataFrame, day_lux: float = DAY_LUX) -> pd.DataFrame:
    """When the street lamps are on: from dusk to dawn, as change points of a step series.

    On while the EPW outdoor illuminance is below `day_lux` (the same rule that turns the windows
    from daylight to night). Columns: time, state (on | off), r, g, b (the lamp head's emissive colour).
    """
    states = np.where(weather["gh_illum_lx"].to_numpy() >= day_lux, "off", "on")
    change = np.r_[True, states[1:] != states[:-1]]
    times = list(weather.index[change]) + [weather.index[-1] + pd.Timedelta(hours=1)]
    values = list(states[change]) + [states[-1]]
    calendar = pd.DataFrame({"time": times, "state": values})
    colour = {"on": LIGHT_ON, "off": LIGHT_OFF}
    calendar[["r", "g", "b"]] = pd.DataFrame(calendar["state"].map(colour).tolist(), index=calendar.index)
    return calendar
