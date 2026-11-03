from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel

logger = logging.getLogger(__name__)


class RSunHourlyRepositoryError(RuntimeError):
    """Raised when an r.sun hourly repository operation fails."""


class RSunHourlyRepository:
    """Database access for System 5 (r.sun hourly) workflows."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "RSunHourlyRepository":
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
        """Insert a job row, persist result manifest, commit, and refresh."""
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
            active_db.refresh(job_row)
            return job_row
        except Exception as ex:
            self._raise_db_error(operation="insert_job", error=ex, db=active_db)

    def get_latest_job_for_session_and_type(
        self,
        *,
        user_id: int,
        session_id: int,
        job_type: str,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest successful job payload for a given session/job type."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            jobs = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == job_type)
                .order_by(JobModel.id.desc())
                .all()
            )

            for job in jobs:
                job_status = (getattr(job, "status", "") or "").strip().lower()
                if job_status and job_status not in {"success", "finished"}:
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                return {
                    "job_id": int(job.id),
                    "parameters": params,
                }
        except Exception as ex:
            self._raise_db_error(
                operation="get_latest_job_for_session_and_type",
                error=ex,
                db=active_db,
            )

        return None

    def get_latest_rsun_inputs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest usable smoothed DSM + slope/aspect context for the session."""
        active_db = self._resolve_db(db)
        target_mapset = f"session_{session_id}"

        try:
            jobs = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == "dsm_smooth_slope_aspect")
                .order_by(JobModel.id.desc())
                .all()
            )

            for job in jobs:
                job_status = (getattr(job, "status", "") or "").strip().lower()
                if job_status and job_status not in {"success", "finished"}:
                    continue

                params: Dict[str, Any] = job.parameters or {}
                mp = params.get("mapset")
                if mp != target_mapset:
                    continue

                location = params.get("location")
                elevation = params.get("smoothed_DSM") or params.get("smoothed_dsm")
                slope = params.get("slope_raster") or params.get("slope")
                aspect = params.get("aspect_raster") or params.get("aspect")
                if not (location and elevation and slope and aspect):
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(location),
                    "mapset": str(mp),
                    "elevation": str(elevation),
                    "slope": str(slope),
                    "aspect": str(aspect),
                }
        except Exception as ex:
            self._raise_db_error(operation="get_latest_rsun_inputs_for_session", error=ex, db=active_db)

        return None

    def get_latest_horizon_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest usable horizon context for the session."""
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
                job_status = (getattr(job, "status", "") or "").strip().lower()
                if job_status and job_status not in {"success", "finished"}:
                    continue

                params: Dict[str, Any] = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                base = (params.get("horizon_output_base") or "horizon_DSM").strip()
                try:
                    step = float(params.get("step") or 20.0)
                except (TypeError, ValueError):
                    step = 20.0

                outputs_raw = params.get("outputs") or []
                if isinstance(outputs_raw, list):
                    outputs = [str(x) for x in outputs_raw if str(x).strip()]
                elif isinstance(outputs_raw, tuple):
                    outputs = [str(x) for x in outputs_raw if str(x).strip()]
                else:
                    outputs = [str(outputs_raw)] if outputs_raw else []

                if not outputs:
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(params.get("location") or ""),
                    "mapset": target_mapset,
                    "horizon_output_base": base,
                    "step": step,
                    "outputs": outputs,
                }
        except Exception as ex:
            self._raise_db_error(operation="get_latest_horizon_context_for_session", error=ex, db=active_db)

        return None

    def mark_job_finished(
        self,
        *,
        job_id: int,
        user_id: int,
        parameters: Dict[str, Any],
        db: Optional[Session] = None,
    ) -> JobModel:
        """Mark a job as finished, update parameters, persist manifest, and commit."""
        active_db = self._resolve_db(db)
        try:
            job_row = active_db.query(JobModel).filter(JobModel.id == int(job_id)).first()
            if job_row is None:
                raise RSunHourlyRepositoryError(f"Job not found: id={job_id}")

            job_row.status = "finished"
            job_row.parameters = parameters
            self.result_store.persist_result_manifest(
                db=active_db,
                job_id=int(job_row.id),
                user_id=user_id,
                manifest=(parameters or {}).get("result_manifest", []),
            )
            active_db.commit()
            active_db.refresh(job_row)
            return job_row
        except Exception as ex:
            self._raise_db_error(operation="mark_job_finished", error=ex, db=active_db)

    def mark_job_failed(
        self,
        *,
        job_id: int,
        error_message: str,
        db: Optional[Session] = None,
    ) -> Optional[JobModel]:
        """Mark a job as failed and persist error fields; no-op if job row is missing."""
        active_db = self._resolve_db(db)
        try:
            job_row = active_db.query(JobModel).filter(JobModel.id == int(job_id)).first()
            if job_row is None:
                return None

            job_row.status = "failed"
            job_row.error_message = str(error_message)
            current_params = dict(job_row.parameters or {})
            current_params["error"] = str(error_message)
            current_params["error_message"] = str(error_message)
            job_row.parameters = current_params
            active_db.commit()
            active_db.refresh(job_row)
            return job_row
        except Exception as ex:
            self._raise_db_error(operation="mark_job_failed", error=ex, db=active_db)

    def _resolve_db(self, db: Optional[Session]) -> Session:
        if db is not None:
            self.db = db
        if self.db is None:
            raise RSunHourlyRepositoryError(
                "RSunHourlyRepository requires a SQLAlchemy Session. "
                "Pass db=... or construct with RSunHourlyRepository(db)."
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

    def _raise_db_error(self, *, operation: str, error: Exception, db: Session) -> None:
        db.rollback()
        logger.exception("RSunHourlyRepository %s failed: %s", operation, error)
        raise RSunHourlyRepositoryError(f"Failed to {operation}: {error}") from error
