import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ._tree_phenology import CLASSES, colour_at

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_START = np.cumsum([0, 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30])


def plot_tree_palettes(trees: pd.DataFrame | None = None, all_classes: bool = False):
    """One colour strip per tree colour class: its crown colour on every day of the year.

    Rows are the classes in `trees` (with their tree count), or all 36 with `all_classes`; grouped
    by leaf habit, then by number of trees. This is the palette each class's Dynamizer plays.
    Returns the matplotlib figure.
    """
    counts = trees["crown_colour_class"].value_counts() if trees is not None else pd.Series(dtype=int)
    ids = list(CLASSES) if all_classes or trees is None else list(counts.index)
    ids.sort(key=lambda c: (CLASSES[c].habit, -counts.get(c, 0), c))
    image = np.array([[colour_at(CLASSES[c], d)[0] for d in range(365)] for c in ids])
    fig, ax = plt.subplots(figsize=(12, 0.34 * len(ids) + 1.2))
    ax.imshow(image, aspect="auto", extent=(0, 365, len(ids), 0), interpolation="nearest")
    labels = [f"{CLASSES[c].label} ({counts.get(c, 0):,})" if trees is not None else CLASSES[c].label for c in ids]
    ax.set_yticks(np.arange(len(ids)) + 0.5, labels, fontsize=8)
    ax.set_xticks(MONTH_START + 15, MONTHS)
    for x in MONTH_START[1:]:
        ax.axvline(x, color="white", linewidth=0.4)
    habits = [CLASSES[c].habit for c in ids]
    for k in range(1, len(ids)):
        if habits[k] != habits[k - 1]:
            ax.axhline(k, color="black", linewidth=1.2)
    ax.set_title("Seasonal crown colour of each tree colour class (trees in brackets)")
    fig.tight_layout()
    return fig
