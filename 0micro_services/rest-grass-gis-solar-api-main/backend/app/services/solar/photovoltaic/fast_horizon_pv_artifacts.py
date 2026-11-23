from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict

import pandas as pd
from fastapi import HTTPException

from backend.app.config import settings
from backend.app.core.result_manifest import ResultManifest

_RESULT_MANIFEST = ResultManifest()


class FastHorizonPVArtifacts:
    def planned_artifacts(self, *, location: str, mapset: str) -> Dict[str, str]:
        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})

        out_root = Path(storage_root) / "fast_horizon_pv_results" / str(location) / str(mapset)
        out_root.mkdir(parents=True, exist_ok=True)

        timeseries_root = out_root
        return {
            "out_root": str(out_root),
            "timeseries_root": str(timeseries_root),
        }

    def write_area_timeseries_outputs(
        self,
        *,
        area_timeseries_by_id: Dict[int, pd.DataFrame],
        area_energy_by_id: Dict[int, Dict[str, Any]],
        timeseries_root: str,
    ) -> Dict[str, Any]:
        Path(timeseries_root).mkdir(parents=True, exist_ok=True)

        areas_out: Dict[int, Dict[str, Any]] = {}
        manifest_entries: list[Dict[str, Any]] = []

        for suitable_area_id, area_df in area_timeseries_by_id.items():
            out_path = os.path.join(timeseries_root, f"suitable_area_id-{int(suitable_area_id)}.parquet")
            try:
                area_df.to_parquet(out_path, index=False)
            except Exception as exc:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "timeseries_write_failed",
                        "message": "Failed to write fast-horizon PV per-area timeseries parquet.",
                        "suitable_area_id": int(suitable_area_id),
                        "path": out_path,
                        "detail": str(exc),
                    },
                ) from exc

            energy = area_energy_by_id.get(int(suitable_area_id)) or {}
            areas_out[int(suitable_area_id)] = {
                "timeseries_path": out_path,
                "annual_energy_dc_Wh": float(energy.get("annual_energy_dc_Wh") or 0.0),
                "annual_energy_ac_Wh": (
                    float(energy["annual_energy_ac_Wh"])
                    if energy.get("annual_energy_ac_Wh") is not None
                    else None
                ),
            }
            manifest_entries.append(
                _RESULT_MANIFEST.result_entry(
                    result_type="tabular",
                    result_format="parquet",
                    path=out_path,
                    metadata={"suitable_area_id": int(suitable_area_id)},
                )
            )

        return {
            "areas": areas_out,
            "result_manifest": _RESULT_MANIFEST.unique_manifest(manifest_entries),
        }
