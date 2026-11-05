"""Figures for torino_information_model_process.md. Run once, then the images stay."""

from pathlib import Path

import geopandas as gpd
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.colors import TwoSlopeNorm
from matplotlib.patches import Patch

root = Path("/home/matia/Desktop/ali/CIM_wizard/env_info_modeler/core_logic")
figdir = root / "report_figures"

plt.rcParams.update({
    "font.size": 11,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.grid": True,
    "grid.color": "#dddddd",
    "grid.linewidth": 0.6,
    "axes.axisbelow": True,
})
BLUE = "#2c6fbb"
ORANGE = "#d4652f"
GREY = "#8a8f98"


def save(figure, name):
    figure.savefig(figdir / name, dpi=140, bbox_inches="tight", facecolor="white")
    plt.close(figure)
    print("wrote", name)


def building_counts():
    uses = ["Residential", "Other use", "Unknown"]
    census = [36158, 26485, 0]
    dbgt = [49227, 17774, 3508]
    figure, axis = plt.subplots(figsize=(8.2, 4.4))
    positions = list(range(len(uses)))
    axis.bar([p - 0.18 for p in positions], census, width=0.36, color=BLUE, label="Census 2011, Torino sections")
    axis.bar([p + 0.18 for p in positions], dbgt, width=0.36, color=ORANGE, label="DBGT principal footprints")
    axis.set_xticks(positions, uses)
    axis.set_ylabel("Buildings")
    axis.set_title("Same city, two definitions of a building")
    axis.legend(frameon=False)
    axis.set_ylim(0, 58000)
    save(figure, "building_counts_by_use.png")


def periods():
    labels = [
        "before 1919", "1919–1945", "1946–1960", "1961–1970", "1971–1980",
        "1981–1990", "1991–2000", "2001–2005", "after 2005",
    ]
    census = [5178, 7516, 10146, 7522, 3349, 1080, 700, 432, 235]
    dbgt = [5852, 9429, 11699, 9342, 4314, 1587, 1232, 992, 2410]
    figure, axis = plt.subplots(figsize=(9.4, 4.6))
    positions = list(range(len(labels)))
    axis.bar([p - 0.18 for p in positions], census, width=0.36, color=BLUE, label="Census E8–E16")
    axis.bar([p + 0.18 for p in positions], dbgt, width=0.36, color=ORANGE, label="DBGT residential footprints")
    axis.set_xticks(positions, labels, rotation=35, ha="right")
    axis.set_ylabel("Residential buildings")
    axis.set_title("The gap is already there in the old stock, and it opens after 2005")
    axis.legend(frameon=False)
    save(figure, "residential_by_period.png")


def landuse():
    labels = [
        "residenziale", "industriale", "non conosciuto", "commerciale",
        "servizio pubblico", "commerciale – terziario", "scuola",
        "amministrativo", "luogo di culto", "ospedale", "the other 44 labels",
    ]
    counts = [49227, 4359, 3508, 2278, 1925, 1847, 1786, 900, 791, 530, 3358]
    colors = []
    for name in labels:
        if name == "residenziale":
            colors.append(ORANGE)
        elif name in ("non conosciuto", "the other 44 labels"):
            colors.append(GREY)
        else:
            colors.append(BLUE)
    figure, axis = plt.subplots(figsize=(8.4, 5.2))
    axis.barh(labels[::-1], counts[::-1], color=colors[::-1])
    axis.set_xlabel("Principal footprints")
    axis.set_title("One label per footprint. Residential is a single tag, not a share.")
    save(figure, "landuse_labels.png")


def torino_sections():
    zones = pd.read_csv(root / "census_zones.csv", usecols=["SEZ2011", "geometry"])
    zones["SEZ2011"] = zones["SEZ2011"].astype(str)
    zones = gpd.GeoDataFrame(
        zones,
        geometry=gpd.GeoSeries.from_wkt(zones["geometry"]),
        crs="EPSG:4326",
    )
    comparison = pd.read_csv(
        root / "census_zone_comparison.csv",
        usecols=[
            "SEZ2011",
            "share_without_address",
            "residential_footprints_minus_e3",
        ],
    )
    comparison["SEZ2011"] = comparison["SEZ2011"].astype(str)
    torino = zones[zones["SEZ2011"].str.startswith("1272")].merge(
        comparison, on="SEZ2011", how="left"
    )
    return torino.to_crs(32632)


