from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.dsm_smooth_slope_aspect import (
    DSMSmoothSlopeAspectRepository,
    DSMSmoothSlopeAspectRepositoryError,
)
from backend.app.services.solar.terrain.dsm_smooth_slope_aspect_support import (
    DSMSmoothSlopeAspectResolver,
    DSMSmoothSlopeAspectRunner,
)
from backend.app.utils.geodata import sanitize_grass_name

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()

# r.neighbors chain applied before r.slope.aspect. The default suits noisy measured
# (LiDAR) DSMs; model-derived DSMs with exact roof planes should use "none", because a
# 7 m average blurs roof edges and ridges of small roofs into wrong slopes.
DEFAULT_SMOOTHING_PIPELINE: List[Tuple[str, int]] = [("average", 7), ("median", 3)]
_SMOOTHING_METHODS = {"average", "median", "mode", "minimum", "maximum"}


def parse_smoothing_spec(spec: Optional[str]) -> List[Tuple[str, int]]:
    """Parse the `smoothing` request value.

    "default" or empty -> DEFAULT_SMOOTHING_PIPELINE; "none" -> no smoothing;
    "method:size,method:size" -> custom chain (methods average, median, mode,
    minimum, maximum; odd sizes 3-25). Raises ValueError for anything else.
    """
    text = (spec or "").strip().lower()
    if text in ("", "default"):
        return list(DEFAULT_SMOOTHING_PIPELINE)
    if text == "none":
        return []
    pipeline: List[Tuple[str, int]] = []
    for item in text.split(","):
        method, sep, size_s = item.strip().partition(":")
        if not sep or method not in _SMOOTHING_METHODS or not size_s.strip().isdigit():
            raise ValueError(f"invalid smoothing step {item.strip()!r}; expected method:size, e.g. average:3")
        size = int(size_s)
        if size < 3 or size > 25 or size % 2 == 0:
            raise ValueError(f"smoothing size must be odd and 3-25, got {size}")
        pipeline.append((method, size))
    return pipeline


def format_smoothing(pipeline: List[Tuple[str, int]]) -> str:
    return ",".join(f"{m}:{s}" for m, s in pipeline) or "none"


def _raise_repo_http_error(*, operation: str, error: DSMSmoothSlopeAspectRepositoryError) -> None:
    logger.error("Failed to %s: %s", operation, error)
    raise HTTPException(
        status_code=500,
        detail={
            "error": "db_error",
            "message": f"Failed to {operation}: {error}",
        },
    )


