import pandas as pd

UOM = "X3D colour (app:Color): red green blue, 0..1"


def tree_phenology_dynamizers(calendar: pd.DataFrame, trees: pd.DataFrame | None = None) -> list[dict]:
    """One Dynamizer per tree colour class: the crown material's colour through the year.

    `calendar` from `tree_phenology_calendar`. Each Dynamizer `DYN_tree_leaf_<class>` targets the
    diffuse colour of `mat_leaf_<class>` (the crowns of every tree of the class in the trees layer),
    blends linearly between the keyframes and repeats every year (cycle P1Y). With `trees` it also
    records how many trees and which species follow it. For `write_dynamizers_citygml`.
    """
    dynamizers = []
    for cls, keys in calendar.sort_values("time").groupby("colour_class", sort=True):
        attributes = {"observationProperty": "crown_colour", "colourClass": cls, "label": keys["label"].iloc[0],
                      "leafHabit": keys["leaf_habit"].iloc[0], "targetMaterial": f"mat_leaf_{cls}",
                      "cycle": "P1Y", "source": "model (phenology of Torino street trees)"}
        if trees is not None:
            members = trees.loc[trees["crown_colour_class"].eq(cls)]
            attributes["treeCount"] = int(len(members))
            attributes["species"] = "; ".join(f"{s} ({n})" for s, n in members["descr_specie"].value_counts().head(12).items())
        dynamizers.append({
            "gml_id": f"DYN_tree_leaf_{cls}",
            "name": f"crown colour of {keys['label'].iloc[0]}",
            "attribute_ref": f"//app:X3DMaterial[@gml:id='mat_leaf_{cls}']/app:diffuseColor",
            "interpolation": "Continuous",
            "uom": UOM,
            "points": [(t, (r, g, b), phase) for t, r, g, b, phase in
                       zip(keys["time"], keys["r"], keys["g"], keys["b"], keys["phase"])],
            "attributes": attributes,
        })
    return dynamizers
