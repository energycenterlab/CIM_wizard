import os
import re
from typing import Any, Dict, List, Optional

import pandas as pd
from fastapi import HTTPException


class RealSkyBatchArtifacts:
    def write_batch_results_partitioned(
        self,
        *,
        results: List[Dict[str, Any]],
        out_root: str,
        partition_col: str = "timestamp_clear",
        part_counters: Optional[Dict[str, int]] = None,
    ) -> str:
        """
        Write batch results to a partitioned Parquet dataset under `out_root`.

        Partitioning layout:
            <out_root>/
                <partition_col>-<value>/
                    part-000000.parquet
                    part-000001.parquet
                    ...
        """
        if not out_root or out_root.strip() in {".", "/"}:
            raise HTTPException(
                status_code=500,
                detail={"error": "invalid_out_root", "out_root": out_root},
            )

        os.makedirs(out_root, exist_ok=True)

        df = pd.DataFrame(results)
        if df.empty:
            return out_root

        if partition_col not in df.columns:
            raise HTTPException(
                status_code=400,
                detail={"error": "partition_col_missing", "partition_col": partition_col},
            )

        try:
            grouped = df.groupby(partition_col, sort=True)
        except TypeError:
            df[partition_col] = df[partition_col].astype(str)
            grouped = df.groupby(partition_col, sort=True)

        for key, g in grouped:
            part_dir = os.path.join(out_root, f"{partition_col}-{key}")
            os.makedirs(part_dir, exist_ok=True)

            next_id: int
            if part_counters is not None and part_dir in part_counters:
                next_id = int(part_counters[part_dir]) + 1
            else:
                existing = [f for f in os.listdir(part_dir) if f.endswith(".parquet")]
                nums: List[int] = []
                for f in existing:
                    m_new = re.match(r"^part-(\d+)\.parquet$", f)
                    if m_new:
                        nums.append(int(m_new.group(1)))
                        continue
                    # Backward compatibility with previously produced batch files.
                    m_old = re.match(r"^part_(\d+)\.parquet$", f)
                    if m_old:
                        nums.append(int(m_old.group(1)))
                next_id = (max(nums) + 1) if nums else 0

            fn = os.path.join(part_dir, f"part-{next_id:06d}.parquet")
            g.to_parquet(fn, index=False)
            if part_counters is not None:
                part_counters[part_dir] = next_id

        return out_root
