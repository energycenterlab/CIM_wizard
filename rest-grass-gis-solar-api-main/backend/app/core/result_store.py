from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from backend.app.core.result_manifest import RESULT_FORMATS, RESULT_TYPES
from backend.app.models.models import Result as ResultModel


class ResultStore:
    def infer_result_name(self, entry: Dict[str, Any], file_path: str) -> str:
        explicit_name = str(entry.get("result_name") or "").strip()
        if explicit_name:
            return explicit_name

        metadata = entry.get("metadata")
        if isinstance(metadata, dict):
            metadata_name = str(metadata.get("name") or "").strip()
            if metadata_name:
                return metadata_name

        normalized = str(file_path or "").strip().rstrip("/").rstrip("\\")
        normalized = normalized.replace("\\", "/")
        guessed = os.path.basename(normalized)
        return guessed or "result"

    def iter_manifest_entries(self, entries: Optional[Iterable[Dict[str, Any]]]) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        if entries is None:
            return out

        seen: Set[Tuple[str, str, str]] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue

            result_type = str(entry.get("result_type") or "").strip().lower()
            result_format = str(entry.get("result_format") or "").strip().lower()
            file_path = str(entry.get("path") or "").strip()
            if not result_type or not result_format or not file_path:
                continue
            if result_type not in RESULT_TYPES:
                continue
            if result_format not in RESULT_FORMATS:
                continue

            key = (result_type, result_format, file_path)
            if key in seen:
                continue
            seen.add(key)
            result_name = self.infer_result_name(entry, file_path)
            out.append(
                {
                    "result_name": result_name,
                    "result_type": result_type,
                    "result_format": result_format,
                    "file_path": file_path,
                }
            )
        return out

    def persist_result_manifest(
        self,
        *,
        db: Session,
        job_id: int,
        user_id: int,
        manifest: Optional[Iterable[Dict[str, Any]]] = None,
    ) -> int:
        """
        Persist result_manifest entries into models.results for one job.
        Existing rows for the same job/file_path are preserved and not duplicated.
        """
        normalized = self.iter_manifest_entries(manifest)
        if not normalized:
            return 0

        existing_file_paths = {
            row[0]
            for row in db.query(ResultModel.file_path)
            .filter(ResultModel.job_id == int(job_id))
            .all()
        }

        created = 0
        for item in normalized:
            if item["file_path"] in existing_file_paths:
                continue
            db.add(
                ResultModel(
                    job_id=int(job_id),
                    user_id=int(user_id),
                    result_name=item["result_name"],
                    result_type=item["result_type"],
                    result_format=item["result_format"],
                    file_path=item["file_path"],
                )
            )
            existing_file_paths.add(item["file_path"])
            created += 1
        return created
