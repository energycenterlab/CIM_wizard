from __future__ import annotations

import logging
import os
import re
import shutil
from typing import Dict, List, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


class PointsStaticParquetArtifacts:
    """Parquet/materialization logic for points-static parquet workflow."""

    @staticmethod
    def _timestamp_partition_dirname(timestamp_clear: str) -> str:
        return f"timestamp_clear-{timestamp_clear}"

    @staticmethod
    def _is_timestamp_partition_dir(name: str) -> bool:
        return str(name).startswith("timestamp_clear-") or str(name).startswith("timestamp_clear=")

    @staticmethod
    def extract_angle_suffix(name: str) -> int:
        """
        Extract azimuth suffix from horizon raster names.

        Examples:
          - horizon_DSM_000 -> 0
          - horizon_DSM_020 -> 20

        Returns a sortable int; unknown formats go to the end.
        """
        if not name:
            return 999999

        match = re.search(r"_(\d{3})$", str(name).strip())
        if not match:
            logger.warning("Could not extract horizon angle suffix from name=%r", name)
            return 999999

        try:
            value = int(match.group(1))
        except ValueError:
            logger.warning("Invalid horizon angle suffix in name=%r", name)
            return 999999

        if value < 0 or value > 360:
            logger.warning("Horizon angle suffix out of expected range (0..360): %s in name=%r", value, name)
        return value

    @classmethod
    def write_points_static_parquet(
        cls,
        *,
        csv_path: str,
        out_parquet_path: str,
        horizon_rasters: List[str],
    ) -> None:
        """
        Read CSV produced by GRASS and write points_static.parquet with professor schema:

          point_id, x, y, slope, aspect, horizon_angles(list<float>)

        Key rule:
        - horizon_angles MUST have a fixed length equal to len(horizon_rasters)
          (missing columns become None at the correct positions).
        """
        df = pd.read_csv(csv_path)

        required_base = ["point_id", "x", "y", "slope", "aspect"]
        missing = [column for column in required_base if column not in df.columns]
        if missing:
            raise ValueError(f"Missing required columns in static CSV: {missing}")

        rasters_sorted = sorted(horizon_rasters, key=cls.extract_angle_suffix)
        horizon_columns = [f"h{r.rsplit('_', 1)[-1]}" for r in rasters_sorted]

        missing_h = [column for column in horizon_columns if column not in df.columns]
        if missing_h:
            logger.warning(
                "Some horizon columns are missing in CSV; will fill with nulls at correct positions: %s",
                missing_h,
            )
            for column in missing_h:
                df[column] = pd.NA

        df["point_id"] = pd.to_numeric(df["point_id"], errors="coerce").astype("Int64")
        for column in ["x", "y", "slope", "aspect"]:
            df[column] = pd.to_numeric(df[column], errors="coerce")

        for column in horizon_columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

        matrix = df[horizon_columns].to_numpy(dtype="float64", copy=False)
        horizon_angles = [
            [None if (value != value) else float(value) for value in row]
            for row in matrix
        ]
        df["horizon_angles"] = horizon_angles

        out_df = df[["point_id", "x", "y", "slope", "aspect", "horizon_angles"]].copy()

        null_ids = int(out_df["point_id"].isna().sum())
        if null_ids:
            logger.warning("points_static: %s rows have null point_id after parsing CSV", null_ids)

        os.makedirs(os.path.dirname(out_parquet_path), exist_ok=True)
        out_df.to_parquet(out_parquet_path, index=False)

    @staticmethod
    def write_timeseries_partition(
        *,
        csv_path: str,
        out_root_dir: str,
        timestamp_clear: str,
    ) -> str:
        """
        Convert a timeseries CSV to partitioned parquet:

          <out_root_dir>/points_clearsky_timeseries.parquet/
            timestamp_clear-<timestamp_clear>/
              ts_<timestamp_clear>.parquet

        Supports BOTH inputs:
        1) Legacy per-timestamp CSV (columns: point_id, beam_clear, diff_clear)
           -> timestamp_clear is passed as argument and added.
        2) New optimized CSV (columns: point_id, beam_clear, diff_clear, timestamp_clear)
           -> timestamp_clear is read from file; the function will validate it matches argument.

        Enforces strict column order: point_id, timestamp_clear, beam_clear, diff_clear
        """
        df = pd.read_csv(csv_path)

        expected_base = {"point_id", "beam_clear", "diff_clear"}
        if not expected_base.issubset(set(df.columns)):
            missing = sorted(list(expected_base - set(df.columns)))
            raise ValueError(f"Timeseries CSV missing columns: {missing} (csv_path={csv_path})")

        if "timestamp_clear" in df.columns:
            unique_ts = df["timestamp_clear"].dropna().astype(str).unique().tolist()
            if len(unique_ts) == 0:
                df["timestamp_clear"] = timestamp_clear
            elif len(unique_ts) == 1:
                if str(unique_ts[0]) != str(timestamp_clear):
                    logger.warning(
                        "timestamp_clear in CSV does not match argument. csv=%s arg=%s (using csv value)",
                        unique_ts[0], timestamp_clear,
                    )
                    timestamp_clear = str(unique_ts[0])
            else:
                raise ValueError(
                    f"Timeseries CSV contains multiple timestamp_clear values ({unique_ts[:5]}...). "
                    f"Use the batch writer that splits/groupbys by timestamp_clear. csv_path={csv_path}"
                )
        else:
            df["timestamp_clear"] = timestamp_clear

        df["point_id"] = pd.to_numeric(df["point_id"], errors="coerce").astype("Int64")
        df["beam_clear"] = pd.to_numeric(df["beam_clear"], errors="coerce")
        df["diff_clear"] = pd.to_numeric(df["diff_clear"], errors="coerce")
        df["timestamp_clear"] = df["timestamp_clear"].astype(str)

        df = df[["point_id", "timestamp_clear", "beam_clear", "diff_clear"]]

        part_dir = os.path.join(
            out_root_dir,
            "points_clearsky_timeseries.parquet",
            PointsStaticParquetArtifacts._timestamp_partition_dirname(timestamp_clear),
        )
        os.makedirs(part_dir, exist_ok=True)

        out_file = os.path.join(part_dir, f"ts_{timestamp_clear}.parquet")
        df.to_parquet(out_file, index=False)
        return out_file

    @staticmethod
    def write_timeseries_partitions_from_day_csv(
        *,
        day_csv_path: str,
        out_root_dir: str,
        chunksize: int = 250_000,
        overwrite_partitions: bool = True,
    ) -> Tuple[int, int]:
        """
        Convert a per-day CSV (contains MANY timestamps) into partitioned parquet by timestamp_clear.

        Returns: (written_part_files, skipped_rows)
        """
        if not os.path.exists(day_csv_path):
            raise FileNotFoundError(f"Day CSV not found: {day_csv_path}")

        written_files = 0
        skipped_rows = 0

        required = {"point_id", "beam_clear", "diff_clear", "timestamp_clear"}

        base_out_dir = os.path.join(out_root_dir, "points_clearsky_timeseries.parquet")
        os.makedirs(base_out_dir, exist_ok=True)

        cleaned_partitions: set[str] = set()
        partition_counters: Dict[str, int] = {}

        for chunk in pd.read_csv(day_csv_path, chunksize=chunksize):
            if not required.issubset(set(chunk.columns)):
                missing = sorted(list(required - set(chunk.columns)))
                raise ValueError(f"Missing columns in day CSV: {missing} (path={day_csv_path})")

            chunk["point_id"] = pd.to_numeric(chunk["point_id"], errors="coerce").astype("Int64")
            chunk["beam_clear"] = pd.to_numeric(chunk["beam_clear"], errors="coerce")
            chunk["diff_clear"] = pd.to_numeric(chunk["diff_clear"], errors="coerce")
            chunk["timestamp_clear"] = chunk["timestamp_clear"].astype(str)

            before = len(chunk)
            chunk = chunk.dropna(subset=["timestamp_clear", "point_id"])
            skipped_rows += max(0, before - len(chunk))

            chunk = chunk[["point_id", "timestamp_clear", "beam_clear", "diff_clear"]]

            for ts, gdf in chunk.groupby("timestamp_clear", sort=False):
                part_dir = os.path.join(base_out_dir, PointsStaticParquetArtifacts._timestamp_partition_dirname(str(ts)))

                if overwrite_partitions and ts not in cleaned_partitions:
                    if os.path.isdir(part_dir):
                        shutil.rmtree(part_dir)
                    os.makedirs(part_dir, exist_ok=True)
                    cleaned_partitions.add(ts)
                    partition_counters[ts] = 0
                else:
                    os.makedirs(part_dir, exist_ok=True)
                    if ts not in partition_counters:
                        max_idx = -1
                        try:
                            for fn in os.listdir(part_dir):
                                if fn.startswith("part-") and fn.endswith(".parquet"):
                                    num = fn.replace("part-", "").replace(".parquet", "")
                                    if num.isdigit():
                                        max_idx = max(max_idx, int(num))
                        except Exception:
                            pass
                        partition_counters[ts] = max_idx + 1

                idx = partition_counters.get(ts, 0)
                out_file = os.path.join(part_dir, f"part-{idx:06d}.parquet")

                if not overwrite_partitions:
                    while os.path.exists(out_file):
                        idx += 1
                        out_file = os.path.join(part_dir, f"part-{idx:06d}.parquet")

                gdf.to_parquet(out_file, index=False)
                partition_counters[ts] = idx + 1
                written_files += 1

        return written_files, skipped_rows

    @classmethod
    def convert_one_day_csv_to_partitions(
        cls,
        day_csv_path: str,
        out_parquet_dir: str,
        chunksize: int,
        overwrite_partitions: bool,
    ) -> Tuple[str, int, int]:
        """
        Worker: convert one per-day CSV to partitioned parquet.
        Returns: (day_csv_path, written_files, skipped_rows)
        """
        written_files, skipped = cls.write_timeseries_partitions_from_day_csv(
            day_csv_path=day_csv_path,
            out_root_dir=out_parquet_dir,
            chunksize=chunksize,
            overwrite_partitions=overwrite_partitions,
        )
        return day_csv_path, written_files, skipped

    @staticmethod
    def compact_timeseries_partitions_single_file(
        *,
        out_root_dir: str,
    ) -> Tuple[int, int]:
        """
        Ensure each timestamp_clear partition contains exactly one parquet file.
        Returns (compacted_partition_count, already_single_partition_count).
        """
        base_out_dir = os.path.join(out_root_dir, "points_clearsky_timeseries.parquet")
        if not os.path.isdir(base_out_dir):
            return 0, 0

        compacted = 0
        already_single = 0

        for entry in sorted(os.listdir(base_out_dir)):
            part_dir = os.path.join(base_out_dir, entry)
            if not os.path.isdir(part_dir):
                continue
            if not PointsStaticParquetArtifacts._is_timestamp_partition_dir(entry):
                continue

            parquet_files = sorted(
                [
                    fn for fn in os.listdir(part_dir)
                    if fn.endswith(".parquet") and fn != "__tmp_compacted.parquet"
                ]
            )
            if not parquet_files:
                continue
            if len(parquet_files) == 1:
                already_single += 1
                continue

            frames: List[pd.DataFrame] = []
            for fn in parquet_files:
                fp = os.path.join(part_dir, fn)
                frames.append(pd.read_parquet(fp))

            merged = pd.concat(frames, ignore_index=True)
            out_file = os.path.join(part_dir, "part-000000.parquet")
            tmp_out_file = os.path.join(part_dir, "__tmp_compacted.parquet")
            merged.to_parquet(tmp_out_file, index=False)

            for fn in parquet_files:
                fp = os.path.join(part_dir, fn)
                if os.path.exists(fp):
                    os.remove(fp)

            os.replace(tmp_out_file, out_file)
            compacted += 1

        return compacted, already_single
