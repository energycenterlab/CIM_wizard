from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import os
import pandas as pd
from fastapi import HTTPException
from timezonefinder import TimezoneFinder

from backend.app.config import settings
from backend.app.core.pv_simulator import load_epw_weather
from backend.app.core.weather_query_point import WeatherQueryPointError, WeatherQueryPointResolver
from backend.app.core.weather_resampling import WeatherResamplingError, WeatherResamplingService
from backend.app.services.solar.weather.openmeteo_weather import OpenMeteoWeatherError, OpenMeteoWeatherService
from backend.app.services.solar.weather.real_sky_batch_weather_csv import RealSkyBatchWeatherCsvParser

import logging


class RealSkyBatchWeatherSources:
    def __init__(
        self,
        *,
        csv_parser: RealSkyBatchWeatherCsvParser,
        timezone_finder: TimezoneFinder,
        validate_timezone_name: Callable[[str], str],
        canon_required: Sequence[str],
        weather_required_keys: Sequence[str],
        open_meteo_target_freq: str,
        weather_allowed_formats_message: str,
        logger: Optional[logging.Logger] = None,
        query_point_resolver: Optional[WeatherQueryPointResolver] = None,
        resampling_service: Optional[WeatherResamplingService] = None,
    ) -> None:
        self._csv_parser = csv_parser
        self._tz_finder = timezone_finder
        self._validate_timezone_name = validate_timezone_name
        self._canon_required = list(canon_required)
        self._weather_required_keys = list(weather_required_keys)
        self._open_meteo_target_freq = str(open_meteo_target_freq)
        self._weather_allowed_formats_message = str(weather_allowed_formats_message)
        self._logger = logger or logging.getLogger(__name__)
        self._query_point_resolver = query_point_resolver or WeatherQueryPointResolver()
        self._resampling_service = resampling_service or WeatherResamplingService()

    def build_open_meteo_weather_table(
        self,
        *,
        suitable_areas_parquet_path: str,
        start_date: str,
        end_date: str,
        timezone: str,
        latitude: Optional[float],
        longitude: Optional[float],
        weather_service: Optional[OpenMeteoWeatherService] = None,
    ) -> Tuple[pd.DataFrame, Dict[str, str], Dict[str, Any]]:
        tz_name = self._validate_timezone_name(timezone)
        try:
            query = self._query_point_resolver.resolve(
                suitable_areas_parquet_path=suitable_areas_parquet_path,
                user_latitude=latitude,
                user_longitude=longitude,
            )
        except WeatherQueryPointError as exc:
            raise HTTPException(status_code=400, detail=exc.detail) from exc

        service = weather_service or OpenMeteoWeatherService()
        try:
            raw_df = service.run(
                latitude=float(query["lat"]),
                longitude=float(query["lon"]),
                start_date=str(start_date),
                end_date=str(end_date),
                timezone=tz_name,
            )
        except OpenMeteoWeatherError as exc:
            raise HTTPException(status_code=400, detail=exc.detail) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "open_meteo_fetch_failed",
                    "message": "Failed to fetch Open-Meteo weather data.",
                    "details": str(exc),
                },
            ) from exc

        required_raw = ["timestamp", "dni", "dhi", "temp_air", "wind_speed"]
        missing_raw = [c for c in required_raw if c not in raw_df.columns]
        if missing_raw:
            if "dni" in missing_raw or "dhi" in missing_raw:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "open_meteo_missing_fields",
                        "message": "Open-Meteo response is missing required radiation fields (dni/dhi).",
                        "missing_columns": missing_raw,
                    },
                )
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "open_meteo_fetch_failed",
                    "message": "Open-Meteo response is missing required weather fields.",
                    "missing_columns": missing_raw,
                },
            )

        col_map: Dict[str, str] = {
            "dni": "dni",
            "dhi": "dhi",
            "temp_air": "temp_air",
            "wind_speed": "wind_speed",
        }
        if "ghi" in raw_df.columns:
            col_map["ghi"] = "ghi"

        variable_policy = self._build_variable_policy(col_map)
        try:
            df_resampled = self._resampling_service.resample(
                raw_df,
                time_col="timestamp",
                target_freq="15min",
                interpolation_method="linear",
                fill_method="interpolate_then_fill",
                tz_policy="utc",
                timestamp_format=None,
                timezone=tz_name,
                variable_policy=variable_policy,
            )
        except WeatherResamplingError as exc:
            raise HTTPException(status_code=400, detail=exc.detail) from exc

        required_resampled = [col_map[k] for k in self._canon_required]
        missing_resampled = [c for c in required_resampled if c not in df_resampled.columns]
        if missing_resampled:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "open_meteo_missing_fields",
                    "message": "Open-Meteo weather is missing required fields after resampling.",
                    "missing_columns": missing_resampled,
                },
            )

        query_meta = {
            "weather_query_lat": float(query["lat"]),
            "weather_query_lon": float(query["lon"]),
            "weather_query_source": str(query["source"]),
        }
        return df_resampled.sort_index(), col_map, query_meta

    def resolve_weather_parquet_input_path(self, weather_parquet_path: str) -> str:
        raw = str(weather_parquet_path or "").strip()
        if not raw:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_parquet_path_missing",
                    "message": "weather_parquet_path is empty.",
                },
            )

        path_obj = Path(raw)
        if path_obj.is_absolute():
            resolved = path_obj
        else:
            storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
            if not storage_root:
                raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})
            resolved = Path(storage_root) / path_obj

        resolved_str = str(resolved)
        if not os.path.isfile(resolved_str):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_parquet_not_found",
                    "message": "weather_parquet_path does not exist on disk.",
                    "weather_parquet_path": resolved_str,
                },
            )
        return resolved_str

    def load_weather_table_from_parquet_artifact(
        self,
        *,
        weather_parquet_path: str,
        timezone: str,
    ) -> Tuple[pd.DataFrame, Dict[str, str]]:
        try:
            df = pd.read_parquet(weather_parquet_path)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_parquet_read_failed",
                    "message": "Could not read weather parquet artifact.",
                    "weather_parquet_path": weather_parquet_path,
                    "details": str(exc),
                },
            ) from exc

        required = ["timestamp", "dni", "dhi", "temp_air", "wind_speed"]
        missing = [c for c in required if c not in df.columns]
        if missing:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_schema_error",
                    "message": "Weather parquet artifact is missing required columns.",
                    "missing_columns": missing,
                    "weather_parquet_path": weather_parquet_path,
                },
            )

        col_map: Dict[str, str] = {
            "dni": "dni",
            "dhi": "dhi",
            "temp_air": "temp_air",
            "wind_speed": "wind_speed",
        }
        if "ghi" in df.columns:
            col_map["ghi"] = "ghi"

        variable_policy = self._build_variable_policy(col_map)
        try:
            df_resampled = self._resampling_service.resample(
                df,
                time_col="timestamp",
                target_freq=self._open_meteo_target_freq,
                interpolation_method="linear",
                fill_method="interpolate_then_fill",
                tz_policy="utc",
                timestamp_format=None,
                timezone=timezone,
                variable_policy=variable_policy,
            )
        except WeatherResamplingError as exc:
            raise HTTPException(status_code=400, detail=exc.detail) from exc

        required_resampled = [col_map[k] for k in self._canon_required]
        missing_resampled = [c for c in required_resampled if c not in df_resampled.columns]
        if missing_resampled:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_schema_error",
                    "message": "Weather parquet artifact is missing required columns after resampling.",
                    "missing_columns": missing_resampled,
                    "weather_parquet_path": weather_parquet_path,
                },
            )

        return df_resampled.sort_index(), col_map

    def read_weather_epw(
        self,
        path: str,
        weather_columns: Dict[str, str],
        *,
        time_zone: Optional[str] = None,
    ) -> pd.DataFrame:
        self._logger.info("Parsing EPW weather file: %s", path)
        try:
            df_epw, meta = load_epw_weather(path)
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "epw_read_failed",
                    "message": "Could not parse EPW weather file.",
                    "path": path,
                    "details": str(e),
                },
            )

        tz_name = self._resolve_epw_timezone(epw_meta=meta or {}, time_zone=time_zone, path=path)

        local_naive = pd.DatetimeIndex(df_epw.index).tz_localize(None)
        try:
            local_ts = local_naive.tz_localize(tz_name, ambiguous="infer", nonexistent="shift_forward")
        except Exception as e:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "epw_timezone_conversion_failed",
                    "message": "Failed to apply EPW timezone conversion.",
                    "timezone": tz_name,
                    "details": str(e),
                },
            )

        ts_utc = local_ts.tz_convert("UTC")
        self._logger.info("Applied EPW timezone conversion using timezone '%s' for %s", tz_name, path)

        time_col_real = str(weather_columns.get("time_col_real") or "").strip()
        if not time_col_real:
            raise HTTPException(
                status_code=400,
                detail={"error": "weather_time_mapping_missing", "message": "time_col_real is required for EPW input."},
            )

        df = df_epw.reset_index(drop=True).copy()
        df[time_col_real] = ts_utc
        return df

    def read_weather_csv(
        self,
        path: str,
        weather_columns: Dict[str, str],
        usecols: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        expected_cols = {
            "time_col_real": weather_columns.get("time_col_real"),
            "dni": weather_columns.get("dni"),
            "dhi": weather_columns.get("dhi"),
            "temp_air": weather_columns.get("temp_air"),
            "wind_speed": weather_columns.get("wind_speed"),
            "ghi": weather_columns.get("ghi"),
        }
        expected_tokens = sorted(
            {
                self._csv_parser.normalize_header_token(v)
                for v in expected_cols.values()
                if isinstance(v, str) and v.strip()
            }
        )

        try:
            skiprows, delimiter = self._csv_parser.detect_csv_header_row_and_delimiter(path, expected_cols)
        except ValueError:
            lines, _ = self._csv_parser.read_text_lines_with_fallback(path)
            sample_lines = [f"{i + 1}: {ln.rstrip()}" for i, ln in enumerate(lines[:30])]
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_csv_header_not_found",
                    "message": "Could not detect weather CSV header row from weather_columns_json mapping.",
                    "expected_column_tokens": expected_tokens,
                    "sample_first_lines": sample_lines,
                    "hint": "Verify weather_columns_json values (especially time_col_real, dni, dhi, temp_air, wind_speed, optional ghi) match the CSV header exactly.",
                },
            )

        encoding = "utf-8"
        try:
            df = pd.read_csv(path, skiprows=skiprows, sep=delimiter, engine="python", encoding=encoding)
        except UnicodeDecodeError:
            encoding = "latin-1"
            self._logger.info("weather CSV read fallback to latin-1 for %s", path)
            df = pd.read_csv(path, skiprows=skiprows, sep=delimiter, engine="python", encoding=encoding)

        df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]

        if usecols is not None:
            requested_cols = [str(c).strip() for c in usecols]
            missing_usecols = [c for c in requested_cols if c not in df.columns]
            if missing_usecols:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "weather_schema_error",
                        "missing_columns": missing_usecols,
                        "available_columns": df.columns.tolist(),
                    },
                )
            df = df.loc[:, requested_cols]

        return df

    def load_weather_dataframe(
        self,
        weather_host_path: str,
        weather_columns: Dict[str, str],
        file_ext: Optional[str] = None,
        *,
        time_zone: Optional[str] = None,
        time_format: Optional[str] = None,
        usecols: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        del time_format

        if not os.path.isfile(weather_host_path):
            raise HTTPException(status_code=400, detail={"error": "weather_file_not_found", "path": weather_host_path})

        time_col_real, col_map = self._validate_weather_columns_mapping(weather_columns)

        ext = self._normalize_weather_file_ext(weather_host_path, file_ext=file_ext)
        if ext == ".csv":
            df = self.read_weather_csv(weather_host_path, weather_columns)
        elif ext in {".parquet", ".pq"}:
            df = pd.read_parquet(weather_host_path)
        elif ext == ".epw":
            resolved_tz = time_zone if time_zone else self._weather_timezone_from_mapping(weather_columns)
            df = self.read_weather_epw(weather_host_path, weather_columns, time_zone=resolved_tz)
        else:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_weather_format",
                    "path": weather_host_path,
                    "message": f"Weather file must be {self._weather_allowed_formats_message}.",
                },
            )

        expected_cols = [time_col_real] + list(col_map.values())
        missing_cols = [c for c in expected_cols if c not in df.columns]
        if missing_cols:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_schema_error",
                    "missing_columns": missing_cols,
                    "expected_columns": expected_cols,
                    "available_columns": df.columns.tolist(),
                },
            )

        if usecols is not None:
            requested_cols = [str(c).strip() for c in usecols]
            missing_usecols = [c for c in requested_cols if c not in df.columns]
            if missing_usecols:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "weather_schema_error",
                        "missing_columns": missing_usecols,
                        "available_columns": df.columns.tolist(),
                    },
                )
            df = df.loc[:, requested_cols]

        return df

    def _resolve_epw_timezone(self, *, epw_meta: Dict[str, Any], time_zone: Optional[str], path: str) -> str:
        inferred_tz = self._infer_epw_timezone_from_meta(epw_meta)
        explicit_tz = str(time_zone or "").strip() or None

        if explicit_tz:
            tz_name = self._validate_timezone_name(explicit_tz)
            if not inferred_tz:
                self._logger.warning(
                    "Could not infer EPW timezone from lat/lon; using explicit timezone '%s' for %s",
                    tz_name,
                    path,
                )
            return tz_name

        if not inferred_tz:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "epw_timezone_required",
                    "message": "Could not infer EPW timezone from latitude/longitude. Provide timezone as an IANA name (for example 'UTC').",
                    "path": path,
                },
            )

        return self._validate_timezone_name(inferred_tz)

    def _infer_epw_timezone_from_meta(self, meta: Dict[str, Any]) -> Optional[str]:
        try:
            lat = float(meta.get("latitude"))
            lon = float(meta.get("longitude"))
        except Exception:
            return None

        tz_name = self._tz_finder.timezone_at(lat=lat, lng=lon)
        if tz_name:
            return tz_name
        return self._tz_finder.certain_timezone_at(lat=lat, lng=lon)

    @staticmethod
    def _normalize_weather_file_ext(weather_host_path: str, file_ext: Optional[str] = None) -> str:
        if file_ext is not None and str(file_ext).strip():
            ext = str(file_ext).strip().lower()
            if not ext.startswith("."):
                ext = f".{ext}"
            return ext
        return os.path.splitext(str(weather_host_path).lower())[1]

    def _validate_weather_columns_mapping(self, weather_columns: Dict[str, str]) -> Tuple[str, Dict[str, str]]:
        missing = [k for k in self._weather_required_keys if not weather_columns.get(k)]
        if missing:
            raise HTTPException(status_code=400, detail={"error": "weather_columns_missing", "missing_keys": missing})

        time_col_real = str(weather_columns["time_col_real"]).strip()
        if not time_col_real:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_time_mapping_missing",
                    "message": "time_col_real is required.",
                },
            )

        col_map = {k: str(weather_columns[k]).strip() for k in self._canon_required}
        ghi_col = weather_columns.get("ghi")
        if isinstance(ghi_col, str) and ghi_col.strip():
            col_map["ghi"] = ghi_col.strip()

        return time_col_real, col_map

    @staticmethod
    def _weather_timezone_from_mapping(weather_columns: Dict[str, str]) -> Optional[str]:
        for key in ("time_zone", "timezone", "tz"):
            val = weather_columns.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    @staticmethod
    def _weather_interpolation_method_from_mapping(weather_columns: Dict[str, Any]) -> str:
        for key in ("interpolation_method", "weather_interpolation_method"):
            val = weather_columns.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
        return "linear"

    @staticmethod
    def _weather_fill_method_from_mapping(weather_columns: Dict[str, Any]) -> str:
        for key in ("fill_method", "weather_fill_method"):
            val = weather_columns.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip().lower()
        return "interpolate_then_fill"

    @staticmethod
    def _clip_irradiance_nonnegative(
        df: pd.DataFrame,
        *,
        cols: Tuple[str, ...] = ("dni", "dhi", "ghi"),
    ) -> pd.DataFrame:
        clip_cols = [c for c in cols if c in df.columns]
        if not clip_cols:
            return df
        for col in clip_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce").clip(lower=0.0)
        return df

    def _build_variable_policy(self, col_map: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
        variable_policy: Dict[str, Dict[str, Any]] = {}
        for canon, col_name in col_map.items():
            variable_policy[col_name] = {
                "agg": "mean",
                "interpolate": True,
                "required": canon != "ghi",
            }
        return variable_policy
