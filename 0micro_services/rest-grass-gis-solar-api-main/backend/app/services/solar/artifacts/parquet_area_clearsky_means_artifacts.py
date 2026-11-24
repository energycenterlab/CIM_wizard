from __future__ import annotations

import logging
import os
import shutil
from typing import Any, Dict, Optional, Set

import pandas as pd

logger = logging.getLogger(__name__)


class AreaClearskyMeansArtifacts:
    """Artifact/materialization helpers for area-clearsky-means parquet workflow."""

    @staticmethod
    def _area_partition_dirname(area_id: int) -> str:
        return f"suitable_area_id-{int(area_id)}"

    @staticmethod
    def _is_area_partition_dir(name: str) -> bool:
        return name.startswith("suitable_area_id-") or name.startswith("suitable_area_id=")

    @staticmethod
    def area_means_base_dir(*, out_root_dir: str, location: str, mapset: str) -> str:
        return os.path.join(out_root_dir, f"{location}", f"{mapset}")

    def clear_previous_area_results(self, *, base_dir: str) -> int:
        """
        Remove all per-area outputs (final part files and staging shards) of earlier runs.

        Every run recomputes every area from all timestamp partitions, and
        finalize_area_clearsky_means_part_files merges new shards into an existing
        part-000001.parquet. Leftovers would therefore be appended to the new results:
        duplicated rows on a rerun, or rows of a different polygon when suitable areas
        were recomputed in between. The point-to-area mapping cache (_cache) is kept;
        it is keyed on its input files.
        Returns the number of removed area folders.
        """
        if not os.path.isdir(base_dir):
            return 0

        removed = 0
        for name in os.listdir(base_dir):
            if not self._is_area_partition_dir(name):
                continue
            shutil.rmtree(os.path.join(base_dir, name), ignore_errors=True)
            removed += 1
        return removed

    def build_mapping_cache_signature(self, *, points_path: str, areas_path: str) -> str:
        fp_points = self._file_fingerprint(points_path)
        fp_areas = self._file_fingerprint(areas_path)
        if not fp_points or not fp_areas:
            return ""
        return f"points={fp_points}|areas={fp_areas}"

    def mapping_cache_default_path(self, *, out_root_dir: str, location: str, mapset: str) -> str:
        base_dir = self.area_means_base_dir(out_root_dir=out_root_dir, location=location, mapset=mapset)
        return os.path.join(base_dir, "_cache", "point_to_area_mapping.parquet")

    @staticmethod
    def load_point_to_area_mapping_from_cache(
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

    @staticmethod
    def persist_point_to_area_mapping_cache(*, mapping_df: pd.DataFrame, cache_path: str) -> None:
        required = ["point_id", "suitable_area_id"]
        if any(c not in mapping_df.columns for c in required):
            return
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        mapping_df[required].drop_duplicates().reset_index(drop=True).to_parquet(cache_path, index=False)

    def write_area_clearsky_means_stage_by_area(
        self,
        *,
        out_root_dir: str,
        location: str,
        mapset: str,
        aggregated_df: pd.DataFrame,
        batch_id: int,
    ) -> Set[int]:
        """
        Fast write path for System 2.3:
        write per-batch staging shards without reading/rewriting final files.

        Output layout:
          out_root_dir/
            location=<loc>/
              mapset=<mapset>/
                suitable_area_id-<id>/
                  _stage/
                    part-<batch_id>.parquet
        """
        required = [
            "suitable_area_id",
            "timestamp_clear",
            "beam_clear_area_mean",
            "diff_clear_area_mean",
        ]
        missing = [c for c in required if c not in aggregated_df.columns]
        if missing:
            raise ValueError(f"aggregated_df missing required columns: {missing}")

        if aggregated_df.empty:
            return set()

        base_dir = self.area_means_base_dir(out_root_dir=out_root_dir, location=location, mapset=mapset)
        os.makedirs(base_dir, exist_ok=True)

        touched_area_ids: Set[int] = set()
        for area_id, part_df in aggregated_df.groupby("suitable_area_id", sort=True):
            area_id_int = int(area_id)
            area_dir = os.path.join(base_dir, self._area_partition_dirname(area_id_int))
            stage_dir = os.path.join(area_dir, "_stage")
            os.makedirs(stage_dir, exist_ok=True)
            stage_path = os.path.join(stage_dir, f"part-{int(batch_id):06d}.parquet")
            part_df.to_parquet(stage_path, index=False)
            touched_area_ids.add(area_id_int)

        return touched_area_ids

    def finalize_area_clearsky_means_part_files(
        self,
        *,
        out_root_dir: str,
        location: str,
        mapset: str,
        touched_area_ids: Optional[Set[int]] = None,
    ) -> int:
        """
        Merge per-area staging shards once into final single-file output:
          suitable_area_id-<id>/part-000001.parquet
        Returns number of finalized areas.
        """
        base_dir = self.area_means_base_dir(out_root_dir=out_root_dir, location=location, mapset=mapset)
        if not os.path.isdir(base_dir):
            return 0

        candidate_names = []
        if touched_area_ids:
            candidate_names = [self._area_partition_dirname(int(aid)) for aid in sorted(touched_area_ids)]
        else:
            candidate_names = sorted(os.listdir(base_dir))

        finalized_areas = 0
        for name in candidate_names:
            if not self._is_area_partition_dir(name):
                continue

            area_dir = os.path.join(base_dir, name)
            stage_dir = os.path.join(area_dir, "_stage")
            if not os.path.isdir(stage_dir):
                continue

            stage_files = sorted(
                [
                    os.path.join(stage_dir, fn)
                    for fn in os.listdir(stage_dir)
                    if fn.endswith(".parquet")
                ]
            )
            if not stage_files:
                try:
                    os.rmdir(stage_dir)
                except Exception:
                    pass
                continue

            frames = []
            out_path = os.path.join(area_dir, "part-000001.parquet")
            legacy_out_path = os.path.join(area_dir, "part.parquet")
            if os.path.exists(out_path):
                frames.append(pd.read_parquet(out_path))
            elif os.path.exists(legacy_out_path):
                frames.append(pd.read_parquet(legacy_out_path))

            for fp in stage_files:
                frames.append(pd.read_parquet(fp))

            combined = pd.concat(frames, ignore_index=True)
            combined = combined.sort_values(["timestamp_clear"]).reset_index(drop=True)

            tmp_out = os.path.join(area_dir, f".part-000001.parquet.tmp.{os.getpid()}")
            combined.to_parquet(tmp_out, index=False)
            os.replace(tmp_out, out_path)
            finalized_areas += 1

            if os.path.exists(legacy_out_path):
                try:
                    os.remove(legacy_out_path)
                except Exception:
                    pass

            for fp in stage_files:
                try:
                    os.remove(fp)
                except Exception:
                    pass
            try:
                os.rmdir(stage_dir)
            except Exception:
                pass

        return finalized_areas

    @staticmethod
    def _file_fingerprint(path: str) -> str:
        p = str(path or "").strip()
        if not p or not os.path.exists(p):
            return ""
        st = os.stat(p)
        return f"{os.path.abspath(p)}:{int(st.st_mtime_ns)}:{int(st.st_size)}"
