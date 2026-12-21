import pandas as pd

from ._sampling import deterministic_uniform, weighted_pick

METHOD = "episcope distribution"


def assign_performance_cluster(
    buildings: pd.DataFrame,
    tables: dict[str, pd.DataFrame],
    random_seed: int = 42,
) -> pd.DataFrame:
    """Sample a performance level (wall U band, window type, heat generator) per building."""
    result = buildings.copy()
    clusters = tables["performance_clusters"].copy()
    clusters["period_ids"] = clusters["period_ids"].str.split(";")
    clusters = clusters.explode("period_ids")

    assigned = ["performance_level", "u_wall_min", "u_wall_max", "window_type", "heat_generator"]
    lookup = {
        period_id: (rows[assigned].to_dict("records"), rows["share"].tolist())
        for period_id, rows in clusters.groupby("period_ids")
    }

    picked_rows = []
    for building_id, period_id in zip(result["building_id"], result["archetype_period_id"]):
        if period_id not in lookup:
            picked_rows.append({column: None for column in assigned})
            continue
        levels, shares = lookup[period_id]
        draw = deterministic_uniform(random_seed, building_id, "performance_level")
        picked_rows.append(weighted_pick(levels, shares, draw))

    picked = pd.DataFrame(picked_rows, index=result.index)
    for column in assigned:
        result[f"cluster_{column}"] = picked[column]
        result[f"cluster_{column}_method"] = METHOD
    return result
