from datetime import date

import pandas as pd

from ._tree_phenology import CLASSES, colour_at, rgb_to_hex


def tree_crown_colours_on(trees: pd.DataFrame, day: str | date) -> pd.DataFrame:
    """Crown colour and phenological phase of every tree on one day of the year.

    `day` is a date or 'YYYY-MM-DD' / 'MM-DD'. Colours blend linearly between the keyframes of
    the tree's `crown_colour_class` (what the Dynamizer shows in the viewer on that day).
    Adds `crown_hex` and `crown_phase`.
    """
    if isinstance(day, str):
        day = date.fromisoformat(day if len(day) > 5 else f"2025-{day}")
    day_of_month = min(day.day, 28) if day.month == 2 else day.day  # calendar has no 29 February
    day_of_year = (date(2025, day.month, day_of_month) - date(2025, 1, 1)).days
    on_day = {cls_id: colour_at(cls, day_of_year) for cls_id, cls in CLASSES.items()}
    result = trees.copy()
    result["crown_hex"] = result["crown_colour_class"].map(lambda cls: rgb_to_hex(on_day[cls][0]))
    result["crown_phase"] = result["crown_colour_class"].map(lambda cls: on_day[cls][1])
    return result