def choropleth(frame, column, title, cmap, filename, diverging=False):
    figure, axis = plt.subplots(figsize=(7.2, 7.4))
    axis.set_axis_off()
    options = dict(
        ax=axis,
        column=column,
        linewidth=0.08,
        edgecolor="#f7f7f7",
        cmap=cmap,
        legend=True,
        missing_kwds={"color": "#eeeeee"},
    )
    if diverging:
        series = frame[column].dropna()
        limit = float(max(abs(series.min()), abs(series.max())))
        options["norm"] = TwoSlopeNorm(vmin=-limit, vcenter=0, vmax=limit)
    frame.plot(**options)
    axis.set_title(title, fontsize=12)
    save(figure, filename)


def footprint_use(buildings):
    colors = {"residential": "#d4652f", "other": "#2c6fbb", "unknown": "#c5c8ce"}
    figure, axis = plt.subplots(figsize=(7.2, 7.4))
    axis.set_axis_off()
    for name in ("other", "unknown", "residential"):
        part = buildings[buildings["use_group"] == name]
        part.plot(ax=axis, color=colors[name], linewidth=0)
    axis.legend(
        handles=[
            Patch(facecolor=colors["residential"], label="residential"),
            Patch(facecolor=colors["other"], label="any other label"),
            Patch(facecolor=colors["unknown"], label="unknown"),
        ],
        frameon=False,
        loc="lower left",
    )
    axis.set_title("Each footprint keeps one use tag")
    save(figure, "map_footprint_use.png")


def address_charts(addresses):
    order = [0.0, 0.2, 0.4, 0.5, 0.6, 0.7, 0.9, 1.0]
    counts = addresses["assignment_confidence"].value_counts().reindex(order).fillna(0)
    figure, axis = plt.subplots(figsize=(8.2, 4.2))
    axis.bar([f"{value:.1f}" for value in order], counts, color=BLUE)
    axis.set_xlabel("Assignment confidence")
    axis.set_ylabel("Civic numbers")
    axis.set_title("Most civic numbers are not sitting inside a single footprint")
    save(figure, "address_confidence.png")

    per_building = addresses.dropna(subset=["building_id"]).groupby("building_id").size()
    bins = {
        "0": 70583 - int(per_building.shape[0]),
        "1": int((per_building == 1).sum()),
        "2": int((per_building == 2).sum()),
        "3": int((per_building == 3).sum()),
        "4–5": int(per_building.between(4, 5).sum()),
        "6–10": int(per_building.between(6, 10).sum()),
        "more than 10": int((per_building > 10).sum()),
    }
    print("addresses per building", bins)
    figure, axis = plt.subplots(figsize=(8.2, 4.2))
    axis.bar(list(bins), list(bins.values()), color=ORANGE)
    axis.set_xlabel("Civic numbers on the footprint")
    axis.set_ylabel("Principal footprints")
    axis.set_title("Half the footprints have no civic number. A few have many doors.")
    save(figure, "addresses_per_building.png")


RULE_ORDER = [
    "inside the footprint",
    "under 5 m, no other building under 20 m",
    "under 5 m, no other building under 10 m",
    "under 5 m, no other building under 5 m",
    "under 10 m, no other building under 20 m",
    "under 10 m, no other building under 10 m",
    "under 20 m, no other building under 20 m",
    "no building under 30 m",
    "under 5 m, another building also under 5 m",
    "under 10 m, another building also under 10 m",
    "under 20 m, another building also under 20 m",
    "nearest building is 20 m to 30 m away",
]
RULE_SCORE = {
    "inside the footprint": 1.0,
    "under 5 m, no other building under 20 m": 1.0,
    "under 5 m, no other building under 10 m": 0.8,
    "under 5 m, no other building under 5 m": 0.6,
    "under 10 m, no other building under 20 m": 0.9,
    "under 10 m, no other building under 10 m": 0.7,
    "under 20 m, no other building under 20 m": 0.6,
    "no building under 30 m": 0.5,
}
SCORE_COLOR = {
    1.0: "#1a9850",
    0.9: "#66bd63",
    0.8: "#a6d96a",
    0.7: "#d9ef8b",
    0.6: "#fee08b",
    0.5: "#fdae61",
}


