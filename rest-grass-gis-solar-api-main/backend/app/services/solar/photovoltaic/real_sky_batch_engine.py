import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from fastapi import HTTPException

from backend.app.core.pv_simulator import get_pv_simulator
from backend.app.core.result_manifest import ResultManifest
from backend.app.services.solar.photovoltaic.real_sky_batch_artifacts import RealSkyBatchArtifacts
from backend.app.services.solar.weather.real_sky_batch_weather import (
    CANON_REQUIRED,
    RealSkyBatchWeatherService,
)


BATCH_WRITE_TARGET_ROWS = 200_000
BATCH_WRITE_MAX_STEPS = 8

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()


class RealSkyBatchEngine:
    def __init__(
        self,
        *,
        artifacts: Optional[RealSkyBatchArtifacts] = None,
        weather: Optional[RealSkyBatchWeatherService] = None,
    ) -> None:
        self.artifacts = artifacts or RealSkyBatchArtifacts()
        self.weather = weather or RealSkyBatchWeatherService()

    def run_batch_core(
        self,
        *,
        suitable_areas_parquet_path: str,
        hot_root: str,
        location: str,
        mapset: str,
        suitable_area_ids: List[int],
        timestamps_real: Optional[List[datetime]],
        weather_host_path: Optional[str],
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
        weather_df_prepared: Optional[pd.DataFrame] = None,
        weather_col_map: Optional[Dict[str, str]] = None,
        out_root: Optional[str] = None,
        ray_num_cpus: Optional[int] = None,
        artifacts: Optional[RealSkyBatchArtifacts] = None,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        gamma_pdc: float = -0.003,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not suitable_area_ids:
            raise HTTPException(status_code=400, detail={"error": "no_areas", "message": "suitable_area_ids is empty."})

        output_mode_norm = str(output_mode).strip().lower()
        if output_mode_norm not in {"dc", "dc_ac"}:
            raise HTTPException(status_code=400, detail={"error": "invalid_output_mode", "value": output_mode})
        if power_density_W_per_m2 <= 0:
            raise HTTPException(status_code=400, detail={"error": "invalid_power_density", "value": power_density_W_per_m2})
        if gamma_pdc > 0 or gamma_pdc < -0.02:
            raise HTTPException(status_code=400, detail={"error": "invalid_gamma_pdc", "value": gamma_pdc})
        if output_mode_norm == "dc_ac":
            if dc_ac_ratio <= 0:
                raise HTTPException(status_code=400, detail={"error": "invalid_dc_ac_ratio", "value": dc_ac_ratio})
            if eta_inv_nom <= 0 or eta_inv_nom > 1.0:
                raise HTTPException(status_code=400, detail={"error": "invalid_eta_inv_nom", "value": eta_inv_nom})
            if eta_inv_ref <= 0 or eta_inv_ref > 1.0:
                raise HTTPException(status_code=400, detail={"error": "invalid_eta_inv_ref", "value": eta_inv_ref})

        temp_model_norm = str(temp_model).strip().lower()
        if temp_model_norm not in {"sapm", "pvsyst"}:
            raise HTTPException(status_code=400, detail={"error": "invalid_temp_model", "value": temp_model})
        temp_class_norm = temp_class.strip() if isinstance(temp_class, str) and temp_class.strip() else None

        if ray_num_cpus is not None:
            logger.info(
                "run_batch_core uses shared in-process PV simulators; ray_num_cpus is ignored.",
                extra={"ray_num_cpus": ray_num_cpus},
            )

        if weather_df_prepared is not None:
            df_weather = weather_df_prepared.sort_index()
            col_map = dict(weather_col_map or {})
            required_map_keys = CANON_REQUIRED
            missing_map = [k for k in required_map_keys if k not in col_map]
            if missing_map:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "weather_columns_missing",
                        "message": "weather_col_map is missing required canonical keys.",
                        "missing_keys": missing_map,
                    },
                )
        else:
            if not weather_host_path or not os.path.isfile(weather_host_path):
                raise HTTPException(status_code=400, detail={"error": "weather_file_not_found", "path": weather_host_path})
            if not isinstance(weather_columns, dict):
                raise HTTPException(
                    status_code=400,
                    detail={"error": "weather_columns_missing", "message": "weather_columns mapping is required."},
                )
            df_weather, _, col_map = self.weather.load_weather_table_for_batch(
                weather_host_path=weather_host_path,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
                timezone=timezone,
            )

        if timestamps_real is None:
            timestamps_real = self.weather.timestamps_from_weather_index(df_weather)
            if not timestamps_real:
                raise HTTPException(status_code=400, detail={"error": "no_weather_timestamps"})
        elif not timestamps_real:
            raise HTTPException(status_code=400, detail={"error": "no_timestamps", "message": "timestamps_real is empty."})
        else:
            target_idx = self.weather.normalize_requested_timestamps_utc(timestamps_real)
            df_weather = self.weather.align_weather_to_timestamps(
                df_weather=df_weather,
                target_index_utc=target_idx,
                col_map=col_map,
            )
            timestamps_real = [t.to_pydatetime() for t in target_idx]

        simulators_by_area: Dict[int, Any] = {}
        for area_id in suitable_area_ids:
            area_key = int(area_id)
            simulators_by_area[area_key] = get_pv_simulator(
                suitable_areas_parquet_path=suitable_areas_parquet_path,
                hot_root=hot_root,
                location=location,
                mapset=mapset,
                suitable_area_id=area_key,
                power_density_W_per_m2=float(power_density_W_per_m2),
                output_mode=output_mode_norm,
                dc_ac_ratio=float(dc_ac_ratio),
                eta_inv_nom=float(eta_inv_nom),
                eta_inv_ref=float(eta_inv_ref),
                gamma_pdc=float(gamma_pdc),
                temp_model=temp_model_norm,
                temp_class=temp_class_norm,
            )

        logger.info(
            "Batch core prepared shared PV simulators",
            extra={
                "ray_num_cpus_ignored": ray_num_cpus,
                "suitable_areas_count": len(suitable_area_ids),
                "timesteps_count": len(timestamps_real),
                "out_root": out_root,
                "simulators_count": len(simulators_by_area),
                "timestamp_format": timestamp_format,
                "timezone": timezone,
            },
        )

        result_rows_count = 0
        written_path = out_root
        write_buffer: List[Dict[str, Any]] = []
        buffered_steps = 0
        area_writers: Dict[int, pq.ParquetWriter] = {}

        if out_root is not None:
            os.makedirs(out_root, exist_ok=True)

        total_ts = len(timestamps_real)

        try:
            for i, t in enumerate(timestamps_real, start=1):
                ts_utc = pd.Timestamp(t)
                if ts_utc.tzinfo is None:
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "error": "timestamp_not_utc_aware",
                            "message": "timestamps_real must be UTC-aware datetimes.",
                        },
                    )

                ts_utc = ts_utc.tz_convert("UTC")

                weather_row = self.weather.weather_row_for_ts(
                    df_weather=df_weather,
                    ts_utc=ts_utc,
                    col_map=col_map,
                )

                ts_step = ts_utc.to_pydatetime()

                for area_id in suitable_area_ids:
                    area_key = int(area_id)
                    out = simulators_by_area[area_key].do_step(
                        timestamp=ts_step,
                        weather=weather_row,
                    )
                    write_buffer.append(out)
                    result_rows_count += 1

                buffered_steps += 1

                should_flush = (
                    len(write_buffer) >= BATCH_WRITE_TARGET_ROWS
                    or buffered_steps >= BATCH_WRITE_MAX_STEPS
                    or i == total_ts
                )

                if out_root is not None and should_flush and write_buffer:
                    df_batch = pd.DataFrame(write_buffer)

                    if "suitable_area_id" not in df_batch.columns:
                        raise HTTPException(
                            status_code=400,
                            detail={
                                "error": "suitable_area_id_missing",
                                "message": (
                                    "suitable_area_id column is required "
                                    "for batch output."
                                ),
                            },
                        )

                    grouped = df_batch.groupby(
                        "suitable_area_id",
                        sort=True,
                    )

                    for area_id, group in grouped:
                        area_key = int(area_id)
                        out_path = os.path.join(
                            out_root,
                            f"suitable_area_id-{area_key}.parquet",
                        )

                        table = pa.Table.from_pandas(
                            group,
                            preserve_index=False,
                        )

                        writer = area_writers.get(area_key)

                        if writer is None:
                            if os.path.exists(out_path):
                                os.remove(out_path)

                            writer = pq.ParquetWriter(
                                out_path,
                                table.schema,
                            )
                            area_writers[area_key] = writer

                        writer.write_table(table)

                    write_buffer.clear()
                    buffered_steps = 0

                if i % 10 == 0 or i == 1 or i == total_ts:
                    logger.info(
                        "real_sky_batch progress",
                        extra={
                            "done_timesteps": i,
                            "total_timesteps": total_ts,
                            "rows_written_so_far": result_rows_count,
                            "last_timestamp_real_utc": ts_utc.isoformat(),
                        },
                    )

        finally:
            for writer in area_writers.values():
                try:
                    writer.close()
                except Exception:
                    logger.exception(
                        "Failed to close real-sky Parquet writer."
                    )

        return {
            "mode": "batch_core_ray",
            "suitable_areas_count": len(suitable_area_ids),
            "timesteps_count": len(timestamps_real),
            "out_root": written_path,
            "timestamp_format": timestamp_format,
            "timezone": timezone,
            "power_density_W_per_m2": float(power_density_W_per_m2),
            "output_mode": output_mode_norm,
            "dc_ac_ratio": (
                float(dc_ac_ratio)
                if output_mode_norm == "dc_ac"
                else None
            ),
            "eta_inv_nom": (
                float(eta_inv_nom)
                if output_mode_norm == "dc_ac"
                else None
            ),
            "eta_inv_ref": (
                float(eta_inv_ref)
                if output_mode_norm == "dc_ac"
                else None
            ),
            "gamma_pdc": float(gamma_pdc),
            "temp_model": temp_model_norm,
            "temp_class": temp_class_norm,
            "result_manifest": (
                [
                    _RESULT_MANIFEST.result_entry(
                        result_type="tabular",
                        result_format="parquet",
                        path=str(written_path),
                        metadata={
                            "layout": "one_file_per_suitable_area",
                        },
                    )
                ]
                if written_path
                else []
            ),
        }

    def run_batch_library(
        self,
        *,
        suitable_areas_parquet_path: str,
        hot_root: str,
        location: str,
        mapset: str,
        suitable_area_ids: List[int],
        weather_host_path: str,
        weather_columns: Dict[str, str],
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
        out_root: Optional[str] = None,
        ray_num_cpus: Optional[int] = None,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        gamma_pdc: float = -0.003,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.run_batch_core(
            suitable_areas_parquet_path=suitable_areas_parquet_path,
            hot_root=hot_root,
            location=location,
            mapset=mapset,
            suitable_area_ids=suitable_area_ids,
            timestamps_real=None,
            weather_host_path=weather_host_path,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
            timezone=timezone,
            out_root=out_root,
            ray_num_cpus=ray_num_cpus,
            power_density_W_per_m2=float(power_density_W_per_m2),
            output_mode=str(output_mode).strip().lower(),
            dc_ac_ratio=float(dc_ac_ratio),
            eta_inv_nom=float(eta_inv_nom),
            eta_inv_ref=float(eta_inv_ref),
            gamma_pdc=float(gamma_pdc),
            temp_model=str(temp_model).strip().lower(),
            temp_class=(temp_class.strip() if isinstance(temp_class, str) and temp_class.strip() else None),
        )
