import pandas as pd

from ._sampling import deterministic_uniform, weighted_pick


def assign_system_distribution(
    buildings: pd.DataFrame,
    tables: dict[str, pd.DataFrame],
    random_seed: int = 42,
) -> pd.DataFrame:
    """Sample heating system type, energy carrier and DHW system per building."""
    result = buildings.copy()
    distributions = tables["system_distributions"]
    variables = ["heating_system_type", "energy_carrier", "dhw_system"]

    lookup = {
        key: (rows["category"].tolist(), rows["probability"].tolist(), rows["method"].iloc[0])
        for key, rows in distributions.groupby(["variable", "building_class", "period_id"])
    }

    for variable in variables:
        values = []
        methods = []
        for building_id, period_id, building_class in zip(
            result["building_id"], result["archetype_period_id"], result["archetype_class"]
        ):
            entry = lookup.get((variable, building_class, period_id))
            if entry is None and not pd.isna(period_id):
                entry = lookup.get((variable, building_class, "ALL"))
            if entry is None:
                values.append(None)
                methods.append(None)
                continue
            categories, probabilities, method = entry
            draw = deterministic_uniform(random_seed, building_id, variable)
            values.append(weighted_pick(categories, probabilities, draw))
            methods.append(method)
        result[variable] = values
        result[f"{variable}_method"] = methods
    return result
