from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from fastapi import HTTPException

from backend.app.core.valkey_cache import ValkeyCacheService

logger = logging.getLogger(__name__)
_VALKEY_CACHE = ValkeyCacheService()


class SuitableAreasPreviewService:
    """Read the session's suitable_areas.parquet (built with real geometry, WGS84 lat/lon
    per parquet_suitable_areas_artifacts.py) and return it as GeoJSON for the map.

    No GRASS/docker calls needed here — the parquet already carries a proper GeoParquet
    geometry column, written directly by geopandas when Step 5 ran.
    """

    def run(self, *, user_id: int, session_id: int) -> Dict[str, Any]:
        ctx = _VALKEY_CACHE.get_suitable_areas_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_context_not_found",
                    "message": "No suitable areas found for this session. Run Step 5 (Suitable Areas) first.",
                },
            )

        parquet_path = ctx["parquet_path"]
        if not os.path.exists(parquet_path):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_file_missing",
                    "message": f"suitable_areas.parquet not found on disk at {parquet_path}.",
                },
            )

        if ctx.get("include_geometry") is False:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "geometry_not_included",
                    "message": "This session's suitable_areas.parquet was built with include_geometry=False, "
                    "so it has no polygons to preview.",
                },
            )

        import geopandas as gpd

        try:
            gdf = gpd.read_parquet(parquet_path)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={"error": "parquet_read_failed", "details": str(exc)},
            ) from exc

        if "geometry" not in gdf.columns:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "geometry_column_missing",
                    "message": "suitable_areas.parquet has no geometry column to preview.",
                },
            )

        geojson = json.loads(gdf.to_json())

        logger.info(
            "suitable-areas-preview read (location=%s mapset=%s features=%s)",
            ctx.get("location"), ctx.get("mapset"), len(geojson.get("features") or []),
        )

        return {
            "status": "ok",
            "location": ctx.get("location"),
            "mapset": ctx.get("mapset"),
            "feature_count": len(geojson.get("features") or []),
            "geojson": geojson,
        }
