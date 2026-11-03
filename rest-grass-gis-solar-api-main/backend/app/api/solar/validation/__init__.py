"""Validation-domain API routes (PV-model validation against measured station data)."""

from .charts_router import router as validation_charts_router
from .simulation_router import router as validation_simulation_router
from .weather_upload_router import router as validation_weather_upload_router

__all__ = [
    "validation_charts_router",
    "validation_simulation_router",
    "validation_weather_upload_router",
]
