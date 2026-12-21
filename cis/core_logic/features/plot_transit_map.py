import math

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

from ._transit import ATTRIBUTION, MODE_COLOURS


def plot_transit_map(network: dict, vehicles=None, buildings=None, title: str | None = None, extent=None):
    """Map of the draped transit network: route variants by mode (metro dashed, it runs underground),
    tram tracks, stops (shelter or pole), metro stations and entrances, and vehicles as arrows pointing
    where they go, labelled with their line. `extent` = (x0, y0, x1, y1) in EPSG:32632. Returns the figure."""
    fig, ax = plt.subplots(figsize=(10, 10))
    if buildings is not None:
        gpd.GeoSeries(buildings, crs="EPSG:32632").plot(ax=ax, color="#ece6da", edgecolor="#cfc5b3", linewidth=0.3)
    tram = network.get("tram_tracks")
    if tram is not None and len(tram):
        tram.plot(ax=ax, color="#7d746a", linewidth=2.2, alpha=0.5)
    routes = network["routes"]
    for mode in ("bus", "tram", "metro"):
        part = routes.loc[routes["mode"].eq(mode)]
        if len(part):
            gpd.GeoSeries(part["clipped"].to_numpy(), crs="EPSG:32632").plot(
                ax=ax, color=MODE_COLOURS[mode], linewidth=2.4 if mode == "metro" else 0.9,
                linestyle="--" if mode == "metro" else "-", alpha=0.9 if mode == "metro" else 0.6)
    stops = network["stops"]
    for proto, marker in (("proto_stop_shelter", "s"), ("proto_stop_pole", "o")):
        part = stops.loc[stops["prototype"].eq(proto)]
        ax.scatter(part.geometry.x, part.geometry.y, s=14, marker=marker, facecolor="white", edgecolor="#333", linewidth=0.7, zorder=4)
    stations = network.get("stations")
    if stations is not None and len(stations):
        ax.scatter(stations.geometry.x, stations.geometry.y, s=110, marker="s", color=MODE_COLOURS["metro"], zorder=5)
        for s in stations.itertuples(index=False):
            ax.annotate(s.stop_name.replace("METRO ", "M "), (s.geometry.x, s.geometry.y), xytext=(6, 6),
                        textcoords="offset points", fontsize=8, color=MODE_COLOURS["metro"], weight="bold")
    entrances = network.get("entrances")
    if entrances is not None and len(entrances):
        ax.scatter(entrances.geometry.x, entrances.geometry.y, s=12, marker="^", color="#8b0000", zorder=5)
    if vehicles is not None and len(vehicles):
        for v in vehicles.itertuples(index=False):
            angle = math.radians(v.heading_deg) if v.heading_deg == v.heading_deg else 0.0
            dx, dy = 25 * math.sin(angle), 25 * math.cos(angle)
            colour = MODE_COLOURS.get(v.mode, "#333")
            ax.annotate("", xy=(v.x + dx, v.y + dy), xytext=(v.x, v.y),
                        arrowprops=dict(arrowstyle="-|>", color=colour, lw=2.0, mutation_scale=14), zorder=6)
            ax.annotate(str(v.short_name), (v.x, v.y), xytext=(-4, -10), textcoords="offset points", fontsize=7,
                        color=colour, weight="bold", zorder=7)
    if extent is not None:
        ax.set_xlim(extent[0], extent[2])
        ax.set_ylim(extent[1], extent[3])
    handles = [Line2D([], [], color=MODE_COLOURS[m], lw=2.4 if m == "metro" else 1.4, ls="--" if m == "metro" else "-",
                      label=f"{m} routes") for m in ("metro", "tram", "bus")]
    handles += [Line2D([], [], color="#7d746a", lw=2.2, alpha=0.5, label="tram tracks (OSM)"),
                Line2D([], [], marker="s", ls="", mfc="white", mec="#333", label="stop with shelter"),
                Line2D([], [], marker="o", ls="", mfc="white", mec="#333", label="stop pole"),
                Line2D([], [], marker="s", ls="", color=MODE_COLOURS["metro"], label="metro station (rail level)"),
                Line2D([], [], marker="^", ls="", color="#8b0000", label="metro entrance")]
    if vehicles is not None and len(vehicles):
        handles.append(Line2D([], [], marker=r"$\rightarrow$", ls="", color="#333", markersize=12, label="vehicle (line, heading)"))
    ax.legend(handles=handles, loc="upper right", fontsize=8, framealpha=0.9)
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(title or "GTT network")
    fig.text(0.01, 0.01, ATTRIBUTION + "; tracks and entrances © OpenStreetMap contributors (ODbL)", fontsize=7, color="#555")
    fig.tight_layout()
    return fig
