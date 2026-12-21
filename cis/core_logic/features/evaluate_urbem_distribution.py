import pandas as pd


def evaluate_urbem_distribution(
    distributed: pd.DataFrame,
    catalogue: pd.DataFrame,
) -> pd.DataFrame:
    """Compare distributed mean, std, Q1, median and Q3 against the URBEM catalogue."""
    by_code = catalogue.set_index("archetype_code")
    metrics = [
        column.removesuffix(" mean value")
        for column in catalogue.columns
        if column.endswith(" mean value")
    ]
    rows = []
    for code, group in distributed.dropna(subset=["archetype_code"]).groupby("archetype_code"):
        for metric in metrics:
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
    if table.empty:
        return table
    for stat in ("mean", "std", "q1", "median", "q3"):
        catalogue_value = table[f"catalogue_{stat}"].astype(float)
        table[f"{stat}_rel_err"] = (
            table[f"distributed_{stat}"] - catalogue_value
        ) / catalogue_value.where(catalogue_value != 0)
    return table
