"""Build the EuReCa JSON contract (one JSON per building) from the Energy ADE rows.

The contract is specified in `EuReCa contract in JSON.md` (energycenterlab/Buildings_Models_Plugins,
project_EuReCa). Path B trusts the file, so everything Path A would refuse is refused here too:
a building that cannot be written correctly is reported in `refused` instead of emitted wrong.
Values the database does not hold are written the way Path A writes them (`null`, or its own
defaults for windows) and listed in `warnings`, because the engine fills them silently.

Mapping:
  zone              ng3 ThermalZone (net_floor_area = ground area x storeys when the building has one
                    zone; volume = closed LoD2 solid; number_of_units = numOfBuildingUnits or 1)
  surface type      roof 33 / outer floor 61 -> Roof; wall 34 -> ExtWall; ground 35 / outer
                    ceiling 60 -> GroundFloor; is_adiabatic (party wall) -> IntWall; floor 32 and
                    adiabatic roof/ground -> IntCeiling
  vertices          exterior ring of each LoD2 polygon, metres in the storage CRS (EPSG:32632,
                    east, north, height), last point dropped
  wwr               ng3 open_to_surf_ratio (capped at 0.999); window = Path A's 2.8 / 0.7
  construction      ng3 layers (turned round: the database lists inside -> outside) or the U-value
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import numpy as np
from shapely.geometry import Polygon

from app.citydb.eureca import Construction, ConstructionLayer, Zone, ZoneSurface

OUTER_TYPE = {33: "Roof", 61: "Roof", 34: "ExtWall", 35: "GroundFloor", 60: "GroundFloor"}
ADIABATIC_TYPE = {34: "IntWall", 32: "IntCeiling", 33: "IntCeiling", 35: "IntCeiling",
                  60: "IntCeiling", 61: "IntCeiling"}
INTERNAL_TYPES = ("IntWall", "IntCeiling")

U_VALUE_MAX = {"ExtWall": 5.78, "Roof": 5.78, "GroundFloor": 7.4, "IntWall": 3.8, "IntCeiling": 3.3}

# Energy ADE bdgConstructionWeight -> the contract's word (3.3 of the contract).
CONSTRUCTION_WEIGHT = {
    "veryLight": "Very light", "light": "Light", "medium": "Medium", "heavy": "Heavy",
}

WINDOW_DEFAULT = {"u_value": 2.8, "solar_heat_gain_coef": 0.7}  # Path A's own defaults
WWR_MAX = 0.999
GAS_CLASS_ID = 11056

_LENGTH_TO_M = {"m": 1.0, "cm": 0.01, "mm": 0.001}


def _unit(raw: str | None) -> str:
    return re.sub(r"[\s*·.·]", "", (raw or "")).lower().replace("^", "").replace("³", "3")


def _in_unit(value: float | None, uom: str | None, factors: dict[str, float]) -> float | None:
    """`value` converted with `factors[unit]`, or None when the unit is missing or unknown."""
    if value is None:
        return None
    factor = factors.get(_unit(uom))
    return None if factor is None else value * factor


_CONDUCTIVITY = {"w/(mk)": 1.0, "w/mk": 1.0, "w/(km)": 1.0, "w/km": 1.0}
_DENSITY = {"kg/m3": 1.0}
_SPEC_HEAT = {"j/(kgk)": 1.0, "j/kgk": 1.0, "kj/(kgk)": 1000.0, "kj/kgk": 1000.0}
_RESISTANCE = {"m2k/w": 1.0, "(m2k)/w": 1.0, "km2/w": 1.0}
_U_VALUE = {"w/(m2k)": 1.0, "w/m2k": 1.0, "w/(km2)": 1.0, "w/km2": 1.0}


def _ring_points(polygon: Polygon) -> np.ndarray:
    coordinates = np.asarray(polygon.exterior.coords, dtype=float)
    if coordinates.shape[1] == 2:
        coordinates = np.column_stack([coordinates, np.zeros(len(coordinates))])
    return coordinates[:-1]  # the ring repeats its first point


def _ring_area(points: np.ndarray) -> float:
    shifted = points - points[0]
    return float(np.linalg.norm(np.cross(shifted, np.roll(shifted, -1, axis=0)).sum(axis=0)) / 2.0)


def solid_volume(polygons: Sequence[Polygon]) -> float:
    """Volume in m³ of a closed shell given as polygons (divergence theorem, exterior rings)."""
    if not polygons:
        return 0.0
    origin = _ring_points(polygons[0])[0]
    total = 0.0
    for polygon in polygons:
        points = _ring_points(polygon) - origin
        for index in range(1, len(points) - 1):
            total += float(np.dot(points[0], np.cross(points[index], points[index + 1])))
    return abs(total) / 6.0


def _vertices(polygon: Polygon) -> list[list[float]]:
    return [[round(float(c), 4) for c in point] for point in _ring_points(polygon)]


def _layer_json(layer: ConstructionLayer) -> dict[str, Any] | None:
    """One contract layer, or None when the thickness is missing (the layer cannot be written)."""
    thickness = _in_unit(layer.thickness, layer.thickness_uom or "m", _LENGTH_TO_M)
    if thickness is None or not 0 < thickness <= 1.0:
        return None
    properties: dict[str, float] = {}
    is_gas = layer.class_id == GAS_CLASS_ID or (
        layer.conductivity is None and layer.r_value is not None
    )
    if is_gas:
        resistance = _in_unit(layer.r_value, layer.r_value_uom, _RESISTANCE)
        if resistance is not None and 0 < resistance <= 20:
            properties["thermal_resistance"] = round(resistance, 4)
        return {"kind": "gas", "thickness": round(thickness, 4), "properties": properties}
    for key, value, limit in (
        ("cond", _in_unit(layer.conductivity, layer.conductivity_uom, _CONDUCTIVITY), 100),
        ("dens", _in_unit(layer.density, layer.density_uom, _DENSITY), 10000),
        ("spec_heat", _in_unit(layer.specific_heat, layer.specific_heat_uom, _SPEC_HEAT), 3000),
    ):
        if value is not None and 0 < value <= limit:
            properties[key] = round(value, 4)
    return {"kind": "solid", "thickness": round(thickness, 4), "properties": properties}


def _construction_json(
    construction: Construction | None, surface_type: str, warnings: list[str], surface: str
) -> dict[str, Any]:
    if construction is None:
        warnings.append(f"{surface}: no construction in the database; layers and u_value are empty, EuReCa will use U = 1.0")
        return {"layers": [], "u_value": None}
    layers = [_layer_json(layer) for layer in construction.layers]
    if construction.layers and None not in layers:
        # The database lists layers from inside to outside; the contract wants outside first.
        return {"layers": layers[::-1], "u_value": None}
    if construction.layers:
        warnings.append(f"{surface}: a layer has no usable thickness; layers dropped, U-value used")
    u_value = _in_unit(construction.u_value, construction.u_value_uom, _U_VALUE)
    if u_value is None or u_value <= 0:
        warnings.append(f"{surface}: construction {construction.gmlid} has no U-value in W/(m2K); EuReCa will use U = 1.0")
        return {"layers": [], "u_value": None}
    if u_value > U_VALUE_MAX[surface_type]:
        warnings.append(f"{surface}: u_value {u_value} is above the {U_VALUE_MAX[surface_type]} EuReCa accepts for {surface_type}")
    return {"layers": [], "u_value": round(u_value, 4)}


def _surface_type(surface: ZoneSurface) -> str | None:
    if surface.adiabatic:
        return ADIABATIC_TYPE.get(surface.objectclass_id)
    if surface.objectclass_id == 32:
        return "IntCeiling"
    return OUTER_TYPE.get(surface.objectclass_id)


def _zone_json(
    zone: Zone,
    constructions: dict[int, Construction],
    storeys: int | None,
    single_zone: bool,
    warnings: list[str],
) -> tuple[dict[str, Any] | None, str | None]:
    """The zone's contract block, or (None, reason) when the zone cannot be written."""
    storeys = int(storeys) if storeys else None
    surfaces: list[dict[str, Any]] = []
    ground_area = 0.0
    for surface in zone.surfaces:
        surface_type = _surface_type(surface)
        if surface_type is None:
            return None, f"surface {surface.gmlid} has class {surface.objectclass_id}, which has no EuReCa type"
        construction = constructions.get(surface.construction_id) if surface.construction_id else None
        if surface_type in INTERNAL_TYPES:
            area = surface.total_area or sum(_ring_area(_ring_points(p)) for p in surface.polygons)
            if not area or area <= 0:
                return None, f"internal surface {surface.gmlid} has no area"
            surfaces.append({
                "name": surface.gmlid, "type": surface_type, "wwr": None, "area": round(area, 4),
                "construction": _construction_json(construction, surface_type, warnings, surface.gmlid),
            })
            continue
        if not surface.polygons:
            return None, f"outer surface {surface.gmlid} has no geometry"
        wwr = min(max(surface.open_ratio or 0.0, 0.0), WWR_MAX)
        if surface_type == "GroundFloor":
            ground_area += surface.total_area or sum(_ring_area(_ring_points(p)) for p in surface.polygons)
        for number, polygon in enumerate(surface.polygons, start=1):
            if len(_ring_points(polygon)) < 3:
                return None, f"outer surface {surface.gmlid} has fewer than 3 corners"
            block: dict[str, Any] = {
                "name": surface.gmlid if len(surface.polygons) == 1 else f"{surface.gmlid}_p{number}",
                "type": surface_type,
                "wwr": round(wwr, 4),
            }
            if wwr > 0:
                block["window"] = dict(WINDOW_DEFAULT)
            block["construction"] = _construction_json(construction, surface_type, warnings, surface.gmlid)
            block["vertices"] = _vertices(polygon)
            surfaces.append(block)
    if not any(s["type"] not in INTERNAL_TYPES for s in surfaces):
        return None, f"zone {zone.gmlid} has no outer surface"

    hull = zone.solid_polygons or tuple(p for s in zone.surfaces for p in s.polygons)
    volume = solid_volume(hull)
    if volume <= 0:
        return None, f"zone {zone.gmlid} has no closed solid to take a volume from"
    floor_area: float | None = None
    if ground_area > 0:
        floor_area = ground_area * storeys if (single_zone and storeys) else ground_area
        if not (single_zone and storeys):
            warnings.append(f"{zone.gmlid}: net_floor_area is the ground area only (one floor); the building has no storey count or several zones")
    else:
        warnings.append(f"{zone.gmlid}: no GroundFloor, net_floor_area is null and EuReCa will use 0 m2")
    if not any(s["type"] in INTERNAL_TYPES for s in surfaces):
        warnings.append(f"{zone.gmlid}: no internal surface; run it with the 1C model (2C stops)")
    block = {
        "id": zone.gmlid,
        "net_floor_area": None if floor_area is None else round(floor_area, 4),
        "volume": round(volume, 4),
        "number_of_units": max(zone.units or 1, 1),
        "sources": {"zone": "ng3_building_partition (ThermalZone)", "volume": "LoD2 solid"},
        "surfaces": surfaces,
    }
    return block, None


