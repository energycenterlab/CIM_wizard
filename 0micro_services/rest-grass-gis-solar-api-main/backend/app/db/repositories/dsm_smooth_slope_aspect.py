from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel

logger = logging.getLogger(__name__)


class DSMSmoothSlopeAspectRepositoryError(RuntimeError):
    """Raised when a DSM smooth/slope/aspect repository operation fails."""


class DSMSmoothSlopeAspectRepository:
    """Database access for the DSM smooth/slope/aspect workflow."""

    def __init__(self, db: Session):
        self.db = db
        self.result_store = ResultStore()

    def insert_job(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        parameters: Dict[str, Any],
        error_message: Optional[str] = None,
    ) -> JobModel:
        """Insert a job row, persist result manifest, and commit."""
        try:
            status_norm = str(status or "").strip().lower()
            derived_error_message = error_message
            if (
                not derived_error_message
                and status_norm in {"failed", "error"}
                and isinstance(parameters, dict)
            ):
                msg = parameters.get("error_message") or parameters.get("error") or parameters.get("message")
                if msg:
                    derived_error_message = str(msg)

            job_row = JobModel(
                user_id=user_id,
                job_type=job_type,
                status=status,
                error_message=derived_error_message,
                parameters=parameters,
            )
            self.db.add(job_row)
            self.db.flush()
            self.result_store.persist_result_manifest(
                db=self.db,
                job_id=int(job_row.id),
                user_id=user_id,
                manifest=(parameters or {}).get("result_manifest", []),
            )
            self.db.commit()
            return job_row
        except Exception as ex:
            self.db.rollback()
            logger.error("Failed to insert job row: %s", ex)
            raise DSMSmoothSlopeAspectRepositoryError(str(ex)) from ex

    def get_latest_job_for_session_and_type(
        self,
        *,
        user_id: int,
        session_id: int,
        job_type: str,
    ) -> Optional[Dict[str, Any]]:
        """Return latest valid DSM context payload from a job type for the target session."""
        target_mapset = f"session_{session_id}"
        try:
            jobs = (
                self.db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == job_type)
                .order_by(JobModel.id.desc())
                .all()
            )

            for job in jobs:
                params = job.parameters or {}
                if params.get("mapset") != target_mapset:
                    continue

                loc = params.get("location")
                dsm_raster = params.get("dsm_raster")
                dsm_type = params.get("dsm_type", "unknown")
                if not loc or not dsm_raster:
                    continue

                return {
                    "job_id": int(job.id),
                    "location": str(loc),
                    "mapset": target_mapset,
                    "dsm_raster": str(dsm_raster),
                    "dsm_type": str(dsm_type),
                }
        except Exception as ex:
            logger.error("Failed to resolve latest job row: %s", ex)
            raise DSMSmoothSlopeAspectRepositoryError(str(ex)) from ex

        return None
