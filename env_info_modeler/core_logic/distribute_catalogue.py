"""Give each building values drawn from the URBEM archetype catalogue.

A building gets an archetype from its use, subtype and construction period.
For a catalogue metric with Q1, median and Q3, the values handed to the
buildings of one archetype are drawn so those three quartiles match the
catalogue and the upper tail brings the mean to the catalogue mean. A metric
with only a mean gets that mean. Anything the building data cannot place
stays null.
"""

import re

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

QUARTILES = ("Q1 (first quartile)", "median value", "Q3 (third quartile)")

# BDTRE landuse_category -> catalogue building_type. Unlisted uses get none.
OFFICE_USES = {
    "amministrativo",
    "amministrativo - sede regione",
    "amministrativo - sede ambasciata o consolato",
    "commerciale - terziario",
}

# Catalogue period labels as year spans. Open ends are closed at 1800 / 2100.
CATALOGUE_PERIODS = {
    "-1930": (1800, 1930),
    "1931-1940": (1931, 1940),
    "1941-1950": (1941, 1950),
    "1951-1960": (1951, 1960),
    "1961-1970": (1961, 1970),
    "1971-1980": (1971, 1980),
    "1981-1990": (1981, 1990),
    "1991-2000": (1991, 2000),
    "2001-2010": (2001, 2010),
    "2011-": (2011, 2100),
}

CODE_PREFIX = {
    ("residential", "apartment_block"): "RES_APPBLOCK",
    ("residential", "single_house"): "RES_SINGLE",
    ("office", None): "OFF",
    ("educational", None): "EDUC",
}


def building_type(landuse):
    if landuse == "residenziale":
        return "residential"
    if landuse in OFFICE_USES:
        return "office"
    if isinstance(landuse, str) and landuse.startswith("servizi - istruzione"):
        return "educational"
    return None


def bdtre_years(label):
    """'1919 - 1945' -> (1919, 1945); '2013' -> (2013, 2013); unknown -> None."""
    if not isinstance(label, str):
        return None
    if label.startswith("1918"):
        return (1800, 1918)
    years = [int(year) for year in re.findall(r"\d{4}", label)]
    if not years:
        return None
    return (years[0], years[-1])


def period_weights(label):
    """Share of a BDTRE period's years that falls in each catalogue period."""
    span = bdtre_years(label)
    if span is None:
        return {}
    start, end = span
    weights = {}
    for period, (period_start, period_end) in CATALOGUE_PERIODS.items():
        overlap = min(end, period_end) - max(start, period_start) + 1
        if overlap > 0:
            weights[period] = overlap
    total = sum(weights.values())
    return {period: years / total for period, years in weights.items()}


def leading_floor_count(raw):
    """'5+1' -> 5, '2/1' -> 2, '' -> NaN."""
    match = re.match(r"\s*(\d+)", str(raw))
    return float(match.group(1)) if match else np.nan


def assign_archetypes(buildings, rng, max_single_house_floors=2):
    """One row per building: type, subtype, catalogue period, archetype_code.

    A residential building with at most `max_single_house_floors` floors is a
    single house, otherwise an apartment block; with no floor count its
    subtype stays null. A BDTRE period that spans several catalogue periods
    is split at random, weighted by the years each one covers.
    """
    out = pd.DataFrame(index=buildings.index)
    out["building_id"] = buildings["building_id"]
    out["building_type"] = buildings["landuse_category"].map(building_type)

    floors = buildings["floor_count_raw"].map(leading_floor_count)
    residential = out["building_type"] == "residential"
    out["building_subtype"] = None
    out.loc[residential & (floors <= max_single_house_floors), "building_subtype"] = "single_house"
    out.loc[residential & (floors > max_single_house_floors), "building_subtype"] = "apartment_block"

    out["catalogue_period"] = None
    out["catalogue_period_method"] = None
    for label, index in buildings.groupby("construction_period", dropna=False).groups.items():
        weights = period_weights(label)
        if not weights:
            continue
        periods = list(weights)
        if len(periods) == 1:
            out.loc[index, "catalogue_period"] = periods[0]
            out.loc[index, "catalogue_period_method"] = "bdtre_period_inside"
        else:
            out.loc[index, "catalogue_period"] = rng.choice(
                periods, size=len(index), p=list(weights.values())
            )
            out.loc[index, "catalogue_period_method"] = "bdtre_period_split_by_years"

    def code(row):
        subtype = row["building_subtype"] if row["building_type"] == "residential" else None
        prefix = CODE_PREFIX.get((row["building_type"], subtype))
        if prefix is None or row["catalogue_period"] is None:
            return None
        return f"{prefix}_{row['catalogue_period']}_E_PIE"

    out["archetype_code"] = out.apply(code, axis=1)
    return out


def sample_from_quartiles(q1, median, q3, mean, size, rng, lower_bound=0.0):
    """Draw `size` values whose Q1, median and Q3 are the given ones.

    Between Q1 and Q3 the values are uniform on [Q1, median] and
    [median, Q3]. Below Q1 they are uniform down to
    max(lower_bound, Q1 - 2 * (median - Q1)). Above Q3 they are Q3 plus an
    exponential tail whose scale makes the expected mean equal `mean`. When
    `mean` is missing or too small for a positive scale, the scale is
    Q3 - median and the mean is not matched.
    """
    low = max(lower_bound, q1 - 2 * (median - q1))
    scale = np.nan
    if pd.notna(mean):
        scale = 4 * mean - (low + q1) / 2 - (q1 + median) / 2 - (median + q3) / 2 - q3
    if not scale > 0:
        scale = q3 - median

    u = rng.random(size)
    values = np.empty(size)
    piece = np.minimum((u * 4).astype(int), 3)
    fraction = u * 4 - piece
    edges = [(low, q1), (q1, median), (median, q3)]
    for number, (start, end) in enumerate(edges):
        chosen = piece == number
        values[chosen] = start + (end - start) * fraction[chosen]
    tail = piece == 3
    values[tail] = q3 + rng.exponential(scale, tail.sum())
    return values


