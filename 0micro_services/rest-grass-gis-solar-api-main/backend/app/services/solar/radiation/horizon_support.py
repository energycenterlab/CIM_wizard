from __future__ import annotations

import logging
from typing import Tuple

from fastapi import HTTPException

from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.horizon import HorizonRepository, HorizonRepositoryError

logger = logging.getLogger(__name__)


class HorizonResolver:
    """Resolve upstream smoothed DSM context for horizon workflow."""

    def __init__(self, repository: HorizonRepository):
        self.repository = repository

    def resolve_smoothed_dsm_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str]:
        """
        Return (location, mapset, smoothed_DSM) for System 5 (r.horizon).

        Priority:
          1) Valkey session cache
          2) Latest successful dsm_smooth_slope_aspect job in DB
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            smoothed_c = cached.get("smoothed_dsm") or cached.get("smoothed_DSM") or ""
            smoothed_c = str(smoothed_c).strip()
            if location_c and mapset_c == target_mapset and smoothed_c:
                logger.info(
                    "resolved smoothed DSM from Valkey (user_id=%s session_id=%s mapset=%s location=%s dsm=%s)",
                    user_id,
                    session_id,
                    target_mapset,
                    location_c,
                    smoothed_c,
                )
                return location_c, target_mapset, smoothed_c

        try:
            latest_context = self.repository.get_latest_job_for_session_and_type(
                user_id=user_id,
                session_id=session_id,
                job_type="dsm_smooth_slope_aspect",
            )
        except HorizonRepositoryError as ex:
            logger.error("Failed to resolve latest job row: %s", ex)
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "db_error",
                    "message": f"Failed to resolve latest job row: {ex}",
                },
            )

        if latest_context:
            logger.info(
                "resolved smoothed DSM from job_id=%s (location=%s mapset=%s dsm=%s)",
                latest_context["job_id"],
                latest_context["location"],
                latest_context["mapset"],
                latest_context["smoothed_dsm"],
            )
            return (
                latest_context["location"],
                latest_context["mapset"],
                latest_context["smoothed_dsm"],
            )

        raise HTTPException(
            status_code=400,
            detail={
                "error": "smoothed_dsm_not_found",
                "message": (
                    "No smoothed DSM found for this session. "
                    "Run DSM smoothing first."
                ),
            },
        )
