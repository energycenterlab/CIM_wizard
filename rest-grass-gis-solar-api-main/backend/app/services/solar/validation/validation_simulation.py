from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import pvlib
from fastapi import HTTPException

from backend.app.services.solar.validation.irradiance_models import (
    MODEL_NAMES,
    build_triplets,
    compute_clearsky_threshold,
    compute_irradiance_models,
)
from backend.app.services.solar.validation.pv_chain import simulate_ac_power_kw
from backend.app.services.solar.validation.weather_upload import (
    ValidationWeatherUploadService,
)

logger = logging.getLogger(__name__)


class ValidationSimulationService:
    """Step 8: irradiance models (closure + decomposition) + PV chain for all 5 triplets."""

    def run(
        self,
        *,
        weather_context: Dict[str, Any],
        host_dir: str,
        latitude: float,
        longitude: float,
        altitude: float,
        tilt_deg: float,
        azimuth_deg: float,
        pdc0_w: float,
        gamma_pdc: float,
        pac0_w: float,
        eta_inv: float,
        temp_model: str,
        temp_class: Optional[str],
        clearsky_model: str,
        elevation_min_deg: float,
    ) -> Dict[str, Any]:
        weather_host_path = weather_context["weather_host_path"]
        column_map = weather_context["column_map"]
        timezone_name = weather_context["timezone"]
        timestamp_format = weather_context.get("timestamp_format")

        if not os.path.isfile(weather_host_path):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_file_missing",
                    "message": (
                        "Weather file from Step 7 was not found. "
                        "Please re-run Step 7."
                    ),
                    "path": weather_host_path,
                },
            )

        df = self._load_weather(
            weather_host_path,
            column_map=column_map,
            timezone_name=timezone_name,
            timestamp_format=timestamp_format,
        )

        ghi_col = column_map["ghi_col"]
        dni_col = column_map["dni_col"]
        dhi_col = column_map["dhi_col"]
        temp_air_col = column_map["temp_air_col"]
        wind_speed_col = column_map["wind_speed_col"]
        measured_col = column_map.get("measured_pv_col")

        site = pvlib.location.Location(
            latitude=float(latitude),
            longitude=float(longitude),
            tz="UTC",
            altitude=float(altitude),
        )

        df_threshold = compute_clearsky_threshold(
            df=df,
            site=site,
            ghi_col=ghi_col,
            dni_col=dni_col,
            dhi_col=dhi_col,
            clearsky_model=clearsky_model,
            elevation_min_deg=elevation_min_deg,
        )

        df_models = compute_irradiance_models(
            df=df_threshold,
            site=site,
            ghi_col=ghi_col,
            dni_col=dni_col,
            dhi_col=dhi_col,
            clearsky_model=clearsky_model,
        )

        idx = df_models.index
        sun = site.get_solarposition(idx)
        dni_extra = pvlib.irradiance.get_extra_radiation(idx)

        temp_air = pd.to_numeric(
            df_models[temp_air_col],
            errors="coerce",
        )
        wind = pd.to_numeric(
            df_models[wind_speed_col],
            errors="coerce",
        )

        triplets = build_triplets(
            ghi_col=ghi_col,
            dni_col=dni_col,
            dhi_col=dhi_col,
        )

        result = pd.DataFrame(index=idx)

        for model_name in MODEL_NAMES:
            gcol, ncol, hcol = triplets[model_name]

            missing = [
                column
                for column in (gcol, ncol, hcol)
                if column not in df_models.columns
            ]

            if missing:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "irradiance_columns_missing",
                        "message": (
                            f"Model {model_name} is missing "
                            f"computed column(s) {missing}."
                        ),
                    },
                )

            ghi = pd.to_numeric(
                df_models[gcol],
                errors="coerce",
            )
            dni = pd.to_numeric(
                df_models[ncol],
                errors="coerce",
            )
            dhi = pd.to_numeric(
                df_models[hcol],
                errors="coerce",
            )

            ac_kw = simulate_ac_power_kw(
                ghi=ghi,
                dni=dni,
                dhi=dhi,
                sun=sun,
                temp_air=temp_air,
                wind=wind,
                dni_extra=dni_extra,
                tilt_deg=tilt_deg,
                azimuth_deg=azimuth_deg,
                pdc0_w=pdc0_w,
                gamma_pdc=gamma_pdc,
                pac0_w=pac0_w,
                eta_inv=eta_inv,
                temp_model=temp_model,
                temp_class=temp_class,
            )

            result[f"AC_{model_name}_kW"] = ac_kw.round(3).values

        if measured_col:
            result["measured_kW"] = pd.to_numeric(
                df_models[measured_col],
                errors="coerce",
            ).values

        os.makedirs(host_dir, exist_ok=True)

        result_parquet_path = os.path.join(
            host_dir,
            "validation_simulation.parquet",
        )

        result.reset_index(
            names="timestamp_utc"
        ).to_parquet(
            result_parquet_path,
            index=False,
        )

        error_metrics = self._compute_error_metrics(
            result,
            measured_col_present=bool(measured_col),
        )

        ac_columns = [
            column
            for column in result.columns
            if column.startswith("AC_")
        ]

        peak_kw = float(result[ac_columns].max().max())

        return {
            "result_parquet_path": result_parquet_path,
            "models": list(MODEL_NAMES),
            "measured_col": measured_col,
            "row_count": int(len(result)),
            "peak_kw": round(peak_kw, 3),
            "error_metrics": error_metrics,
            "site": {
                "latitude": latitude,
                "longitude": longitude,
                "altitude": altitude,
                "tilt_deg": tilt_deg,
                "azimuth_deg": azimuth_deg,
                "pdc0_w": pdc0_w,
                "gamma_pdc": gamma_pdc,
                "pac0_w": pac0_w,
                "eta_inv": eta_inv,
                "temp_model": temp_model,
                "temp_class": temp_class,
                "clearsky_model": clearsky_model,
                "elevation_min_deg": elevation_min_deg,
            },
        }

    @staticmethod
    def _load_weather(
        weather_host_path: str,
        *,
        column_map: Dict[str, str],
        timezone_name: str,
        timestamp_format: Optional[str],
    ) -> pd.DataFrame:
        ext = os.path.splitext(weather_host_path)[1].lower()

        try:
            if ext == ".xlsx":
                df = pd.read_excel(weather_host_path)
            else:
                df = pd.read_csv(weather_host_path)

        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "weather_file_read_failed",
                    "details": str(exc),
                },
            ) from exc

        time_col = column_map["time_col"]

        idx = ValidationWeatherUploadService._parse_timestamps(
            df[time_col],
            timezone_name=timezone_name,
            timestamp_format=timestamp_format,
        )

        return df.set_index(idx).sort_index()

    @staticmethod
    def _compute_error_metrics(
        result: pd.DataFrame,
        *,
        measured_col_present: bool,
    ) -> List[Dict[str, Any]]:
        if (
            not measured_col_present
            or "measured_kW" not in result.columns
        ):
            return []

        meas = pd.to_numeric(
            result["measured_kW"],
            errors="coerce",
        )

        metrics: List[Dict[str, Any]] = []

        for model_name in MODEL_NAMES:
            col = f"AC_{model_name}_kW"

            if col not in result.columns:
                continue

            pred = pd.to_numeric(
                result[col],
                errors="coerce",
            )

            mask = meas.notna() & pred.notna()

            if mask.sum() == 0:
                continue

            err = (
                pred[mask].to_numpy()
                - meas[mask].to_numpy()
            )

            metrics.append(
                {
                    "model": model_name,
                    "rmse_kw": round(
                        float(np.sqrt((err**2).mean())),
                        3,
                    ),
                    "mae_kw": round(
                        float(np.abs(err).mean()),
                        3,
                    ),
                    "bias_kw": round(
                        float(err.mean()),
                        3,
                    ),
                }
            )

        return metrics
    