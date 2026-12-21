import pandas as pd

METHOD = "episcope distribution"


def assign_envelope_u_values(
    buildings: pd.DataFrame,
    tables: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """As-built TABULA U-values [W/m2K] for wall, roof, ceiling, floor, window and door."""
    envelope = tables["envelope_archetypes"][
        [
            "period_id", "building_class", "tabula_archetype",
            "u_wall_primary", "u_roof", "u_ceiling", "u_floor",
        ]
    ].rename(columns={
        "period_id": "archetype_period_id",
        "building_class": "archetype_class",
        "u_wall_primary": "u_wall",
    })

    types = tables["window_door_types"].set_index("type_id")
    openings = tables["tabula_window_door_by_archetype"].copy()
    openings["u_window"] = openings["window_type_id"].map(types["u_value"])
    openings["g_window"] = openings["window_type_id"].map(types["g_gl_n"])
    openings["u_door"] = openings["door_type_id"].map(types["u_value"])
    openings = openings[
        ["tabula_archetype", "window_type_id", "u_window", "g_window", "door_type_id", "u_door"]
    ]

    result = buildings.merge(envelope, on=["archetype_period_id", "archetype_class"], how="left")
    result = result.merge(openings, on="tabula_archetype", how="left")

    assigned = [
        "tabula_archetype", "u_wall", "u_roof", "u_ceiling", "u_floor",
        "window_type_id", "u_window", "g_window", "door_type_id", "u_door",
    ]
    for column in assigned:
        result[f"{column}_method"] = METHOD
    result.index = buildings.index
    return result
