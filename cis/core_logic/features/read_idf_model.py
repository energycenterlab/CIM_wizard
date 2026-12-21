import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

RSI, RSE = 0.13, 0.04   # surface resistances (m2K/W) for the approximate U-values


def _objects(path: str | Path) -> dict[str, list[list[str]]]:
    text = re.sub(r"!.*", "", Path(path).read_text(encoding="latin-1"))
    by_class = defaultdict(list)
    for chunk in text.split(";"):
        fields = [f.strip() for f in chunk.split(",")]
        if fields and fields[0]:
            by_class[fields[0].lower()].append(fields[1:])
    return by_class


def _number(value: str, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _vertices(fields: list[str]) -> np.ndarray:
    values = [_number(v, np.nan) for v in fields if v != ""]
    values = values[: len(values) // 3 * 3]
    return np.array(values, dtype=float).reshape(-1, 3)


def _zone_info(by: dict) -> dict[str, dict]:
    """Per zone: zone lists, thermostat and setpoint schedules, ideal loads, people / lights / equipment."""
    lists = {o[0]: [z for z in o[1:] if z] for o in by["zonelist"]}
    members = lambda target: lists.get(target, [target])

    def schedule_range(name):
        for o in by["schedule:compact"]:
            if o[0] == name:
                values = [v for v in (_number(f, None) for f in o[2:]) if v is not None]
                if values:
                    lo, hi = min(values), max(values)
                    return f"{name} ({lo:g} C)" if lo == hi else f"{name} ({lo:g} to {hi:g} C)"
        return name

    info = defaultdict(dict)
    for name, zones in lists.items():
        for zone in zones:
            info[zone].setdefault("zone_list", []).append(name)
    dual = {o[0]: (o[1], o[2]) for o in by["thermostatsetpoint:dualsetpoint"]}
    single_h = {o[0]: o[1] for o in by["thermostatsetpoint:singleheating"]}
    single_c = {o[0]: o[1] for o in by["thermostatsetpoint:singlecooling"]}
    for o in by["zonecontrol:thermostat"]:
        control = o[4] if len(o) > 4 else ""
        heating, cooling = dual.get(control, (single_h.get(control, ""), single_c.get(control, "")))
        for zone in members(o[1]):
            info[zone]["thermostat"] = o[0]
            info[zone]["heating_setpoint"] = schedule_range(heating) if heating else "none"
            info[zone]["cooling_setpoint"] = schedule_range(cooling) if cooling else "none"
    equipment = {o[0]: o for o in by["zonehvac:equipmentlist"]}
    for o in by["zonehvac:equipmentconnections"]:
        eq = equipment.get(o[1])
        kinds = sorted({eq[i] for i in range(2, len(eq), 6) if eq[i]}) if eq else []
        info[o[0]]["hvac"] = ", ".join(k.replace("ZoneHVAC:", "") for k in kinds) or "connected"
    for cls, key, unit in (("people", "people", "people/m2"), ("lights", "lighting", "W/m2"),
                           ("electricequipment", "equipment", "W/m2")):
        for o in by[cls]:
            method = o[3] if len(o) > 3 else ""
            index = {"people/area": 5, "watts/area": 5, "people": 4, "lightinglevel": 4, "equipmentlevel": 4}
            value = o[index.get(method.lower(), 5)] if len(o) > 5 else ""
            text = f"{value} {unit if '/area' in method.lower() else method}" if value else method
            for zone in members(o[1]):
                info[zone][key] = text
    return {zone: {k: ", ".join(v) if isinstance(v, list) else v for k, v in d.items()} for zone, d in info.items()}


def _u_values(by: dict) -> dict[str, float]:
    """Approximate U-value (W/m2K) of every opaque construction: 1 / (Rsi + sum of layer R + Rse)."""
    resistance = {}
    for o in by["material"]:
        thickness, conductivity = _number(o[2]), _number(o[3])
        if conductivity > 0:
            resistance[o[0]] = thickness / conductivity
    for o in by["material:nomass"]:
        resistance[o[0]] = _number(o[2])
    for o in by["material:airgap"]:
        resistance[o[0]] = _number(o[1])
    u_values = {}
    for o in by["construction"]:
        layers = [layer for layer in o[1:] if layer]
        if layers and all(layer in resistance for layer in layers):
            u_values[o[0]] = round(1.0 / (RSI + sum(resistance[layer] for layer in layers) + RSE), 4)
    return u_values


def read_idf_model(idf_path: str | Path) -> dict:
    """Geometry and zone data of an EnergyPlus IDF, in the model's own frame (metres, z up).

    Reads `Zone`, `BuildingSurface:Detailed` and `FenestrationSurface:Detailed` (vertices moved by the
    zone origin and turned by the zone's relative north when the IDF uses relative coordinates),
    the constructions (approximate U-values of the opaque ones from their material layers) and, per
    zone, its zone lists, thermostat and setpoints, ideal-loads HVAC and internal loads.
    Returns {'zones', 'surfaces', 'fenestrations'} DataFrames (vertices as (n, 3) arrays) plus
    'u_values', 'zone_info', 'north_axis_deg', 'version' and 'source'.
    """
    by = _objects(idf_path)
    rules = by["globalgeometryrules"][0] if by["globalgeometryrules"] else []
    relative = len(rules) < 3 or rules[2].lower() != "world"
    zones = pd.DataFrame([{
        "zone": o[0], "direction_deg": _number(o[1]), "origin_x": _number(o[2]),
        "origin_y": _number(o[3]), "origin_z": _number(o[4]),
    } for o in by["zone"]])
    frame = zones.set_index("zone").to_dict("index")

    def to_model(points: np.ndarray, zone: str) -> np.ndarray:
        if not relative or zone not in frame:
            return points
        z = frame[zone]
        angle = math.radians(z["direction_deg"])
        c, s = math.cos(angle), math.sin(angle)
        x = points[:, 0] * c - points[:, 1] * s + z["origin_x"]
        y = points[:, 0] * s + points[:, 1] * c + z["origin_y"]
        return np.column_stack([x, y, points[:, 2] + z["origin_z"]])

    surfaces = pd.DataFrame([{
        "name": o[0], "surface_type": o[1], "construction": o[2], "zone": o[3],
        "boundary_condition": o[5], "boundary_object": o[6], "vertices": to_model(_vertices(o[11:]), o[3]),
    } for o in by["buildingsurface:detailed"]])
    zone_of = dict(zip(surfaces["name"], surfaces["zone"]))
    fenestrations = pd.DataFrame([{
        "name": o[0], "surface_type": o[1], "construction": o[2], "parent_surface": o[3],
        "boundary_object": o[4], "multiplier": _number(o[7], 1.0),
        "vertices": to_model(_vertices(o[9:]), zone_of.get(o[3], "")),
    } for o in by["fenestrationsurface:detailed"]])
    building = by["building"][0] if by["building"] else []
    return {
        "zones": zones, "surfaces": surfaces, "fenestrations": fenestrations,
        "u_values": _u_values(by), "zone_info": _zone_info(by),
        "north_axis_deg": _number(building[1]) if len(building) > 1 else 0.0,
        "building_name": building[0] if building else "",
        "version": by["version"][0][0] if by["version"] else "", "source": Path(idf_path).name,
    }
