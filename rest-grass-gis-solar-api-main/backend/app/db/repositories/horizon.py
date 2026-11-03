from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel

logger = logging.getLogger(__name__)


class HorizonRepositoryError(RuntimeError):
    """Raised when a horizon repository operation fails."""


class HorizonRepository:
    """Database access for horizon workflow operations."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "HorizonRepository":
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
        """Insert a `JobModel` row, persist manifest, and commit."""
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

    def get_latest_job_for_session_and_type(
        self,
        *,
        user_id: int,
        session_id: int,
        job_type: str,
        db: Optional[Session] = None,
    ) -> Optional[Dict[str, Any]]:
        """Return latest valid smoothed DSM context payload for a session/job type."""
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

                location = params.get("location")
                smoothed_dsm = params.get("smoothed_dsm") or params.get("smoothed_DSM") or "smoothed_DSM"
                if not location:
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(location),
                    "mapset": target_mapset,
                    "smoothed_dsm": str(smoothed_dsm),
                }
        except Exception as ex:
            self._raise_db_error(operation="get_latest_job_for_session_and_type", error=ex, db=active_db)

        return None

    def _resolve_db(self, db: Optional[Session]) -> Session:
        if db is not None:
            self.db = db
        if self.db is None:
            raise HorizonRepositoryError(
                "HorizonRepository requires a SQLAlchemy Session. "
                "Pass db=... or construct with HorizonRepository(db)."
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
        logger.exception("HorizonRepository %s failed: %s", operation, error)
        raise HorizonRepositoryError(f"Failed to {operation}: {error}") from error
