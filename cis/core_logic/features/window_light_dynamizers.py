import pandas as pd

from ._window_lights import STATE_LABELS

UOM = "X3D colour (app:Color): red green blue, 0..1"


def window_light_dynamizers(calendar: pd.DataFrame, buildings: pd.DataFrame | None = None, epw_name: str = "") -> list[dict]:
    """One Dynamizer per window light class: daylight, lights on or lights off, hour by hour.

    `calendar` from `window_light_calendar`. Each Dynamizer `DYN_window_light_<class>` targets the
    diffuse colour of `mat_window_<class>` (every window of the class's buildings in the buildings
    layer) with a step series (ConstSucc: each colour holds until the next change). With `buildings`
    (from `assign_window_light_classes`) it records how many buildings follow it.
    """
    dynamizers = []
    for cls, keys in calendar.sort_values("time").groupby("light_class", sort=True):
        use, group = cls.rsplit("_g", 1)
        attributes = {"observationProperty": "window_colour", "lightClass": cls, "use": use, "group": int(group),
                      "targetMaterial": f"mat_window_{cls}", "cycle": "P1Y",
                      "source": f"EPW daylight {epw_name} + EUReCA lighting schedule".strip()}
        if buildings is not None:
            attributes["buildingCount"] = int(buildings["window_light_class"].eq(cls).sum())
        dynamizers.append({
            "gml_id": f"DYN_window_light_{cls}",
            "name": f"window colour of {use} buildings, group {group}",
            "attribute_ref": f"//app:X3DMaterial[@gml:id='mat_window_{cls}']/app:diffuseColor",
            "interpolation": "ConstSucc",
            "uom": UOM,
            "points": [(t, (r, g, b), STATE_LABELS[s]) for t, r, g, b, s in
                       zip(keys["time"], keys["r"], keys["g"], keys["b"], keys["state"])],
            "attributes": attributes,
        })
    return dynamizers
