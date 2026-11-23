"""Weather API routes."""

from .openmeteo_weather_router import router as openmeteo_weather_router

__all__ = ["openmeteo_weather_router"]
