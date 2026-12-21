import matplotlib.pyplot as plt
import pandas as pd

from ._transit import MODE_COLOURS


def plot_transit_service(line_dynamizers: list[dict], top: int = 8, moment=None):
    """Vehicles in service through the day for the busiest lines (the series of the line Dynamizers),
    one step line per line in its mode's colour; `moment` draws a vertical marker. Returns the figure."""
    busiest = sorted(line_dynamizers, key=lambda d: -d["attributes"]["peakVehicles"])[:top]
    fig, ax = plt.subplots(figsize=(12, 4.5))
    styles = ["-", "--", ":", "-."]
    for k, dynamizer in enumerate(busiest):
        times = [p[0].tz_convert("Europe/Rome").tz_localize(None) for p in dynamizer["points"]]
        values = [p[1] for p in dynamizer["points"]]
        attributes = dynamizer["attributes"]
        ax.step(times, values, where="post", color=MODE_COLOURS.get(attributes["mode"], "#333"),
                linestyle=styles[k % len(styles)], linewidth=1.8, label=f"{attributes['mode']} {attributes['line']}")
    if moment is not None:
        ax.axvline(pd.Timestamp(moment).tz_convert("Europe/Rome").tz_localize(None), color="#222", linewidth=1, linestyle=":")
    ax.set_ylabel("vehicles in service")
    ax.set_title("Timetable: vehicles in service per line through the day (the line Dynamizers' series)")
    ax.legend(ncol=4, fontsize=8)
    ax.grid(alpha=0.3)
    fig.autofmt_xdate()
    fig.tight_layout()
    return fig
