from __future__ import annotations

import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from backend.app.services.solar.artifacts.parquet_points_static_artifacts import (
    PointsStaticParquetArtifacts,
)
from backend.app.services.solar.artifacts.parquet_points_static_support import (
    PointsStaticParquetRunner,
)

logger = logging.getLogger(__name__)


def _convert_one_day_csv_to_partitions_worker(
    day_csv_path: str,
    out_parquet_dir: str,
    chunksize: int,
    overwrite_partitions: bool,
) -> Tuple[str, int, int]:
    return PointsStaticParquetArtifacts.convert_one_day_csv_to_partitions(
        day_csv_path=day_csv_path,
        out_parquet_dir=out_parquet_dir,
        chunksize=chunksize,
        overwrite_partitions=overwrite_partitions,
    )


class PointsStaticParquetTimeseriesOrchestrator:
    """Timeseries post-run orchestration for points-static parquet workflow."""

    def __init__(
        self,
        *,
        runner: Optional[PointsStaticParquetRunner] = None,
        artifacts: Optional[PointsStaticParquetArtifacts] = None,
    ) -> None:
        self.runner = runner or PointsStaticParquetRunner()
        self.artifacts = artifacts or PointsStaticParquetArtifacts()

    def materialize_from_runner_output(
        self,
        *,
        stdout: str,
        ts_dir_host: str,
        ts_dir_container: str,
        out_parquet_dir: str,
        timeseries_chunksize: int,
        timeseries_nprocs_requested: int,
    ) -> Dict[str, Any]:
        written = 0
        skipped_existing = 0
        missing_csv = 0
        compacted_partitions = 0
        already_single_partitions = 0
        ts_nprocs_requested = timeseries_nprocs_requested
        ts_nprocs_effective = None

        parsed_ts = self.runner.parse_timeseries_stdout(stdout=stdout)
        parsed_requested = parsed_ts.get("timeseries_nprocs_requested")
        parsed_effective = parsed_ts.get("timeseries_nprocs_effective")
        day_files: Dict[str, str] = parsed_ts.get("day_files") or {}

        if isinstance(parsed_requested, int):
            ts_nprocs_requested = parsed_requested
        if isinstance(parsed_effective, int):
            ts_nprocs_effective = parsed_effective

        day_files = self._fill_day_files_fallback(
            day_files=day_files,
            ts_dir_host=ts_dir_host,
        )

        if not day_files:
            raise RuntimeError(
                "No per-day timeseries CSV metadata was produced by GRASS runner "
                f"(host_dir={ts_dir_host})."
            )

        logger.info("Detected per-day timeseries CSV files: %s", list(day_files.keys())[:10])

        day_paths, missing_csv = self._resolve_day_csv_paths(
            day_files=day_files,
            ts_dir_host=ts_dir_host,
            ts_dir_container=ts_dir_container,
        )

        if not day_paths:
            raise RuntimeError(
                "Per-day CSVs were announced but none found on host; "
                f"missing_csv={missing_csv} host_dir={ts_dir_host}"
            )

        max_workers = self._resolve_worker_count(day_paths_count=len(day_paths))

        logger.info("Converting %s day CSV(s) to parquet with %s worker(s)", len(day_paths), max_workers)
        futures = []
        with ProcessPoolExecutor(max_workers=max_workers) as executor:
            for day_csv_host in day_paths:
                futures.append(
                    executor.submit(
                        _convert_one_day_csv_to_partitions_worker,
                        day_csv_host,
                        out_parquet_dir,
                        timeseries_chunksize,
                        True,
                    )
                )

            for future in as_completed(futures):
                day_csv_host, written_files, skipped_rows = future.result()
                written += written_files
                if skipped_rows:
                    logger.warning("Skipped %s rows while converting %s", skipped_rows, day_csv_host)

                try:
                    os.remove(day_csv_host)
                except Exception:
                    pass

        self._cleanup_empty_dir(path=ts_dir_host)

        if written <= 0:
            raise RuntimeError(
                "Timeseries conversion completed but wrote zero parquet partitions."
            )

        compacted_partitions, already_single_partitions = self.artifacts.compact_timeseries_partitions_single_file(
            out_root_dir=out_parquet_dir,
        )
        logger.info(
            "Timeseries parquet compaction done: compacted=%s already_single=%s",
            compacted_partitions,
            already_single_partitions,
        )

        return {
            "timeseries_partitions_written": written,
            "timeseries_partitions_skipped_existing": skipped_existing,
            "timeseries_partitions_missing_csv": missing_csv,
            "timeseries_partitions_compacted": compacted_partitions,
            "timeseries_partitions_already_single": already_single_partitions,
            "timeseries_nprocs_requested": ts_nprocs_requested,
            "timeseries_nprocs_effective": ts_nprocs_effective,
        }

    @staticmethod
    def _fill_day_files_fallback(
        *,
        day_files: Dict[str, str],
        ts_dir_host: str,
    ) -> Dict[str, str]:
        if day_files:
            return day_files

        fallback: Dict[str, str] = {}
        try:
            if os.path.isdir(ts_dir_host):
                for filename in os.listdir(ts_dir_host):
                    if filename.startswith("ts_day_") and filename.endswith(".csv"):
                        doy = filename.replace("ts_day_", "").replace(".csv", "")
                        fallback[doy] = os.path.join(ts_dir_host, filename)
        except Exception:
            pass

        return fallback

    @staticmethod
    def _resolve_day_csv_paths(
        *,
        day_files: Dict[str, str],
        ts_dir_host: str,
        ts_dir_container: str,
    ) -> Tuple[List[str], int]:
        day_paths: List[str] = []
        missing_csv = 0

        for doy in sorted(day_files.keys()):
            src_val = str(day_files.get(doy) or "").strip()
            candidates: List[str] = []

            if src_val:
                prefix = ts_dir_container.rstrip("/") + "/"
                if src_val.startswith(prefix):
                    rel = src_val[len(prefix):].lstrip("/")
                    candidates.append(os.path.join(ts_dir_host, rel))
                candidates.append(src_val)

            candidates.append(os.path.join(ts_dir_host, f"ts_day_{doy}.csv"))

            found = next((path for path in candidates if os.path.exists(path)), "")
            if found:
                day_paths.append(found)
            else:
                missing_csv += 1

        return day_paths, missing_csv

    @staticmethod
    def _resolve_worker_count(*, day_paths_count: int) -> int:
        cpu = max(1, multiprocessing.cpu_count())
        return min(day_paths_count, max(1, cpu - 2), 4)

    @staticmethod
    def _cleanup_empty_dir(*, path: str) -> None:
        try:
            if os.path.isdir(path) and not os.listdir(path):
                os.rmdir(path)
        except Exception:
            pass