def catalogue_metrics(catalogue):
    return [column.removesuffix(" mean value") for column in catalogue.columns if column.endswith(" mean value")]


def distribute_catalogue(buildings, catalogue, seed=0, max_single_house_floors=2):
    """Archetype columns plus one value and one `_method` column per metric."""
    rng = np.random.default_rng(seed)
    out = assign_archetypes(buildings, rng, max_single_house_floors)
    by_code = catalogue.set_index("archetype_code")
    metrics = catalogue_metrics(catalogue)

    columns = {}
    for metric in metrics:
        columns[metric] = pd.Series(np.nan, index=out.index)
        columns[metric + "_method"] = pd.Series(None, index=out.index, dtype=object)

    for code, index in out.groupby("archetype_code").groups.items():
        if code not in by_code.index:
            continue
        row = by_code.loc[code]
        for metric in metrics:
            mean = row[f"{metric} mean value"]
            q1, median, q3 = (row.get(f"{metric} {stat}", np.nan) for stat in QUARTILES)
            if pd.notna([q1, median, q3]).all() and q1 <= median <= q3:
                columns[metric].loc[index] = sample_from_quartiles(q1, median, q3, mean, len(index), rng)
                columns[metric + "_method"].loc[index] = "sampled_from_catalogue_quartiles"
            elif pd.notna(mean):
                columns[metric].loc[index] = mean
                columns[metric + "_method"].loc[index] = "catalogue_mean"

    return pd.concat([out, pd.DataFrame(columns)], axis=1)


def evaluate_distribution(distributed, catalogue):
    """Catalogue vs distributed mean, std, Q1, median, Q3 per archetype and metric.

    Only sampled metrics are listed; a metric given as a constant mean has
    nothing to compare. `*_rel_err` is (distributed - catalogue) / catalogue.
    """
    by_code = catalogue.set_index("archetype_code")
    rows = []
    for code, group in distributed.dropna(subset=["archetype_code"]).groupby("archetype_code"):
        for metric in catalogue_metrics(catalogue):
            sampled = group.loc[group[metric + "_method"] == "sampled_from_catalogue_quartiles", metric]
            if sampled.empty:
                continue
            row = by_code.loc[code]
            rows.append({
                "archetype_code": code,
                "metric": metric,
                "uom": row.get(f"{metric} uom"),
                "buildings": len(sampled),
                "catalogue_mean": row[f"{metric} mean value"],
                "distributed_mean": sampled.mean(),
                "catalogue_std": row.get(f"{metric} standard deviation"),
                "distributed_std": sampled.std(),
                "catalogue_q1": row[f"{metric} Q1 (first quartile)"],
                "distributed_q1": sampled.quantile(0.25),
                "catalogue_median": row[f"{metric} median value"],
                "distributed_median": sampled.median(),
                "catalogue_q3": row[f"{metric} Q3 (third quartile)"],
                "distributed_q3": sampled.quantile(0.75),
            })
    table = pd.DataFrame(rows)
    for stat in ("mean", "std", "q1", "median", "q3"):
        catalogue_value = table[f"catalogue_{stat}"].astype(float)
        table[f"{stat}_rel_err"] = (table[f"distributed_{stat}"] - catalogue_value) / catalogue_value.where(catalogue_value != 0)
    return table


def plot_distribution(distributed, catalogue, metric, log_scale=False):
    """Box per archetype of the distributed values, with the catalogue
    quartiles (red ticks) and catalogue mean (black diamond) on top."""
    sampled = distributed[distributed[metric + "_method"] == "sampled_from_catalogue_quartiles"]
    codes = sorted(sampled["archetype_code"].unique())
    by_code = catalogue.set_index("archetype_code")

    figure, axis = plt.subplots(figsize=(max(8, len(codes) * 0.45), 5))
    axis.boxplot(
        [sampled.loc[sampled["archetype_code"] == code, metric] for code in codes],
        showfliers=False, showmeans=True, widths=0.6,
        meanprops={"marker": "o", "markerfacecolor": "white", "markeredgecolor": "tab:blue"},
    )
    positions = np.arange(1, len(codes) + 1)
    for stat in QUARTILES:
        axis.scatter(positions, [by_code.loc[code, f"{metric} {stat}"] for code in codes],
                     marker="_", s=300, color="red", zorder=3)
    axis.scatter(positions, [by_code.loc[code, f"{metric} mean value"] for code in codes],
                 marker="D", s=25, color="black", zorder=3, label="catalogue mean")
    axis.scatter([], [], marker="_", s=300, color="red", label="catalogue Q1 / median / Q3")
    axis.set_xticks(positions)
    axis.set_xticklabels([code.removesuffix("_E_PIE") for code in codes], rotation=70, ha="right")
    uom = by_code[f"{metric} uom"].dropna()
    axis.set_ylabel(f"{metric} [{uom.iloc[0]}]" if len(uom) else metric)
    if log_scale:
        axis.set_yscale("log")
    axis.set_title(f"{metric}: distributed (box, whiskers 1.5 IQR) vs catalogue")
    axis.legend(loc="upper left")
    figure.tight_layout()
    return figure
