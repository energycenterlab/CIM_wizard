from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Sequence

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import File as FileModel
from backend.app.models.models import Job as JobModel


class SuitableAreasParquetRepositoryError(RuntimeError):
    """Raised when a suitable-areas parquet repository operation fails."""


class SuitableAreasParquetRepository:
    """Database access for suitable-areas parquet workflow operations."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "SuitableAreasParquetRepository":
        self.db = db
        return self

    def insert_file_row(
        self,
        *,
        user_id: int,
        stored_filename: str,
        rel_path: str,
        file_type: str,
        validation_status: str,
        projection_epsg: Optional[int],
        validation_error: Optional[str] = None,
        db: Optional[Session] = None,
    ) -> FileModel:
        active_db = self._resolve_db(db)
        try:
            file_row = FileModel(
                user_id=user_id,
                filename=stored_filename,
                file_path=rel_path,
                file_type=file_type,
                validation_status=validation_status,
                projection_epsg=projection_epsg,
                validation_error=validation_error,
            )
            active_db.add(file_row)
            active_db.flush()
            return file_row
        except Exception as ex:
            self._raise_db_error(operation="insert_file_row", error=ex)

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
            raise SuitableAreasParquetRepositoryError(
                "SuitableAreasParquetRepository requires a bound SQLAlchemy Session."
            )
        return self.db

    @staticmethod
    def _raise_db_error(*, operation: str, error: Exception) -> None:
        raise SuitableAreasParquetRepositoryError(
            f"Database operation failed: {operation}: {error}"
        ) from error
