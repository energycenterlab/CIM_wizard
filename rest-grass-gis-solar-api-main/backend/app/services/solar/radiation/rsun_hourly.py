from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.core.result_manifest import ResultManifest
from backend.app.db.repositories.rsun_hourly import RSunHourlyRepository, RSunHourlyRepositoryError
from backend.app.services.solar.radiation.rsun_hourly_support import RSunHourlyResolver, RSunHourlyRunner
from backend.app.utils.geodata import sanitize_grass_name

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()


class RSunHourlyService:
    """Orchestrate System 5 r.sun hourly workflow."""

    def __init__(
        self,
        *,
        db: Session,
        repository: Optional[RSunHourlyRepository] = None,
        resolver: Optional[RSunHourlyResolver] = None,
        runner: Optional[RSunHourlyRunner] = None,
    ) -> None:
        self.db = db
        self.repository = repository.bind(db) if repository is not None else RSunHourlyRepository(db)
        self.resolver = resolver or RSunHourlyResolver(repository=self.repository)
        self.runner = runner or RSunHourlyRunner()

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str] = None,
        horizon_basename: str = "horizon_DSM",
        horizon_step: float = 20.0,
        albedo_value: float = 0.2,
        nprocs: int = 8,
        linke_values: Optional[List[float]] = None,
    ) -> Dict[str, Any]:
        logger.info(
            "System6 rsun: starting solar radiation analysis",
            extra={
                "user_id": user_id,
                "session_id": session_id,
                "nprocs_requested": nprocs,
            },
        )

        try:
            location, mapset, elevation, slope, aspect = self._resolve_rsun_inputs(
                user_id=user_id,
                session_id=session_id,
            )
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"System6 rsun: input resolution failed: {e}")
            raise HTTPException(
                status_code=500,
                detail={"error": "input_resolution_error", "message": str(e)},
            )

        rsun_days, rsun_times, linke_series = self._resolve_calculation_parameters(
            linke_values=linke_values,
        )
        owner = self._resolve_owner(actinia_owner=actinia_owner)

        horizon_basename_norm, horizon_step_norm = self._normalize_horizon_inputs(
            user_id=user_id,
            session_id=session_id,
            horizon_basename=horizon_basename,
            horizon_step=horizon_step,
        )

        logger.info(
            "System6 rsun: normalized horizon inputs",
            extra={
                "horizon_basename": horizon_basename_norm,
                "horizon_step_raw": horizon_step,
                "horizon_step_norm": horizon_step_norm,
                "horizon_step_norm_type": type(horizon_step_norm).__name__,
            },
        )

        nprocs_int = self._sanitize_nprocs(nprocs=nprocs)

        logger.info(
            "System6 rsun: execution plan",
            extra={
                "parallel_over": "day_time_chunks",
                "days_count": len(rsun_days),
                "times_count": len(rsun_times),
                "nprocs_requested_sanitized": nprocs_int,
                "nprocs_effective_source": "runner_cpu_count_minus_2",
                "chunk_size_source": "runner_auto_from_nprocs_effective",
            },
        )

        job = self._insert_running_job(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            owner=owner,
            nprocs_requested=nprocs_int,
            horizon_basename=horizon_basename_norm,
            horizon_step=horizon_step_norm,
            rsun_days=rsun_days,
            rsun_times=rsun_times,
            linke_series=linke_series,
        )

        try:
            data = self._run_execution(
                location=location,
                mapset=mapset,
                elevation=elevation,
                slope=slope,
                aspect=aspect,
                horizon_basename=horizon_basename_norm,
                horizon_step=horizon_step_norm,
                albedo_value=albedo_value,
                nprocs=nprocs_int,
                rsun_days=rsun_days,
                rsun_times=rsun_times,
                linke_series=linke_series,
                owner=owner,
            )

            outputs = data.get("outputs", [])
            params = self._build_finished_parameters(
                location=location,
                mapset=mapset,
                outputs=outputs,
                data=data,
                job_parameters=dict(job.parameters or {}),
            )

            self.repository.mark_job_finished(
                job_id=int(job.id),
                user_id=user_id,
                parameters=params,
            )

            return self._build_response(
                session_id=session_id,
                location=location,
                mapset=mapset,
                outputs_count=len(outputs),
                nprocs_requested=nprocs_int,
                nprocs_effective=data.get("nprocs_effective") if isinstance(data, dict) else None,
                result_manifest=params.get("result_manifest", []),
            )

        except Exception as e:
            self.db.rollback()

            self.repository.mark_job_failed(
                job_id=int(job.id),
                error_message=str(e),
            )

            logger.error(f"System6 rsun analysis failed: {e}")
            raise HTTPException(
                status_code=500,
                detail={"error": "rsun_execution_failed", "message": str(e)},
            )

    def _resolve_rsun_inputs(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str]:
        return self.resolver.resolve_rsun_inputs_for_session(
            user_id=user_id,
            session_id=session_id,
        )

    @staticmethod
    def _resolve_calculation_parameters(
        *,
        linke_values: Optional[List[float]],
    ) -> Tuple[List[int], List[float], List[float]]:
        rsun_days = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]
        default_linke = [3.5, 4.3, 4.0, 4.2, 4.6, 4.6, 4.4, 4.5, 4.3, 4.0, 4.4, 4.4]

        if linke_values is not None and len(linke_values) != len(rsun_days):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_linke_values",
                    "message": f"linke_values must have {len(rsun_days)} items.",
                },
            )

        linke_series = linke_values if linke_values is not None else default_linke
        rsun_times = [round(4.0 + (i * 0.25), 2) for i in range(73)]
        return rsun_days, rsun_times, linke_series

    @staticmethod
    def _resolve_owner(*, actinia_owner: Optional[str]) -> str:
        if not actinia_owner:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "missing_actinia_owner",
                    "message": "actinia_owner must be provided.",
                },
            )

        return sanitize_grass_name(str(actinia_owner).replace("-", "_"))

    def _normalize_horizon_inputs(
        self,
        *,
        user_id: int,
        session_id: int,
        horizon_basename: str,
        horizon_step: float,
    ) -> Tuple[str, float]:
        horizon_basename_norm = (horizon_basename or "horizon_DSM").strip().rstrip("_")

        try:
            hs = float(horizon_step)
            if abs(hs - round(hs)) < 1e-9:
                horizon_step_norm: float | int = int(round(hs))
            else:
                horizon_step_norm = hs
        except Exception:
            horizon_step_norm = 20

        resolved_horizon_base, resolved_horizon_step = self.resolver.resolve_horizon_context_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if horizon_basename_norm != resolved_horizon_base:
            logger.warning(
                "System6 rsun: requested horizon_basename=%s differs from resolved=%s; using resolved value.",
                horizon_basename_norm,
                resolved_horizon_base,
            )
            horizon_basename_norm = resolved_horizon_base

        if abs(float(horizon_step_norm) - float(resolved_horizon_step)) > 1e-9:
            logger.warning(
                "System6 rsun: requested horizon_step=%s differs from resolved=%s; using resolved value.",
                horizon_step_norm,
                resolved_horizon_step,
            )
            hs = float(resolved_horizon_step)
            if abs(hs - round(hs)) < 1e-9:
                horizon_step_norm = int(round(hs))
            else:
                horizon_step_norm = hs

        return horizon_basename_norm, horizon_step_norm

    @staticmethod
    def _sanitize_nprocs(*, nprocs: int) -> int:
        try:
            nprocs_int = max(1, int(nprocs))
        except Exception:
            nprocs_int = 1
        return nprocs_int

    def _insert_running_job(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        owner: str,
        nprocs_requested: int,
        horizon_basename: str,
        horizon_step: float,
        rsun_days: List[int],
        rsun_times: List[float],
        linke_series: List[float],
    ) -> Any:
        try:
            return self.repository.insert_job(
                user_id=user_id,
                job_type="solar_radiation_analysis",
                status="running",
                parameters={
                    "session_id": session_id,
                    "location": location,
                    "mapset": mapset,
                    "owner": owner,
                    "nprocs_requested": nprocs_requested,
                    "horizon_basename": horizon_basename,
                    "horizon_step": horizon_step,
                    "rsun_days": rsun_days,
                    "rsun_times": rsun_times,
                    "linke_series": linke_series,
                    "result_manifest": [],
                },
            )
        except RSunHourlyRepositoryError as ex:
            logger.error("Failed to insert job row: %s", ex)
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "db_error",
                    "message": f"Failed to insert job row: {ex}",
                },
            )

    def _run_execution(
        self,
        *,
        location: str,
        mapset: str,
        elevation: str,
        slope: str,
        aspect: str,
        horizon_basename: str,
        horizon_step: float,
        albedo_value: float,
        nprocs: int,
        rsun_days: List[int],
        rsun_times: List[float],
        linke_series: List[float],
        owner: str,
    ) -> Dict[str, Any]:
        return self.runner.run_grass_parallel_rsun_in_container(
            location=location,
            mapset=mapset,
            elevation=elevation,
            slope=slope,
            aspect=aspect,
            horizon_basename=horizon_basename,
            horizon_step=horizon_step,
            albedo_value=albedo_value,
            nprocs=nprocs,
            rsun_days=rsun_days,
            rsun_times=rsun_times,
            linke_series=linke_series,
            owner=owner,
        )

    def _build_finished_parameters(
        self,
        *,
        location: str,
        mapset: str,
        outputs: List[Dict[str, Any]],
        data: Dict[str, Any],
        job_parameters: Dict[str, Any],
    ) -> Dict[str, Any]:
        params = dict(job_parameters or {})
        params["outputs_count"] = len(outputs)
        params["result_manifest"] = self._build_result_manifest(
            location=location,
            mapset=mapset,
            outputs=outputs,
        )

        self._merge_runner_metadata(params=params, data=data)
        return params

    @staticmethod
    def _build_result_manifest(
        *,
        location: str,
        mapset: str,
        outputs: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        return _RESULT_MANIFEST.unique_manifest(
            [
                _RESULT_MANIFEST.result_entry(
                    result_type="raster",
                    result_format="grass_raster",
                    path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=str(item.get("beam"))),
                    metadata={"name": str(item.get("beam")), "kind": "beam"},
                )
                for item in outputs
                if isinstance(item, dict) and str(item.get("beam") or "").strip()
            ]
            + [
                _RESULT_MANIFEST.result_entry(
                    result_type="raster",
                    result_format="grass_raster",
                    path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=str(item.get("diff"))),
                    metadata={"name": str(item.get("diff")), "kind": "diff"},
                )
                for item in outputs
                if isinstance(item, dict) and str(item.get("diff") or "").strip()
            ]
        )

    @staticmethod
    def _merge_runner_metadata(*, params: Dict[str, Any], data: Dict[str, Any]) -> None:
        if isinstance(data, dict):
            if "cpu_count" in data:
                params["cpu_count"] = data.get("cpu_count")
            if "usable_cores" in data:
                params["usable_cores"] = data.get("usable_cores")
            if "requested_nprocs" in data:
                params["nprocs_requested"] = data.get("requested_nprocs")
            if "nprocs_effective" in data:
                params["nprocs_effective"] = data.get("nprocs_effective")
            if "time_chunk_size" in data:
                params["time_chunk_size"] = data.get("time_chunk_size")
            if "progress_file" in data:
                params["progress_file"] = data.get("progress_file")
            if "error_file" in data:
                params["error_file"] = data.get("error_file")

    @staticmethod
    def _build_response(
        *,
        session_id: int,
        location: str,
        mapset: str,
        outputs_count: int,
        nprocs_requested: int,
        nprocs_effective: Any,
        result_manifest: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            "status": "finished",
            "message": "Solar radiation analysis completed successfully.",
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "outputs_count": outputs_count,
            "nprocs_requested": nprocs_requested,
            "nprocs_effective": nprocs_effective,
            "result_manifest": result_manifest,
        }
