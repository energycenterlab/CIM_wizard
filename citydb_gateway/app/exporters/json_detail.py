"""Building detail JSON for simulators and other services.

Surface figures use the lowest LoD each thematic surface has (LoD2 for all
Torino walls), so a wall stored in LoD2 and LoD3 is counted once. Areas are
true 3D areas in m² from the metric storage CRS; wall areas are gross (exterior
ring, window holes included). WWR = area of windows hosted on walls / gross wall
area, overall and per compass orientation of the host wall. Doors are counted
apart and never enter the WWR.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np

from app.citydb.geometry import BoundarySurface, BuildingOpening
from app.exporters.geojson import json_value
from app.exporters.surface_metrics import (
    azimuth_deg,
    gross_area_3d,
    orientation_bin,
    polygon_area_3d,
    polygon_normal,
    tilt_deg,
)

WINDOW_CLASS_ID = 38
DOOR_CLASS_ID = 39


def _lowest_lod(items: Sequence[BoundarySurface | BuildingOpening]) -> list:
    chosen: dict[int, BoundarySurface | BuildingOpening] = {}
    for item in items:
        current = chosen.get(item.id)
        if current is None or item.lod < current.lod:
            chosen[item.id] = item
    return list(chosen.values())


def _dominant_normal(item: BoundarySurface | BuildingOpening) -> np.ndarray | None:
    """Normal of the polygon with the largest 3D area."""
    largest = max(item.polygons, key=lambda part: gross_area_3d(part.polygon))
    return polygon_normal(largest.polygon)


def _gross_area(item: BoundarySurface | BuildingOpening) -> float:
    return sum(gross_area_3d(part.polygon) for part in item.polygons)


def _net_area(item: BoundarySurface | BuildingOpening) -> float:
    return sum(polygon_area_3d(part.polygon) for part in item.polygons)


def _ratio(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def surface_summary(
    surfaces: Sequence[BoundarySurface], openings: Sequence[BuildingOpening]
) -> dict[str, Any]:
    by_class: dict[str, dict[str, float]] = defaultdict(lambda: {"count": 0, "area_m2": 0.0})
    wall_area_by_bin: dict[str, float] = defaultdict(float)
    wall_bin_by_surface: dict[int, str] = {}
    roof_tilts: list[tuple[float, float]] = []

    for surface in _lowest_lod(surfaces):
        is_wall = surface.element == "WallSurface"
        area = _gross_area(surface) if is_wall else _net_area(surface)
        by_class[surface.element]["count"] += 1
        by_class[surface.element]["area_m2"] += area
        normal = _dominant_normal(surface)
        if is_wall and normal is not None:
            compass = orientation_bin(azimuth_deg(normal)) or "horizontal"
            wall_area_by_bin[compass] += area
            wall_bin_by_surface[surface.id] = compass
        if surface.element == "RoofSurface" and normal is not None:
            roof_tilts.append((area, tilt_deg(normal)))

    window_area_by_bin: dict[str, float] = defaultdict(float)
    window_count = 0
    door_count = 0
    window_area_on_walls = 0.0
    for opening in _lowest_lod(openings):
        if opening.objectclass_id == DOOR_CLASS_ID:
            door_count += 1
            continue
        window_count += 1
        compass = wall_bin_by_surface.get(opening.surface_id)
        if compass is None:
            continue
        area = _net_area(opening)
        window_area_on_walls += area
        window_area_by_bin[compass] += area

    wall_area = sum(wall_area_by_bin.values())
    orientation = {
        compass: {
            "wall_area_m2": round(wall_area_by_bin[compass], 2),
            "window_area_m2": round(window_area_by_bin.get(compass, 0.0), 2),
            "wwr": _ratio(window_area_by_bin.get(compass, 0.0), wall_area_by_bin[compass]),
        }
        for compass in sorted(wall_area_by_bin)
    }
    roof_area = sum(area for area, _ in roof_tilts)
    mean_roof_tilt = sum(area * tilt for area, tilt in roof_tilts) / roof_area if roof_area > 0 else None

    return {
        "by_class": {
            name: {"count": values["count"], "area_m2": round(values["area_m2"], 2)}
            for name, values in sorted(by_class.items())
        },
        "walls_by_orientation": orientation,
        "window_count": window_count,
        "door_count": door_count,
        "window_area_m2": round(window_area_on_walls, 2),
        "wwr": _ratio(window_area_on_walls, wall_area),
        "roof_mean_tilt_deg": round(mean_roof_tilt, 1) if mean_roof_tilt is not None else None,
    }


def building_detail(
    building: dict[str, Any],
    footprint_4326: dict[str, Any] | None,
    generic_attributes: list[dict[str, Any]],
    addresses: list[dict[str, Any]],
    surfaces: Sequence[BoundarySurface],
    openings: Sequence[BuildingOpening],
    srid: int,
) -> dict[str, Any]:
    attributes = {key: json_value(value) for key, value in building.items() if key != "id"}
    return {
        "gmlid": building["gmlid"],
        "attributes": attributes,
        "generic_attributes": generic_attributes,
        "addresses": [{key: json_value(value) for key, value in item.items()} for item in addresses],
        "footprint_4326": footprint_4326,
        "surfaces": surface_summary(surfaces, openings),
        "lods": sorted({surface.lod for surface in surfaces} | {opening.lod for opening in openings}),
        "measured_in_srid": srid,
    }
