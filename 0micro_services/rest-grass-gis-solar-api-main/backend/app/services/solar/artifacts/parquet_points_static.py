from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.parquet_points_static import (
    PointsStaticParquetRepository,
    PointsStaticParquetRepositoryError,
)
from backend.app.services.solar.artifacts.parquet_points_static_artifacts import (
    PointsStaticParquetArtifacts,
)
from backend.app.services.solar.artifacts.parquet_points_static_support import (
    PointsStaticParquetResolver,
    PointsStaticParquetRunner,
)
from backend.app.services.solar.artifacts.parquet_points_static_timeseries import (
    PointsStaticParquetTimeseriesOrchestrator,
)
from backend.app.utils.geodata import sanitize_grass_name

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()

RSUN_DAYS = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]
RSUN_START_MIN = 4 * 60
RSUN_END_MIN = 22 * 60
RSUN_STEP_MIN = 15

class PointsStaticParquetService:
    def __init__(
        self,
        *,
        db: Session,
        repository: Optional[PointsStaticParquetRepository] = None,
        resolver: Optional[PointsStaticParquetResolver] = None,
        runner: Optional[PointsStaticParquetRunner] = None,
        artifacts: Optional[PointsStaticParquetArtifacts] = None,
        timeseries_orchestrator: Optional[PointsStaticParquetTimeseriesOrchestrator] = None,
    ) -> None:
        self.db = db
        self.repository = repository or PointsStaticParquetRepository(db)
        self.resolver = resolver or PointsStaticParquetResolver(repository=self.repository)
        self.runner = runner or PointsStaticParquetRunner()
        self.artifacts = artifacts or PointsStaticParquetArtifacts()
        self.timeseries_orchestrator = timeseries_orchestrator or PointsStaticParquetTimeseriesOrchestrator(
            runner=self.runner,
            artifacts=self.artifacts,
        )

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: str,
        nprocs: int = 10,
    ) -> Dict[str, Any]:
        location, mapset, input_dsm_raster, smoothed_dsm, slope_r, aspect_r = self._resolve_upstream_context(
            user_id=user_id,
            session_id=session_id,
        )
        owner = self._sanitize_owner(actinia_owner)

        buildings_vec = self.resolver.resolve_buildings_vector_for_session(
            user_id=user_id,
            session_id=session_id,
            location=location,
            fs_owner=owner,
        )
        logger.info(
            "points_static_parquet: starting (location=%s mapset=%s owner=%s)",
            location,
            mapset,
            owner,
        )

        horizon_base, step, horizon_outputs = self.resolver.resolve_horizon_outputs_for_session(
            user_id=user_id,
            session_id=session_id,
        )

        timeseries_mode = "per_day"
        timeseries_chunksize = 250_000
        try:
            timeseries_nprocs_requested = max(1, int(nprocs))
        except (TypeError, ValueError):
            timeseries_nprocs_requested = 10
        logger.info(
            "points_static_parquet: using nprocs=%s from request",
            timeseries_nprocs_requested,
        )

        horizon_rasters = self._select_horizon_rasters(
            horizon_base=horizon_base,
            horizon_outputs=horizon_outputs,
        )

        paths = self._build_paths(
            session_id=session_id,
            location=location,
            mapset=mapset,
        )

        self._run_static_phase(
            location=location,
            mapset=mapset,
            owner=owner,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            buildings_vec=buildings_vec,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_rasters=horizon_rasters,
            csv_path_container=paths["csv_path_container"],
            csv_path_host=paths["csv_path_host"],
            out_parquet_path=paths["out_parquet_path"],
        )

        ts_metrics = self._run_timeseries_phase(
            location=location,
            mapset=mapset,
            owner=owner,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            buildings_vec=buildings_vec,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_rasters=horizon_rasters,
            ts_dir_container=paths["ts_dir_container"],
            ts_dir_host=paths["ts_dir_host"],
            out_parquet_dir=paths["out_parquet_dir"],
            timeseries_mode=timeseries_mode,
            timeseries_chunksize=timeseries_chunksize,
            timeseries_nprocs_requested=timeseries_nprocs_requested,
        )

        status = "finished"
        result_manifest = self._build_result_manifest(
            out_parquet_path=paths["out_parquet_path"],
            timeseries_root=paths["timeseries_root"],
        )
        parameters = self._build_parameters(
            location=location,
            mapset=mapset,
            buildings_vec=buildings_vec,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_base=horizon_base,
            step=step,
            horizon_rasters=horizon_rasters,
            out_parquet_path=paths["out_parquet_path"],
            timeseries_root=paths["timeseries_root"],
            ts_metrics=ts_metrics,
            result_manifest=result_manifest,
        )

        self._insert_job_rows(
            user_id=user_id,
            status=status,
            parameters=parameters,
            location=location,
            mapset=mapset,
            timeseries_root=paths["timeseries_root"],
            ts_metrics=ts_metrics,
        )

        self._set_points_static_context(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            out_parquet_path=paths["out_parquet_path"],
            timeseries_root=paths["timeseries_root"],
        )

        logger.info(
            "Jobs inserted (user_id=%s session_id=%s location=%s mapset=%s)",
            user_id,
            session_id,
            location,
            mapset,
        )

        return self._build_response(
            status=status,
            session_id=session_id,
            location=location,
            mapset=mapset,
            buildings_vec=buildings_vec,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_base=horizon_base,
            step=step,
            horizon_rasters=horizon_rasters,
            out_parquet_path=paths["out_parquet_path"],
            timeseries_root=paths["timeseries_root"],
            ts_metrics=ts_metrics,
            result_manifest=result_manifest,
        )

    def _resolve_upstream_context(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str, str]:
        return self.resolver.resolve_smoothed_slope_aspect_for_session(
            user_id=user_id,
            session_id=session_id,
        )

    @staticmethod
    def _sanitize_owner(actinia_owner: str) -> str:
        if not actinia_owner or not str(actinia_owner).strip():
            raise RuntimeError("actinia_owner is required and must come from the logged-in user")
        return sanitize_grass_name(str(actinia_owner).replace("-", "_"))

    def _select_horizon_rasters(
        self,
        *,
        horizon_base: str,
        horizon_outputs: List[str],
    ) -> List[str]:
        horizon_rasters = [h for h in horizon_outputs if str(h).startswith(str(horizon_base) + "_")]
        horizon_rasters = sorted(horizon_rasters, key=PointsStaticParquetArtifacts.extract_angle_suffix)

        if not horizon_rasters:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "horizon_outputs_empty",
                    "message": "Horizon outputs list is empty or invalid for this session.",
                },
            )

        return horizon_rasters

    def _build_paths(
        self,
        *,
        session_id: int,
        location: str,
        mapset: str,
    ) -> Dict[str, str]:
        userdata_root = str(settings.USERDATA_CONTAINER_ROOT or "").strip()
        if not userdata_root:
            raise RuntimeError("USERDATA_CONTAINER_ROOT is not set.")

        workspace_tmp_container = str(settings.WORKSPACE_TMP_CONTAINER_ROOT or "").strip()
        if not workspace_tmp_container:
            raise RuntimeError("WORKSPACE_TMP_CONTAINER_ROOT is not set.")

        workspace_tmp_host_setting = str(settings.WORKSPACE_TMP_HOST_ROOT or "").strip()
        if not workspace_tmp_host_setting:
            raise RuntimeError("WORKSPACE_TMP_HOST_ROOT is not set.")

        workspace_tmp_host = str(workspace_tmp_host_setting)

        tmp_session_container_dir = f"{workspace_tmp_container.rstrip('/')}/session_{session_id}"
        tmp_session_host_dir = os.path.join(workspace_tmp_host, f"session_{session_id}")
        os.makedirs(tmp_session_host_dir, exist_ok=True)

        csv_name = "points_static.csv"
        csv_path_container = f"{tmp_session_container_dir}/{csv_name}"
        csv_path_host = os.path.join(tmp_session_host_dir, csv_name)

        ts_dir_container = f"{tmp_session_container_dir}/timeseries"
        ts_dir_host = os.path.join(tmp_session_host_dir, "timeseries")
        os.makedirs(ts_dir_host, exist_ok=True)

        out_parquet_dir = os.path.join(
            settings.FILE_STORAGE_ROOT,
            "points_clearsky",
            f"{location}",
            f"{mapset}",
        )
        out_parquet_path = os.path.join(out_parquet_dir, "points_static.parquet")
        timeseries_root = os.path.join(out_parquet_dir, "points_clearsky_timeseries.parquet")

        logger.info(
            "points_static_parquet: tmp paths (container_csv=%s host_csv=%s container_ts=%s host_ts=%s)",
            csv_path_container,
            csv_path_host,
            ts_dir_container,
            ts_dir_host,
        )

        return {
            "csv_path_container": csv_path_container,
            "csv_path_host": csv_path_host,
            "ts_dir_container": ts_dir_container,
            "ts_dir_host": ts_dir_host,
            "out_parquet_dir": out_parquet_dir,
            "out_parquet_path": out_parquet_path,
            "timeseries_root": timeseries_root,
        }

    def _run_static_phase(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        buildings_vec: str,
        slope_r: str,
        aspect_r: str,
        horizon_rasters: List[str],
        csv_path_container: str,
        csv_path_host: str,
        out_parquet_path: str,
    ) -> None:
        stdout_static = self.runner.run_static_phase(
            location=location,
            mapset=mapset,
            owner=owner,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            buildings_vec=buildings_vec,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_rasters=horizon_rasters,
            csv_path_container=csv_path_container,
        )
        logger.info("Static phase finished. stdout=%r", (stdout_static or "").strip()[:300])

        if not os.path.exists(csv_path_host):
            raise RuntimeError(
                "CSV export not found on host after GRASS static phase.\n"
                f"Expected: {csv_path_host}\n"
                f"(container path was: {csv_path_container})"
            )

        try:
            self.artifacts.write_points_static_parquet(
                csv_path=csv_path_host,
                out_parquet_path=out_parquet_path,
                horizon_rasters=horizon_rasters,
            )
            logger.info("Points_static.parquet written: %s", out_parquet_path)
        finally:
            try:
                if os.path.exists(csv_path_host):
                    os.remove(csv_path_host)
                    logger.info("Temp static CSV removed: %s", csv_path_host)
            except Exception as ex:
                logger.warning("Failed to remove temp static CSV: %s (%s)", csv_path_host, ex)

    def _run_timeseries_phase(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        buildings_vec: str,
        slope_r: str,
        aspect_r: str,
        horizon_rasters: List[str],
        ts_dir_container: str,
        ts_dir_host: str,
        out_parquet_dir: str,
        timeseries_mode: str,
        timeseries_chunksize: int,
        timeseries_nprocs_requested: int,
    ) -> Dict[str, Any]:
        stdout = self.runner.run_timeseries_phase(
            location=location,
            mapset=mapset,
            owner=owner,
            input_dsm_raster=input_dsm_raster,
            smoothed_dsm=smoothed_dsm,
            buildings_vec=buildings_vec,
            slope_r=slope_r,
            aspect_r=aspect_r,
            horizon_rasters=horizon_rasters,
            ts_dir_container=ts_dir_container,
            timeseries_mode=timeseries_mode,
            timeseries_nprocs_requested=timeseries_nprocs_requested,
            rsun_days=RSUN_DAYS,
            rsun_start_min=RSUN_START_MIN,
            rsun_end_min=RSUN_END_MIN,
            rsun_step_min=RSUN_STEP_MIN,
        )
        logger.info("Timeseries phase finished. stdout=%r", (stdout or "").strip()[:300])
        return self.timeseries_orchestrator.materialize_from_runner_output(
            stdout=stdout,
            ts_dir_host=ts_dir_host,
            ts_dir_container=ts_dir_container,
            out_parquet_dir=out_parquet_dir,
            timeseries_chunksize=timeseries_chunksize,
            timeseries_nprocs_requested=timeseries_nprocs_requested,
        )

    @staticmethod
    def _build_result_manifest(*, out_parquet_path: str, timeseries_root: str) -> List[Dict[str, Any]]:
        return _RESULT_MANIFEST.unique_manifest(
            [
                _RESULT_MANIFEST.result_entry(
                    result_type="tabular",
                    result_format="parquet",
                    path=out_parquet_path,
                    metadata={"name": "points_static.parquet"},
                ),
                _RESULT_MANIFEST.result_entry(
                    result_type="tabular",
                    result_format="parquet",
                    path=timeseries_root,
                    metadata={"name": "points_clearsky_timeseries.parquet"},
                ),
            ]
        )

    @staticmethod
    def _build_parameters(
        *,
        location: str,
        mapset: str,
        buildings_vec: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        slope_r: str,
        aspect_r: str,
        horizon_base: str,
        step: float,
        horizon_rasters: List[str],
        out_parquet_path: str,
        timeseries_root: str,
        ts_metrics: Dict[str, Any],
        result_manifest: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "buildings_vector": buildings_vec,
            "input_dsm_raster": input_dsm_raster,
            "smoothed_dsm": smoothed_dsm,
            "slope_raster": slope_r,
            "aspect_raster": aspect_r,
            "horizon_output_base": horizon_base,
            "horizon_step": step,
            "horizon_outputs_count": len(horizon_rasters),
            "parquet_path": out_parquet_path,
            "timeseries_root": timeseries_root,
            "timeseries_partitions_written": ts_metrics["timeseries_partitions_written"],
            "timeseries_partitions_skipped_existing": ts_metrics["timeseries_partitions_skipped_existing"],
            "timeseries_partitions_missing_csv": ts_metrics["timeseries_partitions_missing_csv"],
            "timeseries_partitions_compacted": ts_metrics["timeseries_partitions_compacted"],
            "timeseries_partitions_already_single": ts_metrics["timeseries_partitions_already_single"],
            "timeseries_nprocs_requested": ts_metrics["timeseries_nprocs_requested"],
            "timeseries_nprocs_effective": ts_metrics["timeseries_nprocs_effective"],
            "result_manifest": result_manifest,
        }

    def _insert_job_rows(
        self,
        *,
        user_id: int,
        status: str,
        parameters: Dict[str, Any],
        location: str,
        mapset: str,
        timeseries_root: str,
        ts_metrics: Dict[str, Any],
    ) -> None:
        self._insert_job_row(
            user_id=user_id,
            job_type="points_static_parquet",
            status=status,
            parameters=parameters,
        )

        self._insert_job_row(
            user_id=user_id,
            job_type="points_clearsky_timeseries_parquet",
            status=status,
            parameters={
                "location": location,
                "mapset": mapset,
                "timeseries_root": timeseries_root,
                "timeseries_partitions_written": ts_metrics["timeseries_partitions_written"],
                "timeseries_partitions_skipped_existing": ts_metrics["timeseries_partitions_skipped_existing"],
                "timeseries_partitions_missing_csv": ts_metrics["timeseries_partitions_missing_csv"],
                "timeseries_partitions_compacted": ts_metrics["timeseries_partitions_compacted"],
                "timeseries_partitions_already_single": ts_metrics["timeseries_partitions_already_single"],
                "timeseries_nprocs_requested": ts_metrics["timeseries_nprocs_requested"],
                "timeseries_nprocs_effective": ts_metrics["timeseries_nprocs_effective"],
                "result_manifest": [
                    _RESULT_MANIFEST.result_entry(
                        result_type="tabular",
                        result_format="parquet",
                        path=timeseries_root,
                        metadata={"name": "points_clearsky_timeseries.parquet"},
                    )
                ],
            },
        )

    def _insert_job_row(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        parameters: Dict[str, Any],
        error_message: Optional[str] = None,
    ) -> Any:
        try:
            return self.repository.insert_job(
                user_id=user_id,
                job_type=job_type,
                status=status,
                error_message=error_message,
                parameters=parameters,
            )
        except PointsStaticParquetRepositoryError as ex:
            logger.error("Failed to insert job row: %s", ex)
            raise HTTPException(
                status_code=500,
                detail={"error": "db_error", "message": f"Failed to insert job row: {ex}"},
            )

    @staticmethod
    def _set_points_static_context(
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        out_parquet_path: str,
        timeseries_root: str,
    ) -> None:
        _VALKEY_CACHE.set_points_static_context_for_session(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            parquet_path=out_parquet_path,
            timeseries_root=timeseries_root,
        )

    @staticmethod
    def _build_response(
        *,
        status: str,
        session_id: int,
        location: str,
        mapset: str,
        buildings_vec: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        slope_r: str,
        aspect_r: str,
        horizon_base: str,
        step: float,
        horizon_rasters: List[str],
        out_parquet_path: str,
        timeseries_root: str,
        ts_metrics: Dict[str, Any],
        result_manifest: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return {
            "status": status,
            "message": "points_static.parquet & points_clearsky_timeseries.parquet created successfully.",
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "buildings_vector": buildings_vec,
            "input_dsm_raster": input_dsm_raster,
            "smoothed_dsm": smoothed_dsm,
            "slope_raster": slope_r,
            "aspect_raster": aspect_r,
            "horizon_output_base": horizon_base,
            "horizon_step": step,
            "horizon_outputs_count": len(horizon_rasters),
            "parquet_path": out_parquet_path,
            "timeseries_root": timeseries_root,
            "timeseries_partitions_compacted": ts_metrics["timeseries_partitions_compacted"],
            "timeseries_partitions_already_single": ts_metrics["timeseries_partitions_already_single"],
            "nprocs_requested": ts_metrics["timeseries_nprocs_requested"],
            "nprocs_effective": ts_metrics["timeseries_nprocs_effective"],
            "result_manifest": result_manifest,
        }
