"""Photovoltaic API routes."""

from .fast_horizon_pv_simulation_router import router as fast_horizon_pv_simulation_router
from .real_sky_batch_simulation_router import router as real_sky_batch_simulation_router

__all__ = ["real_sky_batch_simulation_router", "fast_horizon_pv_simulation_router"]
