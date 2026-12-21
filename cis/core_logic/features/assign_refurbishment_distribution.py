import pandas as pd

from ._sampling import deterministic_uniform, weighted_pick

METHOD = "episcope distribution"


def assign_refurbishment_distribution(
    buildings: pd.DataFrame,
    tables: dict[str, pd.DataFrame],
    random_seed: int = 42,
) -> pd.DataFrame:
    """Sample refurbished yes/no and refurbishment type (EPISCOPE S-1.2.1)."""
    result = buildings.copy()
    refurbishment = tables["episcope_refurbishment_piedmont"].set_index("period_id")
    type_columns = {
        "technical_systems": "technical_systems_share",
        "structural_elements": "structural_elements_share",
        "non_structural_elements": "non_structural_elements_share",
    }

    refurbished = []
    refurbishment_types = []
    for building_id, period_id in zip(result["building_id"], result["archetype_period_id"]):
        if pd.isna(period_id) or period_id not in refurbishment.index:
            refurbished.append(None)
            refurbishment_types.append(None)
            continue
        row = refurbishment.loc[period_id]
        is_refurbished = deterministic_uniform(random_seed, building_id, "refurbished") < row["refurbished_share"]
        refurbished.append(is_refurbished)
        if not is_refurbished:
            refurbishment_types.append("none")
            continue
        draw = deterministic_uniform(random_seed, building_id, "refurbishment_type")
        shares = [row[column] for column in type_columns.values()]
        refurbishment_types.append(weighted_pick(list(type_columns), shares, draw))

    result["refurbished"] = pd.array(refurbished, dtype="boolean")
    result["refurbished_method"] = METHOD
    result["refurbishment_type"] = refurbishment_types
    result["refurbishment_type_method"] = METHOD
    return result
