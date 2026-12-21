from collections.abc import Iterable

import pandas as pd

from ._tree_phenology import CLASSES, calendar, rgb_to_hex


def tree_phenology_calendar(
    colour_classes: Iterable[str] | None = None,
    year: int = 2025,
    utc_offset_h: int = 1,
) -> pd.DataFrame:
    """Yearly crown-colour keyframes per colour class: the time series of the tree Dynamizers.

    One row per (class, keyframe) from 1 January to 1 January of the next year, as written into
    `dym:AtomicTimeseries` (TimeseriesML TVP, linear interpolation, repeats every year) by
    cim-database/dynamizer/trees/load_tree_phenology.py. `colour_classes` limits the output to
    the classes in use (default: all 36). Columns: colour_class, label, leaf_habit, time, r, g, b
    (0..1, X3D colour), hex, phase.
    """
    wanted = list(CLASSES) if colour_classes is None else sorted(set(colour_classes))
    rows = []
    for cls_id in wanted:
        cls = CLASSES[cls_id]
        for time, rgb, phase in calendar(cls, year, utc_offset_h):
            rows.append({
                "colour_class": cls_id,
                "label": cls.label,
                "leaf_habit": cls.habit,
                "time": pd.Timestamp(time),
                "r": round(rgb[0], 4),
                "g": round(rgb[1], 4),
                "b": round(rgb[2], 4),
                "hex": rgb_to_hex(rgb),
                "phase": phase,
            })
    return pd.DataFrame(rows)
