from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Sequence

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel


class AreaClearskyMeansParquetRepositoryError(RuntimeError):
    """Raised when an area-clearsky-means parquet repository operation fails."""


class AreaClearskyMeansParquetRepository:
    """Database access for area-clearsky-means parquet workflow operations."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "AreaClearskyMeansParquetRepository":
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
        active_db = self._resolve_db(db)
        try:
            job_row = JobModel(
                user_id=user_id,
                job_type=job_type,
                status=status,
                error_message=error_message,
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
            self._raise_db_error(operation="insert_job", error=ex)

    def get_jobs_for_user_and_type(
        self,
        *,
        user_id: int,
        job_type: str,
        descending: bool = True,
        db: Optional[Session] = None,
    ) -> Iterable[JobModel]:
        active_db = self._resolve_db(db)
        try:
            query = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type == job_type)
            )
            query = query.order_by(JobModel.id.desc() if descending else JobModel.id.asc())
            return query.yield_per(50)
        except Exception as ex:
            self._raise_db_error(operation="get_jobs_for_user_and_type", error=ex)

    def get_jobs_for_user_and_types(
        self,
        *,
        user_id: int,
        job_types: Sequence[str],
        descending: bool = True,
        db: Optional[Session] = None,
    ) -> Iterable[JobModel]:
        active_db = self._resolve_db(db)
        try:
            query = (
                active_db.query(JobModel)
                .filter(JobModel.user_id == user_id)
                .filter(JobModel.job_type.in_(list(job_types)))
            )
            query = query.order_by(JobModel.id.desc() if descending else JobModel.id.asc())
            return query.yield_per(50)
        except Exception as ex:
            self._raise_db_error(operation="get_jobs_for_user_and_types", error=ex)

    def _resolve_db(self, db: Optional[Session]) -> Session:
        if db is not None:
            self.db = db
        if self.db is None:
            raise AreaClearskyMeansParquetRepositoryError(
                "AreaClearskyMeansParquetRepository requires a bound SQLAlchemy Session."
            )
        return self.db

    @staticmethod
    def _raise_db_error(*, operation: str, error: Exception) -> None:
        raise AreaClearskyMeansParquetRepositoryError(
            f"Database operation failed: {operation}: {error}"
        ) from error
