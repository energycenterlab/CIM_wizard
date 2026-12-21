import numpy as np
import pandas as pd

RULES = [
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
SCORES = [1.0, 1.0, 0.8, 0.6, 0.9, 0.7, 0.6, 0.5, np.nan, np.nan, np.nan, np.nan]


def confidence_from_building_distance(distance_m: pd.Series, second_distance_m: pd.Series) -> pd.DataFrame:
    """Rule name and confidence for each address-to-footprint match.

    distance_m is 0 inside the footprint, otherwise the distance to its boundary.
    second_distance_m is the next footprint inside the same 30 m search; empty
    means no other footprint there. Rules apply in order, the first match wins.
    The last four rules carry no score, so their confidence stays empty.
    """
    distance = pd.to_numeric(distance_m, errors="coerce")
    second = pd.to_numeric(second_distance_m, errors="coerce")
    inside = distance.notna() & distance.le(1e-6)
    outside = distance.notna() & ~inside
    no_other_under_20 = second.isna() | second.ge(20)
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
    conditions = [mask.to_numpy() for mask in masks]
    return pd.DataFrame(
        {
            "assignment_rule": np.select(conditions, RULES, default="uncovered"),
            "rule_confidence": np.select(conditions, SCORES, default=np.nan),
        },
        index=distance.index,
    )