class DSMSmoothSlopeAspectService:
    """Orchestrate System 3 DSM smoothing and slope/aspect generation."""

    def __init__(
        self,
        *,
        resolver: Optional[DSMSmoothSlopeAspectResolver] = None,
        runner: Optional[DSMSmoothSlopeAspectRunner] = None,
    ) -> None:
        self.resolver = resolver
        self.runner = runner or DSMSmoothSlopeAspectRunner()

    def run(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str],
        smoothing_pipeline: Optional[List[Tuple[str, int]]] = None,
    ) -> Dict[str, Any]:
        if smoothing_pipeline is None:
            smoothing_pipeline = list(DEFAULT_SMOOTHING_PIPELINE)
        repository = DSMSmoothSlopeAspectRepository(db)
        resolver = self.resolver or DSMSmoothSlopeAspectResolver(repository=repository)

        location, mapset, dsm_raster_name, dsm_type = self._resolve_dsm_context(
            resolver=resolver,
            user_id=user_id,
            session_id=session_id,
        )
        runner_owner = self._resolve_runner_owner(actinia_owner=actinia_owner)

        logger.info(
            "running DSM smoothing + slope/aspect (runner) (location=%s mapset=%s dsm=%s owner=%s)",
            location,
            mapset,
            dsm_raster_name,
            runner_owner,
        )

        execution_outputs = self._run_execution(
            location=location,
            mapset=mapset,
            dsm_raster_name=dsm_raster_name,
            runner_owner=runner_owner,
            smoothing_pipeline=smoothing_pipeline,
        )

        parameters = self._build_job_parameters(
            location=location,
            mapset=mapset,
            dsm_raster_name=dsm_raster_name,
            dsm_type=dsm_type,
            final_smoothed_name=execution_outputs["smoothed_dsm"],
            slope_name=execution_outputs["slope_raster"],
            aspect_name=execution_outputs["aspect_raster"],
        )
        parameters["smoothing"] = format_smoothing(smoothing_pipeline)

        self._insert_job(
            repository=repository,
            user_id=user_id,
            parameters=parameters,
        )
        self._cache_downstream_context(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            final_smoothed_name=execution_outputs["smoothed_dsm"],
            slope_name=execution_outputs["slope_raster"],
            aspect_name=execution_outputs["aspect_raster"],
        )

        logger.info(
            "DSM smoothing + slope/aspect completed (location=%s mapset=%s smoothed=%s slope=%s aspect=%s)",
            location,
            mapset,
            execution_outputs["smoothed_dsm"],
            execution_outputs["slope_raster"],
            execution_outputs["aspect_raster"],
        )

        return self._build_response(
            status="finished",
            location=location,
            mapset=mapset,
            session_id=session_id,
            dsm_raster_name=dsm_raster_name,
            dsm_type=dsm_type,
            final_smoothed_name=execution_outputs["smoothed_dsm"],
            slope_name=execution_outputs["slope_raster"],
            aspect_name=execution_outputs["aspect_raster"],
            parameters=parameters,
        )

    def _resolve_dsm_context(
        self,
        *,
        resolver: DSMSmoothSlopeAspectResolver,
        user_id: int,
        session_id: int,
    ) -> tuple[str, str, str, str]:
        return resolver.resolve_dsm_context_for_session(
            user_id=user_id,
            session_id=session_id,
        )

    @staticmethod
    def _resolve_runner_owner(*, actinia_owner: Optional[str]) -> str:
        if not actinia_owner or not str(actinia_owner).strip():
            raise RuntimeError("actinia_owner is required and must come from logged-in user")
        return sanitize_grass_name(str(actinia_owner).replace("-", "_"))

    def _run_execution(
        self,
        *,
        location: str,
        mapset: str,
        dsm_raster_name: str,
        runner_owner: str,
        smoothing_pipeline: List[Tuple[str, int]],
    ) -> Dict[str, str]:
        return self.runner.run_smoothing_and_slope_aspect(
            location=location,
            mapset=mapset,
            dsm_name=dsm_raster_name,
            smoothing_pipeline=smoothing_pipeline,
            runner_owner=runner_owner,
        )

    def _build_job_parameters(
        self,
        *,
        location: str,
        mapset: str,
        dsm_raster_name: str,
        dsm_type: str,
        final_smoothed_name: str,
        slope_name: str,
        aspect_name: str,
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "input_dsm_raster": dsm_raster_name,
            "input_dsm_type": dsm_type,
            "smoothed_dsm": final_smoothed_name,
            "slope_raster": slope_name,
            "aspect_raster": aspect_name,
            "result_manifest": self._build_result_manifest(
                location=location,
                mapset=mapset,
                final_smoothed_name=final_smoothed_name,
                slope_name=slope_name,
                aspect_name=aspect_name,
            ),
        }

    @staticmethod
    def _build_result_manifest(
        *,
        location: str,
        mapset: str,
        final_smoothed_name: str,
        slope_name: str,
        aspect_name: str,
    ) -> list[dict[str, Any]]:
        return [
            _RESULT_MANIFEST.result_entry(
                result_type="raster",
                result_format="grass_raster",
                path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=final_smoothed_name),
                metadata={"name": final_smoothed_name, "role": "smoothed_dsm"},
            ),
            _RESULT_MANIFEST.result_entry(
                result_type="raster",
                result_format="grass_raster",
                path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=slope_name),
                metadata={"name": slope_name, "role": "slope"},
            ),
            _RESULT_MANIFEST.result_entry(
                result_type="raster",
                result_format="grass_raster",
                path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=aspect_name),
                metadata={"name": aspect_name, "role": "aspect"},
            ),
        ]

    @staticmethod
    def _insert_job(
        *,
        repository: DSMSmoothSlopeAspectRepository,
        user_id: int,
        parameters: Dict[str, Any],
    ) -> None:
        try:
            repository.insert_job(
                user_id=user_id,
                job_type="dsm_smooth_slope_aspect",
                status="finished",
                parameters=parameters,
            )
        except DSMSmoothSlopeAspectRepositoryError as ex:
            _raise_repo_http_error(operation="insert job row", error=ex)

    @staticmethod
    def _cache_downstream_context(
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        final_smoothed_name: str,
        slope_name: str,
        aspect_name: str,
    ) -> None:
        _VALKEY_CACHE.set_slope_aspect_context_for_session(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            smoothed_dsm=final_smoothed_name,
            slope_raster=slope_name,
            aspect_raster=aspect_name,
        )

    @staticmethod
    def _build_response(
        *,
        status: str,
        location: str,
        mapset: str,
        session_id: int,
        dsm_raster_name: str,
        dsm_type: str,
        final_smoothed_name: str,
        slope_name: str,
        aspect_name: str,
        parameters: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "status": status,
            "message": "DSM smoothing and slope/aspect completed successfully.",
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "input_dsm_raster": dsm_raster_name,
            "input_dsm_type": dsm_type,
            "smoothed_dsm": final_smoothed_name,
            "slope_raster": slope_name,
            "aspect_raster": aspect_name,
            "smoothing": parameters.get("smoothing"),
            "result_manifest": parameters.get("result_manifest", []),
        }
