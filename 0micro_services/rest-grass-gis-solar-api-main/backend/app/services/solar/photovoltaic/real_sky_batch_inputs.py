import os
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.models.models import File as FileModel
from backend.app.models.models import Job as JobModel
from backend.app.utils.geodata import cleanup_empty_dir

import logging

logger = logging.getLogger(__name__)


class RealSkyBatchInputService:
    def __init__(self, *, db: Session) -> None:
        self.db = db

    @staticmethod
    def is_successful_job_status(status: Any) -> bool:
        s = str(status or "").strip().lower()
        return s in {"success", "finished"}

    def normalize_suitable_areas_parquet_path(
        self,
        *,
        parquet_path: str,
        location: str,
        mapset: str,
    ) -> str:
        raw = str(parquet_path or "").strip()
        if not raw:
            return raw

        p = Path(raw)
        parts = list(p.parts)
        has_legacy_tokens = any(seg.startswith("location=") or seg.startswith("mapset=") for seg in parts)
        if not has_legacy_tokens:
            return raw

        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            return raw

        canonical = Path(storage_root) / "suitable_areas" / str(location) / str(mapset) / "suitable_areas.parquet"
        canonical_str = str(canonical)
        if os.path.isfile(canonical_str):
            return canonical_str
        if not os.path.isfile(raw):
            return raw

        try:
            canonical.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(raw, canonical_str)
            logger.info(
                "Normalized legacy suitable_areas parquet path by copying to canonical path: legacy=%s canonical=%s",
                raw,
                canonical_str,
            )
            return canonical_str
        except Exception as exc:
            logger.warning(
                "Failed to normalize legacy suitable_areas parquet path (using legacy): legacy=%s canonical=%s error=%s",
                raw,
                canonical_str,
                exc,
            )
            return raw

    @staticmethod
    def safe_fs_owner(owner: str) -> str:
        s = (owner or "").strip().lower().replace("-", "_")
        s = re.sub(r"[^a-z0-9_]+", "_", s)
        s = re.sub(r"_+", "_", s).strip("_")
        return s or "user"

    @staticmethod
    def unique_dest_path(path: Path) -> Path:
        if not path.exists():
            return path
        stem = path.stem
        suffix = path.suffix
        parent = path.parent
        i = 1
        while True:
            cand = parent / f"{stem}_{i}{suffix}"
            if not cand.exists():
                return cand
            i += 1

    def insert_file_row(
        self,
        *,
        user_id: int,
        stored_filename: str,
        rel_path: str,
        file_type: str,
        validation_status: str,
        projection_epsg: Optional[int] = None,
        validation_error: Optional[str] = None,
    ) -> FileModel:
        file_row = FileModel(
            user_id=user_id,
            filename=stored_filename,
            file_path=rel_path,
            file_type=file_type,
            validation_status=validation_status,
            projection_epsg=projection_epsg,
            validation_error=validation_error,
        )
        self.db.add(file_row)
        self.db.flush()
        return file_row

    def resolve_suitable_areas(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str]:
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_suitable_areas_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            parquet_path_c = (cached.get("parquet_path") or "").strip()
            if location_c and mapset_c == target_mapset and parquet_path_c and os.path.exists(parquet_path_c):
                parquet_path_c = self.normalize_suitable_areas_parquet_path(
                    parquet_path=parquet_path_c,
                    location=location_c,
                    mapset=target_mapset,
                )
                logger.info(
                    "resolved System2.2 suitable areas from Valkey (location=%s mapset=%s parquet=%s)",
                    location_c,
                    mapset_c,
                    parquet_path_c,
                )
                return location_c, target_mapset, parquet_path_c

        q = (
            self.db.query(JobModel)
            .filter(JobModel.user_id == user_id)
            .filter(JobModel.job_type == "suitable_areas_parquet")
            .order_by(JobModel.id.desc())
        )

        for job in q.yield_per(50):
            if not self.is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}

            if params.get("mapset") != target_mapset:
                continue

            location = params.get("location")
            parquet_path = params.get("parquet_path")

            if not location or not parquet_path:
                logger.warning(
                    "System2.2 job matched mapset but missing fields: job_id=%s user_id=%s session_id=%s",
                    job.id, user_id, session_id
                )
                continue

            if not os.path.exists(parquet_path):
                logger.warning(
                    "System2.2 parquet path not found on disk: job_id=%s parquet=%s",
                    job.id, parquet_path
                )
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "suitable_areas_parquet_missing_on_disk",
                        "message": "Suitable areas parquet file not found on disk.",
                        "parquet_path": parquet_path,
                    },
                )

            parquet_path = self.normalize_suitable_areas_parquet_path(
                parquet_path=parquet_path,
                location=str(location),
                mapset=target_mapset,
            )
            logger.info(
                "resolved System2.2 suitable areas from job_id=%s (location=%s mapset=%s parquet=%s)",
                job.id, location, target_mapset, parquet_path
            )
            _VALKEY_CACHE.set_suitable_areas_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(location),
                mapset=str(target_mapset),
                parquet_path=str(parquet_path),
                include_geometry=params.get("include_geometry") if isinstance(params.get("include_geometry"), bool) else None,
                effective_area_column=str(params.get("effective_area_column") or ""),
            )
            return location, target_mapset, parquet_path

        raise HTTPException(
            status_code=400,
            detail={
                "error": "suitable_areas_not_found",
                "message": "No suitable areas parquet found. Run  suitable areas first.",
            },
        )

    def resolve_area_clearsky_means_root(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str]:
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_area_clearsky_means_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            out_dir_c = (cached.get("out_dir") or "").strip()
            if location_c and mapset_c == target_mapset and out_dir_c and os.path.exists(out_dir_c):
                logger.info(
                    "resolved System2.3 hot dataset from Valkey (location=%s mapset=%s root=%s)",
                    location_c,
                    mapset_c,
                    out_dir_c,
                )
                return location_c, target_mapset, out_dir_c

        q = (
            self.db.query(JobModel)
            .filter(JobModel.user_id == user_id)
            .filter(JobModel.job_type == "area_clearsky_means_parquet")
            .order_by(JobModel.id.desc())
        )

        for job in q.yield_per(50):
            if not self.is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}

            job_mapset = params.get("mapset")
            if job_mapset != target_mapset:
                continue

            location = params.get("location")
            hot_root = params.get("out_dir") or params.get("hot_root")

            if not location or not hot_root:
                logger.warning(
                    "System2.3 job matched mapset but missing fields: job_id=%s user_id=%s session_id=%s",
                    job.id, user_id, session_id
                )
                continue

            logger.info(
                "resolved System2.3 hot dataset from job_id=%s (location=%s mapset=%s root=%s)",
                job.id, location, target_mapset, hot_root
            )
            _VALKEY_CACHE.set_area_clearsky_means_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(location),
                mapset=str(target_mapset),
                out_dir=str(hot_root),
                partitions_processed=params.get("partitions_processed"),
                rows_written_total=params.get("rows_written_total"),
                finalized_areas=params.get("finalized_areas"),
            )
            return location, target_mapset, hot_root

        logger.warning(
            "System2.3 hot dataset not found (user_id=%s session_id=%s target_mapset=%s)",
            user_id, session_id, target_mapset
        )
        raise HTTPException(
            status_code=400,
            detail={
                "error": "area_clearsky_means_not_found",
                "message": "No area clear-sky means dataset found. Run area clearsky means first.",
            },
        )

    def register_weather_upload(
        self,
        *,
        user_id: int,
        actinia_owner: str,
        location: str,
        mapset: str,
        weather_file: UploadFile,
        weather_columns: Dict[str, str],
        timestamp_format: Optional[str],
        timezone_norm: str,
        weather_loader: Callable[..., Any],
        weather_allowed_exts: set[str],
        weather_allowed_formats_message: str,
    ) -> Tuple[str, str, str]:
        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})
        tmp_root = str(settings.WORKSPACE_TMP_HOST_ROOT or "").strip()
        if not tmp_root:
            raise HTTPException(
                status_code=500,
                detail={"error": "missing_workspace_tmp", "message": "WORKSPACE_TMP_HOST_ROOT is required."},
            )

        fs_owner = self.safe_fs_owner(actinia_owner)
        tmp_target_dir = Path(tmp_root) / fs_owner / mapset
        tmp_target_dir.mkdir(parents=True, exist_ok=True)

        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", weather_file.filename or "weather.csv")
        tmp_weather_host_path = self.unique_dest_path(tmp_target_dir / safe_name)
        stored_filename = os.path.basename(weather_file.filename or safe_name)
        uploads_root = Path(storage_root) / "uploads" / location / mapset
        uploads_root.mkdir(parents=True, exist_ok=True)

        final_weather_host_path = self.unique_dest_path(uploads_root / tmp_weather_host_path.name)
        weather_host_path_str = str(final_weather_host_path)
        weather_rel_path = os.path.relpath(weather_host_path_str, storage_root).replace("\\", "/")
        weather_file_ext = os.path.splitext(stored_filename)[1].lower().lstrip(".") or "unknown"

        try:
            with open(tmp_weather_host_path, "wb") as f:
                while True:
                    chunk = weather_file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
            if str(final_weather_host_path) != str(tmp_weather_host_path):
                shutil.move(str(tmp_weather_host_path), str(final_weather_host_path))
            cleanup_empty_dir(str(tmp_target_dir), stop_at=tmp_root)
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail={"error": "weather_file_save_failed", "path": str(tmp_weather_host_path), "details": str(e)},
            )

        if f".{weather_file_ext}" not in weather_allowed_exts:
            self.insert_file_row(
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=weather_rel_path,
                file_type=weather_file_ext,
                validation_status="invalid_format",
                projection_epsg=None,
                validation_error=f"Unsupported weather format: .{weather_file_ext}. Allowed: {weather_allowed_formats_message}",
            )
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_weather_format",
                    "path": weather_host_path_str,
                    "message": f"Weather file must be {weather_allowed_formats_message}.",
                },
            )

        try:
            weather_loader(
                weather_host_path=weather_host_path_str,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
                timezone=timezone_norm,
            )
        except HTTPException as ex:
            self.insert_file_row(
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=weather_rel_path,
                file_type=weather_file_ext,
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error=str(ex.detail),
            )
            raise

        self.insert_file_row(
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=weather_rel_path,
            file_type=weather_file_ext,
            validation_status="validated",
            projection_epsg=None,
        )

        return weather_host_path_str, stored_filename, weather_file_ext
