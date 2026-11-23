from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel

logger = logging.getLogger(__name__)


class PointsStaticParquetRepositoryError(RuntimeError):
    """Raised when a points-static parquet repository operation fails."""


class PointsStaticParquetRepository:
    """Database access for points-static parquet workflow operations."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "PointsStaticParquetRepository":
        """Bind a SQLAlchemy session for subsequent repository calls."""
        self.db = db
        return self

    def insert_job(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        parameters: Dict[str, Any],
        error_message: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> JobModel:
        """Insert a job row, persist result manifest, and commit."""
        active_db = self._resolve_db(db)
        try:
            derived_error_message = self._derive_error_message(
                status=status,
                error_message=error_message,
                parameters=parameters,
            )

            job_row = JobModel(
                user_id=user_id,
                job_type=job_type,
                status=status,
                error_message=derived_error_message,
                parameters=parameters,
            )
            active_db.add(job_row)
            active_db.flush()

            self.result_store.persist_result_manifest(
                db=active_db,
                job_id=int(job_row.id),
                user_id=user_id,
                manifest=(parameters or {}).get("result_manifest", []),
            )
            active_db.commit()
            return job_row
        except Exception as ex:
            self._raise_db_error(operation="insert_job", error=ex, db=active_db)

    def get_latest_smoothed_slope_aspect_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest successful System 3 context for the target session mapset."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            query = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == "dsm_smooth_slope_aspect")
                .order_by(JobModel.id.desc())
            )

            for job in query.yield_per(50):
                if not self._is_successful_job_status(job.status):
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                location = params.get("location")
                if not location:
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(location),
                    "mapset": target_mapset,
                    "input_dsm_raster": params.get("input_dsm_raster") or params.get("dsm_raster"),
                    "smoothed_dsm": params.get("smoothed_dsm") or params.get("smoothed_DSM") or "smoothed_DSM",
                    "slope_raster": params.get("slope_raster") or "slope",
                    "aspect_raster": params.get("aspect_raster") or "aspect",
                }
        except Exception as ex:
            self._raise_db_error(
                operation="get_latest_smoothed_slope_aspect_for_session",
                error=ex,
                db=active_db,
            )

        return None

    def get_latest_timeseries_nprocs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[int]:
        """Return nprocs preference from latest successful System 5 job for session mapset."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            query = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(
                    JobModel.job_type.in_(
                        [
                            "solar_radiation_analysis",
                            "solar_radiation_rsun",
                            "solar_radiation_rsun_parallel_day_time_chunks",
                        ]
                    )
                )
                .order_by(JobModel.id.desc())
            )

            for job in query.yield_per(50):
                if not self._is_successful_job_status(job.status):
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if str(params.get("mapset") or "").strip() != target_mapset:
                    continue

                for key in ("nprocs_effective", "nprocs_requested", "requested_nprocs", "nprocs"):
                    raw = params.get(key)
                    try:
                        v = int(raw)
                        if v > 0:
                            return v
                    except (TypeError, ValueError):
                        continue
                break
        except Exception as ex:
            self._raise_db_error(
                operation="get_latest_timeseries_nprocs_for_session",
                error=ex,
                db=active_db,
            )

        return None

    def get_latest_horizon_outputs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest successful horizon context for target session mapset."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            query = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == "horizon_analysis")
                .order_by(JobModel.id.desc())
            )

            for job in query.yield_per(50):
                if not self._is_successful_job_status(job.status):
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                base = params.get("horizon_output_base") or "horizon_DSM"
                try:
                    step = float(params.get("step") or 20.0)
                except (TypeError, ValueError):
                    step = 20.0

                if step <= 0:
                    step = 20.0

                outputs_raw = params.get("outputs") or []
                if isinstance(outputs_raw, list):
                    outputs = [str(x) for x in outputs_raw]
                elif isinstance(outputs_raw, tuple):
                    outputs = [str(x) for x in outputs_raw]
                else:
                    outputs = [str(outputs_raw)] if outputs_raw else []

                if not outputs:
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(params.get("location") or ""),
                    "mapset": target_mapset,
                    "horizon_output_base": str(base),
                    "step": float(step),
                    "outputs": outputs,
                }
        except Exception as ex:
            self._raise_db_error(
                operation="get_latest_horizon_outputs_for_session",
                error=ex,
                db=active_db,
            )

        return None

    def get_latest_buildings_vector_basename_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest buildings vector basename from System 2 fallback chain."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            query_system2 = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == "upload_import_real_dsm")
                .order_by(JobModel.id.desc())
            )

            for job in query_system2.yield_per(50):
                if not self._is_successful_job_status(job.status):
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                buildings_vector = (params.get("buildings_vector") or "").strip()
                if buildings_vector:
                    return {
                        "job_id": int(job.id),
                        "source": "upload_import_real_dsm",
                        "base_name": buildings_vector,
                    }

            query_system1 = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type.in_(["upload_import_vector", "upload_import_vector_dsm_dtm"]))
                .order_by(JobModel.id.desc())
            )

            for job in query_system1.yield_per(50):
                if not self._is_successful_job_status(job.status):
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                imports_raw = params.get("imports") or []
                if not isinstance(imports_raw, list):
                    continue

                for item in imports_raw:
                    if not isinstance(item, dict):
                        continue
                    if (item.get("module") or "").strip() != "v.import":
                        continue

                    output_name = (item.get("output") or "").strip()
                    if output_name:
                        return {
                            "job_id": int(job.id),
                            "source": "upload_import_vector",
                            "base_name": output_name,
                        }
        except Exception as ex:
            self._raise_db_error(
                operation="get_latest_buildings_vector_basename_for_session",
                error=ex,
                db=active_db,
            )

        return None

    def _resolve_db(self, db: Optional[Session]) -> Session:
        if db is not None:
            self.db = db
        if self.db is None:
            raise PointsStaticParquetRepositoryError(
                "PointsStaticParquetRepository requires a SQLAlchemy Session. "
                "Pass db=... or construct with PointsStaticParquetRepository(db)."
            )
        return self.db

    @staticmethod
    def _derive_error_message(
        *,
        status: str,
        error_message: Optional[str],
        parameters: Dict[str, Any],
    ) -> Optional[str]:
        status_norm = str(status or "").strip().lower()
        derived_error_message = error_message
        if not derived_error_message and status_norm in {"failed", "error"} and isinstance(parameters, dict):
            msg = parameters.get("error_message") or parameters.get("error") or parameters.get("message")
            if msg:
                derived_error_message = str(msg)
        return derived_error_message

    @staticmethod
    def _is_successful_job_status(status: Any) -> bool:
        status_norm = str(status or "").strip().lower()
        return status_norm in {"success", "finished"}

    def _raise_db_error(self, *, operation: str, error: Exception, db: Session) -> None:
        db.rollback()
        logger.exception("PointsStaticParquetRepository %s failed: %s", operation, error)
        raise PointsStaticParquetRepositoryError(f"Failed to {operation}: {error}") from error
