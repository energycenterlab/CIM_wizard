import re
from typing import Dict, Any, Optional
from sqlalchemy.orm import Session
from fastapi import HTTPException, UploadFile
import pandas as pd
import os
from backend.app.models.models import Job as JobModel
from pathlib import Path
import logging

from backend.app.config import settings
from backend.app.core.result_store import ResultStore
from backend.app.services.solar.photovoltaic.real_sky_batch_engine import RealSkyBatchEngine
from backend.app.services.solar.weather.openmeteo_weather import OpenMeteoWeatherService
from backend.app.services.solar.photovoltaic.real_sky_batch_artifacts import RealSkyBatchArtifacts
from backend.app.services.solar.photovoltaic.real_sky_batch_inputs import RealSkyBatchInputService
from backend.app.services.solar.weather.real_sky_batch_weather import (
    OPEN_METEO_TARGET_FREQ,
    WEATHER_ALLOWED_EXTS,
    WEATHER_ALLOWED_FORMATS_MESSAGE,
    RealSkyBatchWeatherService,
)

logger = logging.getLogger(__name__)


class RealSkyBatchSimulationService:
    def __init__(self, *, db: Session) -> None:
        self.db = db
        self.result_store = ResultStore()
        self.weather = RealSkyBatchWeatherService()
        self.artifacts = RealSkyBatchArtifacts()
        self.engine = RealSkyBatchEngine(artifacts=self.artifacts)
        self.inputs = RealSkyBatchInputService(db=self.db)

    def _ensure_owner(self, actinia_owner: str) -> None:
        if not actinia_owner or not str(actinia_owner).strip():
            raise HTTPException(status_code=401, detail={"error": "owner_missing"})

    def _mark_job_failed(self, *, job_id: int, error: Exception) -> None:
        self.db.rollback()
        job_to_update = self.db.query(JobModel).filter(JobModel.id == job_id).first()
        if job_to_update:
            job_to_update.status = "failed"
            job_to_update.error_message = str(error)
            current_params = dict(job_to_update.parameters or {})
            current_params["error"] = str(error)
            current_params["error_message"] = str(error)
            job_to_update.parameters = current_params
            self.db.commit()

    def _insert_job_row(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        parameters: Dict[str, Any],
        error_message: Optional[str] = None,
    ) -> JobModel:
        status_norm = str(status or "").strip().lower()
        derived_error_message = error_message
        if (
            not derived_error_message
            and status_norm in {"failed", "error"}
            and isinstance(parameters, dict)
        ):
            msg = (
                parameters.get("error_message")
                or parameters.get("error")
                or parameters.get("message")
            )
            if msg:
                derived_error_message = str(msg)

        job_row = JobModel(
            user_id=user_id,
            job_type=job_type,
            status=status,
            error_message=derived_error_message,
            parameters=parameters,
        )
        self.db.add(job_row)
        self.db.flush()
        self.result_store.persist_result_manifest(
            db=self.db,
            job_id=int(job_row.id),
            user_id=user_id,
            manifest=(parameters or {}).get("result_manifest", []),
        )
        self.db.commit()
        self.db.refresh(job_row)
        return job_row

    def run_open_meteo_weather_parquet(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: str,
        start_date: str,
        end_date: str,
        timezone: str = "UTC",
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        weather_service: Optional[OpenMeteoWeatherService] = None,
    ) -> Dict[str, Any]:
        self._ensure_owner(actinia_owner)

        location, mapset, suitable_areas_parquet_path = self.inputs.resolve_suitable_areas(
            user_id=user_id,
            session_id=session_id,
        )
        tz_name = self.weather.validate_timezone_name(timezone)

        df_weather, _, query_meta = self.weather.build_open_meteo_weather_table(
            suitable_areas_parquet_path=suitable_areas_parquet_path,
            start_date=str(start_date),
            end_date=str(end_date),
            timezone=tz_name,
            latitude=latitude,
            longitude=longitude,
            weather_service=weather_service,
        )
        if df_weather.empty:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "open_meteo_fetch_failed",
                    "message": "Open-Meteo returned no rows after resampling.",
                },
            )

        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})

        out_dir = Path(storage_root) / "weather_openmeteo" / str(location) / str(mapset)
        out_dir.mkdir(parents=True, exist_ok=True)

        start_safe = re.sub(r"[^0-9-]+", "_", str(start_date))
        end_safe = re.sub(r"[^0-9-]+", "_", str(end_date))
        file_name = f"openmeteo_{start_safe}_{end_safe}_{OPEN_METEO_TARGET_FREQ}.parquet"
        parquet_path = out_dir / file_name

        df_out = df_weather.sort_index().copy()
        preferred_cols = ["timestamp", "dni", "dhi", "ghi", "temp_air", "wind_speed"]
        out_cols = [c for c in preferred_cols if c in df_out.columns]
        if out_cols:
            df_out = df_out[out_cols]

        try:
            df_out.to_parquet(str(parquet_path), index=False)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "weather_parquet_write_failed",
                    "message": "Failed to write Open-Meteo weather parquet artifact.",
                    "path": str(parquet_path),
                    "details": str(exc),
                },
            ) from exc

        first_ts = pd.Timestamp(df_weather.index.min()).isoformat()
        last_ts = pd.Timestamp(df_weather.index.max()).isoformat()
        return {
            "status": "finished",
            "message": "Open-Meteo weather parquet artifact created successfully.",
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "weather_parquet_path": str(parquet_path),
            "first_timestamp": first_ts,
            "last_timestamp": last_ts,
            "latitude": float(query_meta.get("weather_query_lat")),
            "longitude": float(query_meta.get("weather_query_lon")),
            "weather_query_source": str(query_meta.get("weather_query_source")),
            "start_date": str(start_date),
            "end_date": str(end_date),
            "target_freq": OPEN_METEO_TARGET_FREQ,
            "row_count": int(len(df_out)),
        }

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: str,
        weather_file: Optional[UploadFile],
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str],
        timezone: str,
        ray_num_cpus: Optional[int],
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
        gamma_pdc: float,
        temp_model: str,
        temp_class: Optional[str],
    ) -> Dict[str, Any]:
        self._ensure_owner(actinia_owner)

        timezone_norm = self.weather.validate_timezone_name(timezone)
        weather_input_mode = "upload"
        if weather_file is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_file_required",
                    "message": "weather_file is required.",
                },
            )
        if not isinstance(weather_columns, dict):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_columns_missing",
                    "message": "weather_columns_json is required.",
                },
            )

        temp_model_norm = str(temp_model).strip().lower()
        temp_class_norm = temp_class.strip() if isinstance(temp_class, str) and temp_class.strip() else None
        job = self._insert_job_row(
            user_id=user_id,
            job_type="real_sky_batch",
            status="running",
            parameters={
                "session_id": int(session_id),
                "owner": str(actinia_owner),
                "weather_columns": dict(weather_columns or {}),
                "weather_input_mode": weather_input_mode,
                "timestamp_format": timestamp_format,
                "timezone": timezone_norm,
                "ray_num_cpus": int(ray_num_cpus) if ray_num_cpus is not None else None,
                "power_density_W_per_m2": float(power_density_W_per_m2),
                "output_mode": str(output_mode),
                "dc_ac_ratio": float(dc_ac_ratio),
                "eta_inv_nom": float(eta_inv_nom),
                "eta_inv_ref": float(eta_inv_ref),
                "gamma_pdc": float(gamma_pdc),
                "temp_model": temp_model_norm,
                "temp_class": temp_class_norm,
            },
        )

        try:
            # 1) resolve System2.2 + System2.3
            loc_22, mapset_22, suitable_areas_parquet_path = self.inputs.resolve_suitable_areas(
                user_id=user_id, session_id=session_id
            )
            loc_23, mapset_23, hot_root = self.inputs.resolve_area_clearsky_means_root(
                user_id=user_id, session_id=session_id
            )

            location = loc_22
            mapset = mapset_22

            if (loc_22 != loc_23) or (mapset_22 != mapset_23):
                logger.warning(
                    "Real-sky batch: mismatch between System2.2 and System2.3 context (using 2.2 as canonical)",
                    extra={
                        "user_id": user_id,
                        "session_id": session_id,
                        "loc_22": loc_22,
                        "mapset_22": mapset_22,
                        "loc_23": loc_23,
                        "mapset_23": mapset_23,
                    },
                )

            weather_host_path_str: Optional[str] = None
            stored_filename: Optional[str] = None
            weather_file_ext: Optional[str] = None

            # 2) resolve weather input
            weather_host_path_str, stored_filename, weather_file_ext = self.inputs.register_weather_upload(
                user_id=user_id,
                actinia_owner=actinia_owner,
                location=location,
                mapset=mapset,
                weather_file=weather_file,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
                timezone_norm=timezone_norm,
                weather_loader=self.weather.load_weather_table_for_batch,
                weather_allowed_exts=WEATHER_ALLOWED_EXTS,
                weather_allowed_formats_message=WEATHER_ALLOWED_FORMATS_MESSAGE,
            )

            # 3) load all suitable_area_ids
            try:
                df_ids = pd.read_parquet(suitable_areas_parquet_path, columns=["suitable_area_id"])
            except Exception as e:
                raise HTTPException(status_code=400, detail={"error": "suitable_areas_read_failed", "details": str(e)})

            if df_ids.empty:
                raise HTTPException(status_code=400, detail={"error": "no_suitable_areas"})

            suitable_area_ids = [int(x) for x in df_ids["suitable_area_id"].dropna().unique().tolist()]
            if not suitable_area_ids:
                raise HTTPException(status_code=400, detail={"error": "no_suitable_area_ids"})

            # 4) output root (partitioned)
            out_root = os.path.join(
                settings.FILE_STORAGE_ROOT,
                "real_sky_results",
                location,
                mapset,
            )
            os.makedirs(out_root, exist_ok=True)

            # 5) run batch simulation loop + write per-area parquet files
            summary = self.engine.run_batch_core(
                suitable_areas_parquet_path=suitable_areas_parquet_path,
                hot_root=hot_root,
                location=location,
                mapset=mapset,
                suitable_area_ids=suitable_area_ids,
                timestamps_real=None,
                weather_host_path=weather_host_path_str,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
                timezone=timezone_norm,
                out_root=out_root,
                ray_num_cpus=ray_num_cpus,
                artifacts=self.artifacts,

                # ---- Step 7 params propagated to shared simulator ----
                power_density_W_per_m2=float(power_density_W_per_m2),
                output_mode=str(output_mode),
                dc_ac_ratio=float(dc_ac_ratio),
                eta_inv_nom=float(eta_inv_nom),
                eta_inv_ref=float(eta_inv_ref),
                gamma_pdc=float(gamma_pdc),
                temp_model=temp_model_norm,
                temp_class=temp_class_norm,
            )

            params = dict(job.parameters or {})
            params.update(
                {
                    "location": location,
                    "mapset": mapset,
                    "suitable_areas_parquet_path": suitable_areas_parquet_path,
                    "hot_root": hot_root,
                    "weather_input_mode": weather_input_mode,
                    "weather_host_path": weather_host_path_str,
                    "weather_filename": stored_filename,
                    "weather_file_type": weather_file_ext,
                    "timestamp_format": timestamp_format,
                    "timezone": timezone_norm,
                    "out_root": summary.get("out_root") or out_root,
                    "suitable_areas_count": summary.get("suitable_areas_count"),
                    "timesteps_count": summary.get("timesteps_count"),
                    "result_manifest": summary.get("result_manifest", []),
                }
            )
            job.status = "finished"
            job.error_message = None
            job.parameters = params
            self.result_store.persist_result_manifest(
                db=self.db,
                job_id=int(job.id),
                user_id=user_id,
                manifest=params.get("result_manifest", []),
            )
            self.db.commit()

            # 6) response style (+ echo sizing/mode)
            return {
                "status": "finished",
                "message": "Real-sky batch simulation completed successfully.",
                "job_id": int(job.id),
                "location": location,
                "mapset": mapset,
                "session_id": int(session_id),
                "mode": "batch_rest",
                "suitable_areas_parquet_path": suitable_areas_parquet_path,
                "hot_root": hot_root,
                "weather_input_mode": weather_input_mode,
                "weather_host_path": weather_host_path_str,
                "timestamp_format": timestamp_format,
                "timezone": timezone_norm,
                "out_root": summary.get("out_root") or out_root,
                "suitable_areas_count": summary.get("suitable_areas_count"),
                "timesteps_count": summary.get("timesteps_count"),
                # Step 7 echo
                "power_density_W_per_m2": float(power_density_W_per_m2),
                "output_mode": str(output_mode),
                "dc_ac_ratio": float(dc_ac_ratio) if str(output_mode).lower() == "dc_ac" else None,
                "eta_inv_nom": float(eta_inv_nom) if str(output_mode).lower() == "dc_ac" else None,
                "eta_inv_ref": float(eta_inv_ref) if str(output_mode).lower() == "dc_ac" else None,
                "gamma_pdc": float(gamma_pdc),
                # Step 8 echo
                "temp_model": temp_model_norm,
                "temp_class": temp_class_norm,
                "result_manifest": summary.get("result_manifest", []),
            }
        except Exception as e:
            self._mark_job_failed(job_id=int(job.id), error=e)
            raise
