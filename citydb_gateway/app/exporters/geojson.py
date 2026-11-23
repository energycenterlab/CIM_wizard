"""RFC 7946 GeoJSON in EPSG:4326 (the AGENTS.md payload rule)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from shapely.geometry import Polygon

from app.citydb.geometry import BoundarySurface, BuildingOpening

BUILDING_PROPERTIES = (
    "gmlid",
    "name",
    "class",
    "function",
    "usage",
    "year_of_construction",
    "roof_type",
    "measured_height",
    "measured_height_unit",
    "storeys_above_ground",
    "storeys_below_ground",
)


def json_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def building_feature(building: dict[str, Any], footprint: dict[str, Any] | None) -> dict[str, Any]:
    properties = {name: json_value(building.get(name)) for name in BUILDING_PROPERTIES}
    return {
        "type": "Feature",
        "id": building["gmlid"],
        "geometry": footprint,
        "properties": properties,
    }


def building_collection(
    buildings: Sequence[dict[str, Any]],
    footprints: dict[int, dict[str, Any]],
    number_matched: int | None = None,
) -> dict[str, Any]:
    features = [building_feature(building, footprints.get(building["id"])) for building in buildings]
    collection: dict[str, Any] = {"type": "FeatureCollection", "features": features}
    collection["numberReturned"] = len(features)
    if number_matched is not None:
        collection["numberMatched"] = number_matched
    return collection


def _ring(coordinates: Sequence[Sequence[float]]) -> list[list[float]]:
    return [[round(x, 7), round(y, 7), round(z, 3)] for x, y, z in coordinates]


def _polygon_coordinates(polygon: Polygon) -> list[list[list[float]]]:
    rings = [_ring(polygon.exterior.coords)]
    rings.extend(_ring(interior.coords) for interior in polygon.interiors)
    return rings


def surface_collection(
    surfaces: Sequence[BoundarySurface], openings: Sequence[BuildingOpening]
) -> dict[str, Any]:
    """Boundary surfaces and openings as MultiPolygon Z features. Input must already be EPSG:4326."""
    features = []
    for item in [*surfaces, *openings]:
        geometry = {
            "type": "MultiPolygon",
            "coordinates": [_polygon_coordinates(part.polygon) for part in item.polygons],
        }
        properties = {"gmlid": item.gmlid, "class": item.element, "lod": item.lod}
        if isinstance(item, BuildingOpening):
            properties["host_surface_id"] = item.surface_id
        feature: dict[str, Any] = {"type": "Feature", "geometry": geometry, "properties": properties}
        if item.gmlid:
            feature["id"] = f"{item.gmlid}/lod{item.lod}"
        features.append(feature)
    return {"type": "FeatureCollection", "features": features}
