"""Terrain API routes."""

from .buildings_preview_router import router as buildings_preview_router
from .dsm_smooth_slope_aspect_router import router as dsm_smooth_slope_aspect_router
from .horizon_router import router as horizon_router
from .raster_preview_router import router as raster_preview_router
from .real_dsm_router import router as real_dsm_router
from .synthetic_dsm_router import router as synthetic_dsm_router

__all__ = [
    "buildings_preview_router",
    "dsm_smooth_slope_aspect_router",
    "horizon_router",
    "raster_preview_router",
    "real_dsm_router",
    "synthetic_dsm_router",
]