def band_rules(addresses):
    """Same eight rules as the last cells of address.ipynb. Gaps stay unscored."""
    import numpy as np

    distance = pd.to_numeric(addresses["distance_to_building_m"], errors="coerce")
    second = pd.to_numeric(addresses["second_distance_to_building_m"], errors="coerce")
    inside = distance.notna() & distance.le(1e-6)
    outside = distance.notna() & ~inside
    no_other_under_20 = second.isna() | second.ge(20)
    rules = RULE_ORDER
    masks = [
        inside,
        outside & distance.lt(5) & no_other_under_20,
        outside & distance.lt(5) & second.ge(10),
        outside & distance.lt(5) & second.ge(5),
        outside & distance.lt(10) & no_other_under_20,
        outside & distance.lt(10) & second.ge(10),
        outside & distance.lt(20) & no_other_under_20,
        distance.isna() | distance.ge(30),
        outside & distance.lt(5) & second.lt(5),
        outside & distance.lt(10) & second.lt(10),
        outside & distance.lt(20) & second.lt(20),
        outside & distance.ge(20) & distance.lt(30),
    ]
    chosen = np.select([mask.to_numpy() for mask in masks], rules, default="uncovered")
    scored = addresses.copy()
    scored["assignment_rule"] = chosen
    scored["rule_confidence"] = pd.Series(chosen).map(RULE_SCORE).to_numpy()
    return scored


def band_confidence_charts(addresses):
    counts = (
        addresses["assignment_rule"].value_counts().reindex(RULE_ORDER).fillna(0).astype(int)
    )
    colors = [SCORE_COLOR.get(RULE_SCORE.get(rule), GREY) for rule in RULE_ORDER]
    figure, axis = plt.subplots(figsize=(9.6, 6.2))
    axis.barh(RULE_ORDER[::-1], counts.to_numpy()[::-1], color=colors[::-1])
    axis.set_xlabel("Civic numbers")
    axis.set_title("Distance rules. Grey bars have no confidence yet.")
    save(figure, "band_rule_counts.png")
    print(counts.to_string())

    matched = addresses.dropna(subset=["building_id"])
    by_building = matched.groupby("building_id")["rule_confidence"]
    n_addresses = by_building.size()
    n_scored = by_building.count()
    distinct_scored = by_building.nunique(dropna=True)
    has_unscored = (n_addresses - n_scored) > 0
    distinct = distinct_scored + has_unscored.astype(int)
    minimum = by_building.min()
    maximum = by_building.max()
    print("footprints with an address", int(n_addresses.shape[0]))
    print("every address at 1.0", int(((distinct_scored == 1) & ~has_unscored & minimum.eq(1)).sum()))
    print("at least one address at 1.0", int(maximum.eq(1).sum()))
    print("more than one confidence, counting unscored", int((distinct > 1).sum()))
    print("only unscored addresses", int((n_scored == 0).sum()))


def plot_band_points(axis, points, markersize):
    """Draw the common high scores first, so an unscored point stays visible."""
    for score in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5):
        part = points[points["rule_confidence"].eq(score)]
        if len(part):
            part.plot(ax=axis, color=SCORE_COLOR[score], markersize=markersize, linewidth=0, zorder=2)
    missing = points[points["rule_confidence"].isna()]
    if len(missing):
        missing.plot(ax=axis, color=GREY, markersize=markersize, linewidth=0, zorder=3)


def band_legend():
    handles = [
        Patch(facecolor=SCORE_COLOR[score], label=f"{score:.1f}")
        for score in (1.0, 0.9, 0.8, 0.7, 0.6, 0.5)
    ]
    handles.append(Patch(facecolor=GREY, label="unscored"))
    return handles


def band_confidence_maps(addresses, buildings, sections):
    points = gpd.GeoDataFrame(
        addresses,
        geometry=gpd.points_from_xy(addresses["COORDINATA_X"], addresses["COORDINATA_Y"]),
        crs="EPSG:4326",
    ).to_crs(32632)
    figure, axis = plt.subplots(figsize=(7.2, 7.4))
    axis.set_axis_off()
    sections.plot(ax=axis, color="#f7f4ef", edgecolor="#d9d3c7", linewidth=0.15)
    plot_band_points(axis, points, markersize=0.55)
    axis.legend(handles=band_legend(), frameon=False, loc="lower left", title="confidence")
    axis.set_title("Civic numbers by the distance-rule confidence")
    save(figure, "map_band_confidence.png")

    x_mid = float(points.geometry.x.median())
    y_mid = float(points.geometry.y.median())
    window = points.cx[x_mid - 450 : x_mid + 450, y_mid - 450 : y_mid + 450]
    bounds = window.total_bounds
    local_buildings = buildings.cx[bounds[0] : bounds[2], bounds[1] : bounds[3]]
    figure, axis = plt.subplots(figsize=(7.2, 7.2))
    axis.set_axis_off()
    local_buildings.plot(ax=axis, color="#f3efe8", edgecolor="#b7b1a6", linewidth=0.4)
    plot_band_points(axis, window, markersize=18)
    axis.legend(handles=band_legend(), frameon=False, loc="lower left", title="confidence")
    axis.set_xlim(bounds[0], bounds[2])
    axis.set_ylim(bounds[1], bounds[3])
    axis.set_title("The same patch. Green is confidence 1. Grey has no score.")
    save(figure, "map_band_detail.png")
    print("detail points", len(window), "unscored", int(window["rule_confidence"].isna().sum()))


