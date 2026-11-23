"""Radiation API routes."""

from .parquet_area_clearsky_means_router import router as parquet_area_clearsky_means_router
from .parquet_points_static_router import router as parquet_points_static_router
from .parquet_suitable_areas_router import router as parquet_suitable_areas_router
from .rsun_hourly_router import router as rsun_hourly_router

__all__ = [
    "parquet_area_clearsky_means_router",
    "parquet_points_static_router",
    "parquet_suitable_areas_router",
    "rsun_hourly_router",
]
