"""The clip polygon: parsed from WKT or GeoJSON, checked, and projected to the storage CRS."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import shapely
from fastapi import HTTPException
from pyproj import Transformer
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform, unary_union

from app.settings import get_settings


@dataclass(frozen=True)
class Region:
    storage: BaseGeometry  # Polygon/MultiPolygon in the storage CRS (2D)
    srid: int
    area_m2: float

    @property
    def wkt(self) -> str:
        return self.storage.wkt


@lru_cache(maxsize=8)
def transformer(source: int, target: int) -> Transformer:
    return Transformer.from_crs(source, target, always_xy=True)


def _from_geojson(data: Any) -> BaseGeometry:
    if not isinstance(data, dict):
        raise HTTPException(400, detail="The polygon must be a GeoJSON object")
    kind = data.get("type")
    if kind == "Feature":
        return _from_geojson(data.get("geometry"))
    if kind == "FeatureCollection":
        parts = [_from_geojson(feature) for feature in data.get("features") or []]
        if not parts:
            raise HTTPException(400, detail="The FeatureCollection holds no polygon")
        return unary_union(parts)
    if kind not in ("Polygon", "MultiPolygon"):
        raise HTTPException(400, detail=f"The geometry must be a Polygon or MultiPolygon, not {kind!r}")
    try:
        return shape(data)
    except (ValueError, TypeError, IndexError, AttributeError) as error:
        raise HTTPException(400, detail=f"Malformed GeoJSON polygon: {error}") from error


def parse_polygon_text(raw: str) -> BaseGeometry:
    """WKT (`POLYGON((lon lat, ...))`) or a GeoJSON string."""
    text = raw.strip()
    if text.startswith("{"):
        try:
            return _from_geojson(json.loads(text))
        except json.JSONDecodeError as error:
            raise HTTPException(400, detail=f"polygon is not valid JSON: {error.msg}") from error
    try:
        geometry = shapely.from_wkt(text)
    except shapely.errors.GEOSException as error:
        raise HTTPException(400, detail="polygon must be WKT, e.g. POLYGON((7.68 45.07, 7.69 45.07, 7.69 45.08, 7.68 45.07)), or GeoJSON") from error
    if geometry.geom_type not in ("Polygon", "MultiPolygon"):
        raise HTTPException(400, detail=f"polygon must be a POLYGON or MULTIPOLYGON, not {geometry.geom_type}")
    return geometry


def parse_polygon_body(body: Any) -> BaseGeometry:
    return _from_geojson(body)


def build_region(geometry: BaseGeometry, input_srid: int, storage_srid: int) -> Region:
    """Validate the polygon and project it to the storage CRS."""
    settings = get_settings()
    geometry = shapely.force_2d(geometry)
    if geometry.is_empty:
        raise HTTPException(400, detail="The polygon is empty")
    if input_srid == 4326:
        min_x, min_y, max_x, max_y = geometry.bounds
        if not (-180 <= min_x <= max_x <= 180 and -90 <= min_y <= max_y <= 90):
            raise HTTPException(400, detail="Coordinates must be longitude, latitude in degrees (EPSG:4326)")
        area = settings.CRS_AREA_OF_USE_4326
        if not shapely.box(*area).contains(geometry):
            raise HTTPException(400, detail="The polygon lies outside the area this database covers (UTM zone 32N)")
    if not geometry.is_valid:
        geometry = shapely.make_valid(geometry)
        geometry = unary_union([part for part in getattr(geometry, "geoms", [geometry]) if part.geom_type in ("Polygon", "MultiPolygon")])
    storage = geometry if input_srid == storage_srid else transform(transformer(input_srid, storage_srid).transform, geometry)
    if storage.is_empty or storage.area <= 0:
        raise HTTPException(400, detail="The polygon has no area")
    limit = settings.CLIP_MAX_AREA_KM2 * 1e6
    if storage.area > limit:
        raise HTTPException(
            413,
            detail=f"The polygon covers {storage.area / 1e6:.2f} km²; the limit is {settings.CLIP_MAX_AREA_KM2} km². "
            "Split it into smaller polygons.",
        )
    return Region(storage=storage, srid=storage_srid, area_m2=float(storage.area))
