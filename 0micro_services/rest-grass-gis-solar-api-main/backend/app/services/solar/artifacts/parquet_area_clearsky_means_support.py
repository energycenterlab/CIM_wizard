from __future__ import annotations

import logging
import os
from typing import Any, Dict, Iterator, Optional

import pandas as pd
from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.parquet_area_clearsky_means import (
    AreaClearskyMeansParquetRepository,
)

logger = logging.getLogger(__name__)


class AreaClearskyMeansParquetResolver:
    """Resolver for upstream/session inputs used by area-clearsky-means parquet workflow."""

    def __init__(
        self,
        *,
        repository: Optional[AreaClearskyMeansParquetRepository] = None,
    ) -> None:
        self.repository = repository

    def resolve_points_static(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
    ) -> pd.DataFrame:
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_points_static_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            parquet_path_c = (cached.get("parquet_path") or "").strip()
            if location_c and mapset_c == target_mapset and parquet_path_c and os.path.exists(parquet_path_c):
                df_c = pd.read_parquet(parquet_path_c)
                required = ["point_id", "x", "y", "slope", "aspect", "horizon_angles"]
                missing = [c for c in required if c not in df_c.columns]
                if not missing:
                    df_c.attrs["source_path"] = parquet_path_c
                    logger.info(
                        "resolved points_static.parquet from Valkey (rows=%s location=%s mapset=%s path=%s)",
                        len(df_c),
                        location_c,
                        mapset_c,
                        parquet_path_c,
                    )
                    return df_c

        repository = self._repository_for_db(db)
        q = repository.get_jobs_for_user_and_type(
            user_id=user_id,
            job_type="points_static_parquet",
            descending=True,
        )

        location = None
        mapset = None
        parquet_path = None

        for job in q:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            location = params.get("location")
            mapset = params.get("mapset")
            parquet_path = params.get("parquet_path")

            if not parquet_path and location and mapset:
                parquet_path = os.path.join(
                    settings.FILE_STORAGE_ROOT,
                    "points_clearsky",
                    f"{location}",
                    f"{mapset}",
                    "points_static.parquet",
                )

            if location and mapset and parquet_path:
                _VALKEY_CACHE.set_points_static_context_for_session(
                    user_id=user_id,
                    session_id=session_id,
                    location=str(location),
                    mapset=str(mapset),
                    parquet_path=str(parquet_path),
                    timeseries_root=params.get("timeseries_root"),
                )
                break

        if not location or not mapset or not parquet_path:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "points_static_not_found",
                    "message": (
                        "No points_static.parquet found for this session. "
                        "Run System 2.1 (points_static_parquet) first."
                    ),
                    "user_id": user_id,
                    "session_id": session_id,
                    "target_mapset": target_mapset,
                },
            )

        if not os.path.exists(parquet_path):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "points_static_parquet_missing_on_disk",
                    "message": "points_static.parquet path recorded in DB but file does not exist on disk.",
                    "parquet_path": parquet_path,
                    "location": location,
                    "mapset": mapset,
                },
            )

        df = pd.read_parquet(parquet_path)

        required = ["point_id", "x", "y", "slope", "aspect", "horizon_angles"]
        missing = [c for c in required if c not in df.columns]
        if missing:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "points_static_schema_invalid",
                    "message": "points_static.parquet is missing required columns.",
                    "missing_columns": missing,
                    "parquet_path": parquet_path,
                },
            )

        logger.info(
            "resolved points_static.parquet (rows=%s location=%s mapset=%s path=%s)",
            len(df),
            location,
            mapset,
            parquet_path,
        )
        df.attrs["source_path"] = str(parquet_path)
        return df

    def resolve_suitable_areas_with_geometry(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
    ):
        try:
            import geopandas as gpd
        except Exception as ex:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "geopandas_missing",
                    "message": "geopandas is required to read GeoParquet with geometry.",
                    "detail": str(ex),
                },
            )

        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_suitable_areas_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            parquet_path_c = (cached.get("parquet_path") or "").strip()
            include_geometry = cached.get("include_geometry")
            effective_area_column = cached.get("effective_area_column")
            if location_c and mapset_c == target_mapset and parquet_path_c and os.path.exists(parquet_path_c):
                gdf = gpd.read_parquet(parquet_path_c)

                area_col = (
                    str(effective_area_column).strip()
                    if isinstance(effective_area_column, str) and str(effective_area_column).strip()
                    else None
                )
                if "effective_area_m2" not in gdf.columns and area_col and area_col in gdf.columns:
                    gdf["effective_area_m2"] = gdf[area_col]

                required = [
                    "suitable_area_id",
                    "building_id",
                    "effective_area_m2",
                    "slope_mean",
                    "aspect_mean",
                    "latitude",
                    "longitude",
                    "geometry",
                ]
                missing = [c for c in required if c not in gdf.columns]
                if not missing and hasattr(gdf, "geometry") and gdf.geometry is not None:
                    gdf.attrs["source_path"] = parquet_path_c
                    logger.info(
                        "resolved suitable_areas.parquet from Valkey (rows=%s location=%s mapset=%s path=%s)",
                        len(gdf),
                        location_c,
                        mapset_c,
                        parquet_path_c,
                    )
                    return gdf

        repository = self._repository_for_db(db)
        q = repository.get_jobs_for_user_and_type(
            user_id=user_id,
            job_type="suitable_areas_parquet",
            descending=True,
        )

        location = None
        mapset = None
        parquet_path = None
        include_geometry = None
        effective_area_column = None

        for job in q:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            location = params.get("location")
            mapset = params.get("mapset")
            parquet_path = params.get("parquet_path")
            include_geometry = params.get("include_geometry")
            effective_area_column = params.get("effective_area_column")

            if location and mapset and parquet_path:
                _VALKEY_CACHE.set_suitable_areas_context_for_session(
                    user_id=user_id,
                    session_id=session_id,
                    location=str(location),
                    mapset=str(mapset),
                    parquet_path=str(parquet_path),
                    include_geometry=include_geometry if isinstance(include_geometry, bool) else None,
                    effective_area_column=str(effective_area_column or ""),
                )
                break

        if not location or not mapset or not parquet_path:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_not_found",
                    "message": (
                        "No suitable_areas.parquet found for this session. "
                        "Run System 2.2 (suitable_areas_parquet) first."
                    ),
                    "user_id": user_id,
                    "session_id": session_id,
                    "target_mapset": target_mapset,
                },
            )

        if not os.path.exists(parquet_path):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "suitable_areas_parquet_missing_on_disk",
                    "message": "suitable_areas.parquet path recorded in DB but file does not exist on disk.",
                    "parquet_path": parquet_path,
                    "location": location,
                    "mapset": mapset,
                },
            )

        gdf = gpd.read_parquet(parquet_path)

        area_col = (
            str(effective_area_column).strip()
            if isinstance(effective_area_column, str) and str(effective_area_column).strip()
            else None
        )
        if "effective_area_m2" not in gdf.columns and area_col and area_col in gdf.columns:
            gdf["effective_area_m2"] = gdf[area_col]
            logger.info(
                "using effective area alias column from System2.2 metadata (alias=%s -> effective_area_m2)",
                area_col,
            )

        required = [
            "suitable_area_id",
            "building_id",
            "effective_area_m2",
            "slope_mean",
            "aspect_mean",
            "latitude",
            "longitude",
            "geometry",
        ]
        missing = [c for c in required if c not in gdf.columns]
        if missing:
            msg = "suitable_areas.parquet is missing required columns."
            if "geometry" in missing:
                msg = (
                    "suitable_areas.parquet has no geometry column. "
                    "Re-run System 2.2 with include_geometry=True to enable no-GRASS Step 2.3."
                )

            raise HTTPException(
                status_code=500,
                detail={
                    "error": "suitable_areas_schema_invalid",
                    "message": msg,
                    "missing_columns": missing,
                    "parquet_path": parquet_path,
                    "include_geometry_recorded_in_job": include_geometry,
                },
            )

        if not hasattr(gdf, "geometry") or gdf.geometry is None:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "suitable_areas_geometry_invalid",
                    "message": "Loaded parquet but geometry is not active/valid in GeoDataFrame.",
                    "parquet_path": parquet_path,
                },
            )

        logger.info(
            "resolved suitable_areas.parquet (rows=%s location=%s mapset=%s path=%s)",
            len(gdf),
            location,
            mapset,
            parquet_path,
        )
        gdf.attrs["source_path"] = str(parquet_path)
        return gdf

    def resolve_points_clearsky_timeseries_dataset(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
    ) -> Dict[str, Any]:
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_points_static_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            dataset_path_c = (cached.get("timeseries_root") or "").strip()
            if location_c and mapset_c == target_mapset and dataset_path_c and os.path.exists(dataset_path_c):
                is_partitioned_c = os.path.isdir(dataset_path_c)
                logger.info(
                    "resolved points_clearsky_timeseries from Valkey (location=%s mapset=%s path=%s partitioned=%s)",
                    location_c,
                    mapset_c,
                    dataset_path_c,
                    is_partitioned_c,
                )
                return {
                    "location": location_c,
                    "mapset": mapset_c,
                    "dataset_path": dataset_path_c,
                    "is_partitioned": is_partitioned_c,
                }

        repository = self._repository_for_db(db)
        q = repository.get_jobs_for_user_and_types(
            user_id=user_id,
            job_types=["points_clearsky_timeseries_parquet", "points_static_parquet"],
            descending=True,
        )

        for job in q:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            location = params.get("location")
            mapset = params.get("mapset")
            dataset_path = params.get("timeseries_root")

            if not location or not mapset or not dataset_path:
                logger.warning(
                    "System2.1 job matched mapset but missing fields: job_id=%s location=%s mapset=%s timeseries_root=%s",
                    job.id,
                    location,
                    mapset,
                    dataset_path,
                )
                continue

            if not os.path.exists(dataset_path):
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error": "points_clearsky_timeseries_missing_on_disk",
                        "message": "timeseries_root recorded in DB but path does not exist on disk.",
                        "dataset_path": dataset_path,
                        "location": location,
                        "mapset": mapset,
                    },
                )

            is_partitioned = os.path.isdir(dataset_path)

            logger.info(
                "resolved points_clearsky_timeseries from job_id=%s (location=%s mapset=%s path=%s partitioned=%s)",
                job.id,
                location,
                mapset,
                dataset_path,
                is_partitioned,
            )
            _VALKEY_CACHE.set_points_static_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(location),
                mapset=str(mapset),
                parquet_path=str(params.get("parquet_path") or ""),
                timeseries_root=str(dataset_path),
            )

            return {
                "location": location,
                "mapset": mapset,
                "dataset_path": dataset_path,
                "is_partitioned": is_partitioned,
            }

        raise HTTPException(
            status_code=400,
            detail={
                "error": "points_clearsky_timeseries_not_found",
                "message": (
                    "No System 2.1 outputs found for this session. "
                    "Run System 2.1 (points_static_parquet) first."
                ),
                "user_id": user_id,
                "session_id": session_id,
                "target_mapset": target_mapset,
            },
        )

    def _repository_for_db(self, db: Session) -> AreaClearskyMeansParquetRepository:
        if self.repository is None:
            self.repository = AreaClearskyMeansParquetRepository(db)
        else:
            self.repository.bind(db)
        return self.repository

    @staticmethod
    def _is_successful_job_status(status: Any) -> bool:
        s = str(status or "").strip().lower()
        return s in {"success", "finished"}


