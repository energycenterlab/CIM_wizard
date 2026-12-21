import pandas as pd

UOM = "X3D colour (app:Color): red green blue, 0..1"


def street_lamp_dynamizers(calendar: pd.DataFrame, lamps: pd.DataFrame | None = None, epw_name: str = "") -> list[dict]:
    """The Dynamizer that lights the street lamps from dusk to dawn.

    `calendar` from `street_lamp_light_calendar`. `DYN_street_lamp_light` targets the emissive colour
    of `mat_lamp_head` (every lamp head in the street-lamps layer): warm white while on, black while
    off, as a step series (ConstSucc) repeated every year. With `lamps` it records their number and
    the installed power.
    """
    attributes = {"observationProperty": "lamp_light", "targetMaterial": "mat_lamp_head", "cycle": "P1Y",
                  "rule": "on while the outdoor illuminance is below 1000 lx",
                  "source": f"EPW daylight {epw_name}".strip(),
                  "hoursOn": int(round(_hours_on(calendar)))}
    if lamps is not None:
        attributes["lampCount"] = int(len(lamps))
        attributes["installedPower_kW"] = f"{lamps['power_W'].sum() / 1000:.1f}"
    keys = calendar.sort_values("time")
    return [{
        "gml_id": "DYN_street_lamp_light",
        "name": "street lamps on from dusk to dawn",
        "attribute_ref": "//app:X3DMaterial[@gml:id='mat_lamp_head']/app:emissiveColor",
        "interpolation": "ConstSucc",
        "uom": UOM,
        "points": [(t, (r, g, b), s) for t, r, g, b, s in zip(keys["time"], keys["r"], keys["g"], keys["b"], keys["state"])],
        "attributes": attributes,
    }]


def _hours_on(calendar: pd.DataFrame) -> float:
    times = calendar["time"].tolist()
    return sum((b - a).total_seconds() / 3600 for a, b, s in zip(times, times[1:], calendar["state"]) if s == "on")
