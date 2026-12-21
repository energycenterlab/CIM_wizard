import pandas as pd

from ._window_lights import LOCAL_TZ, STATE_LABELS


def window_states_at(buildings: pd.DataFrame, calendar: pd.DataFrame, when) -> pd.DataFrame:
    """Window state and colour of every building at one moment.

    `when` is a timestamp or text ('2025-11-20 18:30'); without a time zone it is Torino clock time.
    The state is the last change point of the building's `window_light_class` at or before `when`
    (`calendar` from `window_light_calendar`). Adds `window_state` (day | lit | dark),
    `window_state_label` and `window_hex`.
    """
    moment = pd.Timestamp(when)
    moment = moment.tz_localize(LOCAL_TZ) if moment.tzinfo is None else moment
    current = (
        calendar.loc[calendar["time"] <= moment]
        .sort_values("time")
        .groupby("light_class")[["state", "hex"]]
        .last()
    )
    result = buildings.copy()
    result["window_state"] = result["window_light_class"].map(current["state"])
    result["window_state_label"] = result["window_state"].map(STATE_LABELS)
    result["window_hex"] = result["window_light_class"].map(current["hex"])
    return result