class AreaClearskyMeansAggregator:
    """Aggregation/data-pipeline helpers for area-clearsky-means parquet workflow."""

    @staticmethod
    def _area_means_base_dir(*, out_root_dir: str, location: str, mapset: str) -> str:
        return os.path.join(out_root_dir, f"{location}", f"{mapset}")

    @staticmethod
    def _file_fingerprint(path: str) -> str:
        p = str(path or "").strip()
        if not p or not os.path.exists(p):
            return ""
        st = os.stat(p)
        return f"{os.path.abspath(p)}:{int(st.st_mtime_ns)}:{int(st.st_size)}"

    def build_mapping_cache_signature(self, *, points_path: str, areas_path: str) -> str:
        fp_points = self._file_fingerprint(points_path)
        fp_areas = self._file_fingerprint(areas_path)
        if not fp_points or not fp_areas:
            return ""
        return f"points={fp_points}|areas={fp_areas}"

    def mapping_cache_default_path(self, *, out_root_dir: str, location: str, mapset: str) -> str:
        base_dir = self._area_means_base_dir(out_root_dir=out_root_dir, location=location, mapset=mapset)
        return os.path.join(base_dir, "_cache", "point_to_area_mapping.parquet")

    def load_point_to_area_mapping_from_cache(
        self,
        *,
        cached_area_ctx: Optional[Dict[str, Any]],
        default_cache_path: str,
        expected_signature: str,
    ) -> Optional[pd.DataFrame]:
        if not expected_signature:
            return None
        if not isinstance(cached_area_ctx, dict):
            return None

        ctx_sig = (cached_area_ctx.get("mapping_cache_signature") or "").strip()
        if ctx_sig != expected_signature:
            return None

        ctx_path = (cached_area_ctx.get("mapping_cache_path") or "").strip()
        cache_path = ctx_path or default_cache_path
        if not cache_path or not os.path.exists(cache_path):
            return None

        try:
            df = pd.read_parquet(cache_path)
        except Exception:
            return None

        required = ["point_id", "suitable_area_id"]
        if any(c not in df.columns for c in required):
            return None

        out = df[required].drop_duplicates().reset_index(drop=True)
        if out.empty:
            return None

        logger.info("reused cached point_to_area mapping (rows=%s path=%s)", len(out), cache_path)
        return out

    def persist_point_to_area_mapping_cache(self, *, mapping_df: pd.DataFrame, cache_path: str) -> None:
        required = ["point_id", "suitable_area_id"]
        if any(c not in mapping_df.columns for c in required):
            return
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        mapping_df[required].drop_duplicates().reset_index(drop=True).to_parquet(cache_path, index=False)

    def build_point_to_area_mapping(
        self,
        *,
        points_df: pd.DataFrame,
        areas_gdf,
    ) -> pd.DataFrame:
        try:
            import geopandas as gpd
            from shapely.geometry import Point
        except Exception as ex:
            raise RuntimeError(
                "geopandas and shapely are required to build point-to-area mapping in step 2.3"
            ) from ex

        for col in ["point_id", "x", "y"]:
            if col not in points_df.columns:
                raise ValueError(f"points_df is missing required column: {col}")

        if areas_gdf is None or "suitable_area_id" not in areas_gdf.columns or "geometry" not in areas_gdf.columns:
            raise ValueError("areas_gdf must contain suitable_area_id and geometry columns")

        if getattr(areas_gdf, "crs", None) is None:
            raise ValueError("areas_gdf has no CRS; cannot perform spatial join")

        points_gdf = gpd.GeoDataFrame(
            points_df[["point_id"]].copy(),
            geometry=[Point(x, y) for x, y in zip(points_df["x"], points_df["y"])],
            crs=areas_gdf.crs,
        )

        joined = gpd.sjoin(
            points_gdf,
            areas_gdf[["suitable_area_id", "geometry"]],
            how="inner",
            predicate="within",
        )

        if joined.empty:
            raise ValueError(
                "Spatial join produced no matches (no points fell within any suitable area). "
                "Check CRS consistency and geometry validity."
            )

        mapping_df = (
            joined[["point_id", "suitable_area_id"]]
            .drop_duplicates()
            .reset_index(drop=True)
        )

        return mapping_df

    @staticmethod
    def aggregate_area_means_for_timestamp_partition(
        *,
        timeseries_df: pd.DataFrame,
        mapping_df: pd.DataFrame,
    ) -> pd.DataFrame:
        required_ts = ["point_id", "timestamp_clear", "beam_clear", "diff_clear"]
        missing_ts = [c for c in required_ts if c not in timeseries_df.columns]
        if missing_ts:
            raise ValueError(f"timeseries_df missing required columns: {missing_ts}")

        required_map = ["point_id", "suitable_area_id"]
        missing_map = [c for c in required_map if c not in mapping_df.columns]
        if missing_map:
            raise ValueError(f"mapping_df missing required columns: {missing_map}")

        merged = timeseries_df.merge(mapping_df, on="point_id", how="inner")

        if merged.empty:
            return pd.DataFrame(
                columns=["suitable_area_id", "timestamp_clear", "beam_clear_area_mean", "diff_clear_area_mean"]
            )

        out = (
            merged.groupby(["suitable_area_id", "timestamp_clear"], as_index=False)
            .agg(
                beam_clear_area_mean=("beam_clear", "mean"),
                diff_clear_area_mean=("diff_clear", "mean"),
            )
        )

        return out

    @staticmethod
    def iter_points_clearsky_timeseries_partitions(
        *,
        dataset_path: str,
    ) -> Iterator[tuple[str, pd.DataFrame]]:
        if not os.path.exists(dataset_path):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "points_clearsky_timeseries_missing_on_disk",
                    "message": "timeseries dataset_path does not exist on disk.",
                    "dataset_path": dataset_path,
                },
            )

        if os.path.isfile(dataset_path):
            df = pd.read_parquet(dataset_path)
            required = ["point_id", "timestamp_clear", "beam_clear", "diff_clear"]
            missing = [c for c in required if c not in df.columns]
            if missing:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "timeseries_schema_invalid",
                        "message": "Non-partitioned timeseries parquet is missing required columns.",
                        "missing_columns": missing,
                        "dataset_path": dataset_path,
                        "columns": list(df.columns),
                    },
                )

            for ts_value, chunk in df.groupby("timestamp_clear", sort=True):
                yield str(ts_value), chunk.reset_index(drop=True)
            return

        entries = sorted(os.listdir(dataset_path))
        part_dirs = [
            e for e in entries
            if e.startswith("timestamp_clear-") or e.startswith("timestamp_clear=")
        ]
        if not part_dirs:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "timeseries_partitions_not_found",
                    "message": "No timestamp_clear partitions found under dataset directory.",
                    "dataset_path": dataset_path,
                    "entries_sample": entries[:30],
                },
            )

        for part_dir in part_dirs:
            if part_dir.startswith("timestamp_clear-"):
                ts_value = part_dir.split("timestamp_clear-", 1)[1]
            else:
                ts_value = part_dir.split("timestamp_clear=", 1)[1]
            part_path = os.path.join(dataset_path, part_dir)

            df = pd.read_parquet(part_path)

            required = ["point_id", "timestamp_clear", "beam_clear", "diff_clear"]
            missing = [c for c in required if c not in df.columns]
            if missing:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "timeseries_schema_invalid",
                        "message": "Timeseries partition is missing required columns.",
                        "missing_columns": missing,
                        "partition_path": part_path,
                        "columns": list(df.columns),
                    },
                )

            yield ts_value, df