def address_maps(addresses, buildings, sections):
    points = gpd.GeoDataFrame(
        addresses,
        geometry=gpd.points_from_xy(addresses["COORDINATA_X"], addresses["COORDINATA_Y"]),
        crs="EPSG:4326",
    ).to_crs(32632)
    figure, axis = plt.subplots(figsize=(7.2, 7.4))
    axis.set_axis_off()
    sections.plot(ax=axis, color="#f7f4ef", edgecolor="#d9d3c7", linewidth=0.15)
    points.plot(
        ax=axis,
        column="assignment_confidence",
        cmap="viridis",
        markersize=0.5,
        linewidth=0,
        legend=True,
        vmin=0,
        vmax=1,
        alpha=0.85,
    )
    axis.set_title("Civic numbers coloured by how sure the match is")
    save(figure, "map_address_confidence.png")

    x_mid = float(points.geometry.x.median())
    y_mid = float(points.geometry.y.median())
    window = points.cx[x_mid - 450 : x_mid + 450, y_mid - 450 : y_mid + 450]
    bounds = window.total_bounds
    local_buildings = buildings.cx[bounds[0] : bounds[2], bounds[1] : bounds[3]]
    figure, axis = plt.subplots(figsize=(7.2, 7.2))
    axis.set_axis_off()
    local_buildings.plot(ax=axis, color="#f3efe8", edgecolor="#b7b1a6", linewidth=0.4)
    window.plot(
        ax=axis,
        column="assignment_confidence",
        cmap="viridis",
        markersize=16,
        linewidth=0.3,
        edgecolor="white",
        legend=True,
        vmin=0,
        vmax=1,
    )
    axis.set_xlim(bounds[0], bounds[2])
    axis.set_ylim(bounds[1], bounds[3])
    axis.set_title("A closer look: the number often sits outside the wall")
    save(figure, "map_address_detail.png")
    print("detail points", len(window), "buildings", len(local_buildings))


def main():
    building_counts()
    periods()
    landuse()
    sections = torino_sections()
    choropleth(
        sections,
        "residential_footprints_minus_e3",
        "DBGT residential footprints minus census E3, by section",
        "coolwarm",
        "map_residential_gap.png",
        diverging=True,
    )
    choropleth(
        sections,
        "share_without_address",
        "Share of footprints in the section with no civic number",
        "YlOrBr",
        "map_unaddressed_share.png",
    )
    buildings = pd.read_csv(root / "torino_buildings.csv", usecols=["categoria_uso", "geometry"])

    def use_group(value):
        if value == "residenziale":
            return "residential"
        if pd.isna(value) or value == "non conosciuto":
            return "unknown"
        return "other"

    buildings = gpd.GeoDataFrame(
        buildings,
        geometry=gpd.GeoSeries.from_wkt(buildings["geometry"]),
        crs="EPSG:4326",
    ).to_crs(32632)
    buildings["use_group"] = buildings["categoria_uso"].map(use_group)
    footprint_use(buildings)
    addresses = pd.read_csv(
        root / "addresses_with_buildings.csv",
        usecols=[
            "assignment_confidence",
            "building_id",
            "distance_to_building_m",
            "second_distance_to_building_m",
            "COORDINATA_X",
            "COORDINATA_Y",
        ],
    )
    address_charts(addresses)
    address_maps(addresses, buildings, sections)
    banded = band_rules(addresses)
    band_confidence_charts(banded)
    band_confidence_maps(banded, buildings, sections)


if __name__ == "__main__":
    main()
