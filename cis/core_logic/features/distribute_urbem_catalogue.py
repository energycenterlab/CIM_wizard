import numpy as np
import pandas as pd

from .assign_urbem_archetypes import assign_urbem_archetypes

QUARTILES = ("Q1 (first quartile)", "median value", "Q3 (third quartile)")


def _sample_from_quartiles(q1, median, q3, mean, size, rng, lower_bound=0.0):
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
    for number, (start, end) in enumerate([(low, q1), (q1, median), (median, q3)]):
        chosen = piece == number
        values[chosen] = start + (end - start) * fraction[chosen]
    tail = piece == 3
    values[tail] = q3 + rng.exponential(scale, tail.sum())
    return values


def distribute_urbem_catalogue(
    buildings: pd.DataFrame,
    catalogue: pd.DataFrame,
    seed: int = 0,
    max_single_house_floors: int = 2,
) -> pd.DataFrame:
    """Distribute URBEM catalogue metrics to buildings (quartiles+mean sampling or mean)."""
    rng = np.random.default_rng(seed)
    out = assign_urbem_archetypes(buildings, seed=seed, max_single_house_floors=max_single_house_floors)
    by_code = catalogue.set_index("archetype_code")
    metrics = [
        column.removesuffix(" mean value")
        for column in catalogue.columns
        if column.endswith(" mean value")
    ]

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
                columns[metric].loc[index] = _sample_from_quartiles(q1, median, q3, mean, len(index), rng)
                columns[metric + "_method"].loc[index] = "sampled_from_catalogue_quartiles"
            elif pd.notna(mean):
                columns[metric].loc[index] = mean
                columns[metric + "_method"].loc[index] = "catalogue_mean"

    return pd.concat([out, pd.DataFrame(columns)], axis=1)
