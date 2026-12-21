import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch

from ._window_lights import LOCAL_TZ, STATE_LABELS, STATE_RGB


def plot_window_light_calendar(calendar: pd.DataFrame, weeks: dict[str, str], lamp_calendar: pd.DataFrame | None = None):
    """Hour-by-hour window colour of every light class over one week per panel.

    `calendar` from `window_light_calendar`; `weeks` maps a panel title to its first day
    ('winter week': '2025-01-13'). With `lamp_calendar` (`street_lamp_light_calendar`) a last row
    shows when the street lamps are on. Hours are Torino clock time. Returns the figure.
    """
    classes = sorted(calendar["light_class"].unique())
    rows = classes + (["street lamps"] if lamp_calendar is not None else [])
    fig, axes = plt.subplots(len(weeks), 1, figsize=(13, (0.3 * len(rows) + 1.1) * len(weeks)), squeeze=False)
    lamp_rgb = {"on": (255, 219, 153), "off": (60, 60, 60)}
    for ax, (title, first_day) in zip(axes[:, 0], weeks.items()):
        hours = pd.date_range(pd.Timestamp(first_day, tz=LOCAL_TZ), periods=7 * 24, freq="h")
        image = []
        for cls in classes:
            steps = calendar.loc[calendar["light_class"].eq(cls), ["time", "state"]].sort_values("time")
            steps["time"] = steps["time"].dt.tz_convert(LOCAL_TZ)
            state = pd.merge_asof(pd.DataFrame({"time": hours}), steps, on="time")["state"]
            image.append([STATE_RGB[s] for s in state])
        if lamp_calendar is not None:
            steps = lamp_calendar[["time", "state"]].sort_values("time")
            steps["time"] = steps["time"].dt.tz_convert(LOCAL_TZ)
            state = pd.merge_asof(pd.DataFrame({"time": hours}), steps, on="time")["state"]
            image.append([lamp_rgb[s] for s in state])
        ax.imshow(np.array(image) / 255, aspect="auto", extent=(0, len(hours), len(rows), 0), interpolation="nearest")
        ax.set_yticks(np.arange(len(rows)) + 0.5, rows, fontsize=8)
        ax.set_xticks(np.arange(0, len(hours), 6), [f"{t:%a %H}h" if t.hour == 0 else f"{t:%H}" for t in hours[::6]], fontsize=7)
        for x in range(24, len(hours), 24):
            ax.axvline(x, color="white", linewidth=1)
        ax.set_title(f"{title} (from {first_day}, Torino clock time)")
    handles = [Patch(facecolor=np.array(STATE_RGB[s]) / 255, label=STATE_LABELS[s]) for s in STATE_RGB]
    if lamp_calendar is not None:
        handles.append(Patch(facecolor=np.array(lamp_rgb["on"]) / 255, label="street lamps on"))
    fig.legend(handles=handles, loc="lower center", ncol=len(handles))
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    return fig
