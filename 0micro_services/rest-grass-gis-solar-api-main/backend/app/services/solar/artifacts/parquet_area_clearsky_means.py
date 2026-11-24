from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional, Set, Tuple

import pandas as pd
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.parquet_area_clearsky_means import (
    AreaClearskyMeansParquetRepository,
)
from backend.app.services.solar.artifacts.parquet_area_clearsky_means_artifacts import (
    AreaClearskyMeansArtifacts,
)
from backend.app.services.solar.artifacts.parquet_area_clearsky_means_support import (
    AreaClearskyMeansAggregator,
    AreaClearskyMeansParquetResolver,
)

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()


class AreaClearskyMeansParquetService:
    # Timestamp partitions aggregated in memory before one staging write (876 per run).
    _STAGE_PARTITIONS_PER_WRITE = 146

    def __init__(
        self,
        *,
        db: Session,
        repository: Optional[AreaClearskyMeansParquetRepository] = None,
        resolver: Optional[AreaClearskyMeansParquetResolver] = None,
        aggregator: Optional[AreaClearskyMeansAggregator] = None,
        artifacts: Optional[AreaClearskyMeansArtifacts] = None,
    ) -> None:
        self.db = db
        self.repository = repository or AreaClearskyMeansParquetRepository(db)
        self.resolver = resolver or AreaClearskyMeansParquetResolver(repository=self.repository)
        self.aggregator = aggregator or AreaClearskyMeansAggregator()
        self.artifacts = artifacts or AreaClearskyMeansArtifacts()

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Dict[str, Any]:
        points_df, areas_gdf, ts_ctx = self._resolve_inputs(user_id=user_id, session_id=session_id)
        location = ts_ctx["location"]
        mapset = ts_ctx["mapset"]
        timeseries_dataset_path = ts_ctx["dataset_path"]

        cached_area_ctx = _VALKEY_CACHE.get_area_clearsky_means_context_for_session(user_id=user_id, session_id=session_id)
        self._log_cached_context_if_present(
            cached_area_ctx=cached_area_ctx,
            location=location,
            mapset=mapset,
        )

        out_dir, _base_dir = self._prepare_output_dirs(location=location, mapset=mapset)

        mapping_df, mapping_cache_path, mapping_cache_signature = self._prepare_mapping(
            points_df=points_df,
            areas_gdf=areas_gdf,
            cached_area_ctx=cached_area_ctx,
            out_dir=out_dir,
            location=location,
            mapset=mapset,
        )

        partitions_count, rows_written_total, touched_area_ids = self._aggregate_and_stage(
            timeseries_dataset_path=timeseries_dataset_path,
            mapping_df=mapping_df,
            out_dir=out_dir,
            location=location,
            mapset=mapset,
        )

        finalized_areas = self.artifacts.finalize_area_clearsky_means_part_files(
            out_root_dir=out_dir,
            location=location,
            mapset=mapset,
            touched_area_ids=touched_area_ids,
        )

        job_parameters = self._build_job_parameters(
            location=location,
            mapset=mapset,
            timeseries_dataset_path=timeseries_dataset_path,
            out_dir=out_dir,
            partitions_count=partitions_count,
            rows_written_total=rows_written_total,
            finalized_areas=finalized_areas,
        )
        job = self.repository.insert_job(
            user_id=user_id,
            job_type="area_clearsky_means_parquet",
            status="finished",
            error_message=None,
            parameters=job_parameters,
        )

        self._set_output_context(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            out_dir=out_dir,
            partitions_count=partitions_count,
            rows_written_total=rows_written_total,
            finalized_areas=finalized_areas,
            mapping_cache_path=mapping_cache_path,
            mapping_cache_signature=mapping_cache_signature,
        )

        logger.info(
            "finished (job_id=%s partitions=%s rows_written_total=%s out_dir=%s)",
            int(job.id),
            partitions_count,
            rows_written_total,
            out_dir,
        )
        return self._build_response(
            location=location,
            mapset=mapset,
            session_id=session_id,
            out_dir=out_dir,
            partitions_count=partitions_count,
            finalized_areas=finalized_areas,
            job=job,
        )

    def _resolve_inputs(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[pd.DataFrame, Any, Dict[str, Any]]:
        points_df = self.resolver.resolve_points_static(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
        )
        areas_gdf = self.resolver.resolve_suitable_areas_with_geometry(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
        )
        ts_ctx = self.resolver.resolve_points_clearsky_timeseries_dataset(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
        )
        return points_df, areas_gdf, ts_ctx

    @staticmethod
    def _log_cached_context_if_present(
        *,
        cached_area_ctx: Optional[Dict[str, Any]],
        location: str,
        mapset: str,
    ) -> None:
        if isinstance(cached_area_ctx, dict):
            location_c = (cached_area_ctx.get("location") or "").strip()
            mapset_c = (cached_area_ctx.get("mapset") or "").strip()
            out_dir_c = (cached_area_ctx.get("out_dir") or "").strip()
            if location_c == location and mapset_c == mapset and out_dir_c:
                logger.info(
                    "area_clearsky_means Valkey context found (location=%s mapset=%s out_dir=%s)",
                    location_c,
                    mapset_c,
                    out_dir_c,
                )

    def _prepare_output_dirs(self, *, location: str, mapset: str) -> Tuple[str, str]:
        out_dir = os.path.join(settings.FILE_STORAGE_ROOT, "area_clearsky_means")
        os.makedirs(out_dir, exist_ok=True)
        base_dir = self.artifacts.area_means_base_dir(
            out_root_dir=out_dir,
            location=location,
            mapset=mapset,
        )
        os.makedirs(base_dir, exist_ok=True)
        removed = self.artifacts.clear_previous_area_results(base_dir=base_dir)
        if removed:
            logger.info("removed %s area folders of a previous run (base_dir=%s)", removed, base_dir)
        return out_dir, base_dir

    def _prepare_mapping(
        self,
        *,
        points_df: pd.DataFrame,
        areas_gdf: Any,
        cached_area_ctx: Optional[Dict[str, Any]],
        out_dir: str,
        location: str,
        mapset: str,
    ) -> Tuple[pd.DataFrame, str, str]:
        points_src = str(points_df.attrs.get("source_path") or "")
        areas_src = str(areas_gdf.attrs.get("source_path") or "")
        mapping_cache_signature = self.artifacts.build_mapping_cache_signature(
            points_path=points_src,
            areas_path=areas_src,
        )
        mapping_cache_path = self.artifacts.mapping_cache_default_path(
            out_root_dir=out_dir,
            location=location,
            mapset=mapset,
        )

        mapping_df = self.artifacts.load_point_to_area_mapping_from_cache(
            cached_area_ctx=cached_area_ctx,
            default_cache_path=mapping_cache_path,
            expected_signature=mapping_cache_signature,
        )
        if mapping_df is None:
            mapping_df = self.aggregator.build_point_to_area_mapping(
                points_df=points_df,
                areas_gdf=areas_gdf,
            )
            if mapping_cache_signature:
                self.artifacts.persist_point_to_area_mapping_cache(
                    mapping_df=mapping_df,
                    cache_path=mapping_cache_path,
                )
                logger.info(
                    "persisted point_to_area mapping cache (rows=%s path=%s)",
                    len(mapping_df),
                    mapping_cache_path,
                )

        logger.info(
            "point_to_area mapping ready (rows=%s unique_areas=%s)",
            len(mapping_df),
            int(mapping_df["suitable_area_id"].nunique()) if not mapping_df.empty else 0,
        )
        return mapping_df, mapping_cache_path, mapping_cache_signature

    def _aggregate_and_stage(
        self,
        *,
        timeseries_dataset_path: str,
        mapping_df: pd.DataFrame,
        out_dir: str,
        location: str,
        mapset: str,
    ) -> Tuple[int, int, Set[int]]:
        partitions_count = 0
        rows_written_total = 0
        touched_area_ids: Set[int] = set()
        # Stage several timestamp partitions per write: one shard per area per write,
        # not per timestamp (876 timestamps x thousands of areas = millions of tiny
        # files). finalize_area_clearsky_means_part_files sorts by timestamp, so the
        # final files do not depend on this batching.
        pending: list[pd.DataFrame] = []
        stage_batches = 0

        def _flush() -> None:
            nonlocal stage_batches
            if not pending:
                return
            stage_batches += 1
            touched = self.artifacts.write_area_clearsky_means_stage_by_area(
                out_root_dir=out_dir,
                location=location,
                mapset=mapset,
                aggregated_df=pd.concat(pending, ignore_index=True),
                batch_id=stage_batches,
            )
            touched_area_ids.update(touched)
            pending.clear()

        for ts_value, ts_df in self.aggregator.iter_points_clearsky_timeseries_partitions(
            dataset_path=timeseries_dataset_path
        ):
            partitions_count += 1

            agg_df = self.aggregator.aggregate_area_means_for_timestamp_partition(
                timeseries_df=ts_df,
                mapping_df=mapping_df,
            )

            if agg_df.empty:
                logger.warning(
                    "timestamp partition produced empty aggregation (timestamp_clear=%s)",
                    ts_value,
                )
                continue

            rows_written_total += len(agg_df)
            pending.append(agg_df)
            if len(pending) >= self._STAGE_PARTITIONS_PER_WRITE:
                _flush()

            if partitions_count % 50 == 0:
                logger.info(
                    "progress (partitions=%s rows_written_total=%s)",
                    partitions_count,
                    rows_written_total,
                )

        _flush()
        return partitions_count, rows_written_total, touched_area_ids

    @staticmethod
    def _build_job_parameters(
        *,
        location: str,
        mapset: str,
        timeseries_dataset_path: str,
        out_dir: str,
        partitions_count: int,
        rows_written_total: int,
        finalized_areas: int,
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "source_points_static": "points_static.parquet",
            "source_timeseries_dataset_path": timeseries_dataset_path,
            "out_dir": out_dir,
            "partitioning": "suitable_area_id",
            "partitions_processed": partitions_count,
            "rows_written_total": rows_written_total,
            "finalized_areas": finalized_areas,
            "result_manifest": [
                _RESULT_MANIFEST.result_entry(
                    result_type="tabular",
                    result_format="parquet",
                    path=os.path.join(out_dir, location, mapset),
                    metadata={"partitioning": "suitable_area_id", "finalized_areas": finalized_areas},
                )
            ],
        }

    @staticmethod
    def _set_output_context(
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        out_dir: str,
        partitions_count: int,
        rows_written_total: int,
        finalized_areas: int,
        mapping_cache_path: str,
        mapping_cache_signature: str,
    ) -> None:
        _VALKEY_CACHE.set_area_clearsky_means_context_for_session(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            out_dir=out_dir,
            partitions_processed=partitions_count,
            rows_written_total=rows_written_total,
            finalized_areas=finalized_areas,
            mapping_cache_path=mapping_cache_path if mapping_cache_signature else "",
            mapping_cache_signature=mapping_cache_signature,
        )

    @staticmethod
    def _build_response(
        *,
        location: str,
        mapset: str,
        session_id: int,
        out_dir: str,
        partitions_count: int,
        finalized_areas: int,
        job: Any,
    ) -> Dict[str, Any]:
        parquet_path = os.path.join(out_dir, location, mapset)
        return {
            "status": "finished",
            "message": "Area clear-sky means parquet created successfully.",
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "parquet_path": parquet_path,
            "partitions_processed": partitions_count,
            "finalized_areas": finalized_areas,
            "result_manifest": (job.parameters or {}).get("result_manifest", []),
        }