def build_site(latitude: float, longitude: float) -> dict[str, Any]:
    return {
        "latitude": round(latitude, 6),
        "longitude": round(longitude, 6),
        "sources": {"position": "centre of the database's building extent, the same for every building"},
    }


def build_contract(
    building: dict[str, Any],
    zones: Sequence[Zone],
    constructions: dict[int, Construction],
    weight: str | None,
    site: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """(contract, warnings, refusals). `contract` is None when the building is refused."""
    gmlid = building["gmlid"]
    warnings: list[str] = []
    if not zones:
        return None, warnings, [f"{gmlid} has no thermal zone"]
    zone_blocks: list[dict[str, Any]] = []
    for zone in zones:
        if not zone.surfaces:
            return None, warnings, [f"zone {zone.gmlid} has no thermal boundary surface"]
        block, reason = _zone_json(
            zone, constructions, building.get("storeys_above_ground"), len(zones) == 1, warnings
        )
        if block is None:
            return None, warnings, [reason or "zone cannot be written"]
        zone_blocks.append(block)
    contract_weight = CONSTRUCTION_WEIGHT.get(weight or "")
    if contract_weight is None:
        warnings.append(f"{gmlid}: construction_weight is unknown, EuReCa will use Medium")
    contract = {
        "source_file": "citydb_gateway",
        "site": site,
        "building": {
            "id": gmlid,
            "construction_weight": contract_weight,
            "sources": {"construction_weight": "ng3_building.constr_weight"},
        },
        "zones": zone_blocks,
    }
    return contract, warnings, []
