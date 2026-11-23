from __future__ import annotations

from typing import Any, Dict, Optional

import logging

from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import File as FileModel
from backend.app.models.models import Job as JobModel

logger = logging.getLogger(__name__)


class SyntheticDSMRepositoryError(RuntimeError):
    """Raised when a synthetic DSM repository operation fails."""


class SyntheticDSMRepository:
    """Database access for synthetic DSM workflows."""

    def __init__(self, db: Optional[Session] = None) -> None:
        self.db = db
        self.result_store = ResultStore()

    def bind(self, db: Session) -> "SyntheticDSMRepository":
        """Bind a SQLAlchemy session for subsequent repository calls."""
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
        """Insert and flush a `FileModel` row (without committing) and return it."""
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
            self._raise_db_error(operation="insert_file_row", error=ex, db=active_db)

    def insert_job_row(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        error_message: Optional[str] = None,
        parameters: Dict[str, Any],
        db: Optional[Session] = None,
    ) -> JobModel:
        """
        Insert a `JobModel` row and persist its result manifest.

        This method intentionally commits to preserve current behavior.
        """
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
            self._raise_db_error(operation="insert_job_row", error=ex, db=active_db)

    def _resolve_db(self, db: Optional[Session]) -> Session:
        if db is not None:
            self.db = db
        if self.db is None:
            raise SyntheticDSMRepositoryError(
                "SyntheticDSMRepository requires a SQLAlchemy Session. "
                "Pass db=... or construct with SyntheticDSMRepository(db)."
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
        logger.exception("SyntheticDSMRepository %s failed: %s", operation, error)
        raise SyntheticDSMRepositoryError(f"SyntheticDSMRepository {operation} failed: {error}") from error
