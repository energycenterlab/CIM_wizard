from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import pandas as pd
from fastapi import HTTPException
from timezonefinder import TimezoneFinder

from backend.app.core.weather_resampling import WeatherResamplingError, WeatherResamplingService
from backend.app.services.solar.weather.openmeteo_weather import OpenMeteoWeatherService
from backend.app.services.solar.weather.real_sky_batch_weather_csv import RealSkyBatchWeatherCsvParser
from backend.app.services.solar.weather.real_sky_batch_weather_sources import RealSkyBatchWeatherSources

import logging

logger = logging.getLogger(__name__)

# Weather input
CANON_REQUIRED = ["dni", "dhi", "temp_air", "wind_speed"]
BATCH_WRITE_TARGET_ROWS = 200_000
BATCH_WRITE_MAX_STEPS = 8
WEATHER_REQUIRED_KEYS = ["time_col_real", "dni", "dhi", "temp_air", "wind_speed"]
WEATHER_ALLOWED_EXTS = {".csv", ".parquet", ".pq", ".epw"}
WEATHER_ALLOWED_FORMATS_MESSAGE = "csv (.csv), parquet (.parquet or .pq), or epw (.epw)"
OPEN_METEO_TARGET_FREQ = "15min"
_TZ_FINDER = TimezoneFinder()


class RealSkyBatchWeatherService:
    def __init__(
        self,
        *,
        timezone_finder: Optional[TimezoneFinder] = None,
        csv_parser: Optional[RealSkyBatchWeatherCsvParser] = None,
    ) -> None:
        self._tz_finder = timezone_finder or _TZ_FINDER
        self._csv_parser = csv_parser or RealSkyBatchWeatherCsvParser(logger=logger)
        self._resampling_service = WeatherResamplingService()
        self._sources = RealSkyBatchWeatherSources(
            csv_parser=self._csv_parser,
            timezone_finder=self._tz_finder,
            validate_timezone_name=self.validate_timezone_name,
            canon_required=CANON_REQUIRED,
            weather_required_keys=WEATHER_REQUIRED_KEYS,
            open_meteo_target_freq=OPEN_METEO_TARGET_FREQ,
            weather_allowed_formats_message=WEATHER_ALLOWED_FORMATS_MESSAGE,
            logger=logger,
        )

    # Public weather-preparation API
    def validate_timezone_name(self, time_zone: str) -> str:
        tz_name = str(time_zone or "").strip()
        if not tz_name:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timezone",
                    "message": "Invalid timezone. Use IANA names like 'UTC' or 'Europe/Rome'.",
                },
            )
        try:
            ZoneInfo(tz_name)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timezone",
                    "message": "Invalid timezone. Use IANA names like 'UTC' or 'Europe/Rome'.",
                    "timezone": tz_name,
                },
            )
        return tz_name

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
        return self._sources.build_open_meteo_weather_table(
            suitable_areas_parquet_path=suitable_areas_parquet_path,
            start_date=start_date,
            end_date=end_date,
            timezone=timezone,
            latitude=latitude,
            longitude=longitude,
            weather_service=weather_service,
        )

    def resolve_weather_parquet_input_path(self, weather_parquet_path: str) -> str:
        return self._sources.resolve_weather_parquet_input_path(weather_parquet_path)

    def load_weather_table_from_parquet_artifact(
        self,
        *,
        weather_parquet_path: str,
        timezone: str,
    ) -> Tuple[pd.DataFrame, Dict[str, str]]:
        return self._sources.load_weather_table_from_parquet_artifact(
            weather_parquet_path=weather_parquet_path,
            timezone=timezone,
        )

    def read_weather_epw(
        self,
        path: str,
        weather_columns: Dict[str, str],
        *,
        time_zone: Optional[str] = None,
    ) -> pd.DataFrame:
        return self._sources.read_weather_epw(path, weather_columns, time_zone=time_zone)

    def read_weather_csv(
        self,
        path: str,
        weather_columns: Dict[str, str],
        usecols: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        return self._sources.read_weather_csv(path, weather_columns, usecols=usecols)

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
        return self._sources.load_weather_dataframe(
            weather_host_path,
            weather_columns,
            file_ext=file_ext,
            time_zone=time_zone,
            time_format=time_format,
            usecols=usecols,
        )

    def load_weather_table_for_batch(
        self,
        *,
        weather_host_path: str,
        weather_columns: Dict[str, str],
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
    ) -> Tuple[pd.DataFrame, str, Dict[str, str]]:
        """
        Load weather file once for batch runs and resample to a 15-minute UTC grid.

        Returns:
          (df_weather_indexed_by_utc, time_col_real, col_map)
        """
        time_col_real, col_map = self._sources._validate_weather_columns_mapping(weather_columns)
        weather_tz = str(timezone or "").strip() or self._sources._weather_timezone_from_mapping(weather_columns) or "UTC"
        df = self.load_weather_dataframe(
            weather_host_path=weather_host_path,
            weather_columns=weather_columns,
            time_zone=weather_tz,
            usecols=[time_col_real] + list(col_map.values()),
        )
        weather_ext = self._sources._normalize_weather_file_ext(weather_host_path)
        if weather_ext == ".csv":
            df = self._csv_parser.trim_csv_non_data_rows_for_timestamp_format(
                df=df,
                time_col_real=time_col_real,
                timestamp_format=timestamp_format,
            )

        variable_policy = self._sources._build_variable_policy(col_map)
        interpolation_method = self._sources._weather_interpolation_method_from_mapping(weather_columns)
        fill_method = self._sources._weather_fill_method_from_mapping(weather_columns)

        try:
            df_resampled = self._resampling_service.resample(
                df,
                time_col=time_col_real,
                target_freq="15min",
                interpolation_method=interpolation_method,
                fill_method=fill_method,
                tz_policy="utc",
                timestamp_format=timestamp_format,
                timezone=weather_tz,
                variable_policy=variable_policy,
            )
        except WeatherResamplingError as exc:
            raise HTTPException(status_code=400, detail=exc.detail) from exc

        irradiance_cols = tuple(col_map[k] for k in ("dni", "dhi", "ghi") if k in col_map)
        df_resampled = self._sources._clip_irradiance_nonnegative(df_resampled, cols=irradiance_cols)

        return df_resampled.sort_index(), time_col_real, col_map

    def weather_row_for_ts(
        self,
        *,
        df_weather: pd.DataFrame,
        ts_utc: pd.Timestamp,
        col_map: Dict[str, str],
    ) -> Dict[str, Any]:
        """
        Fast lookup for batch.
        """
        if ts_utc.tzinfo is None:
            raise HTTPException(
                status_code=400,
                detail={"error": "timestamp_not_utc_aware", "message": "ts_utc must be UTC-aware."},
            )

        ts_utc = ts_utc.tz_convert("UTC")

        if ts_utc not in df_weather.index:
            raise HTTPException(
                status_code=400,
                detail={"error": "weather_value_not_found", "timestamp_real_tried": str(ts_utc)},
            )

        row = df_weather.loc[ts_utc]

        out = {canon: float(row[col_map[canon]]) for canon in CANON_REQUIRED}
        if "ghi" in col_map and pd.notna(row.get(col_map["ghi"])):
            out["ghi"] = float(row[col_map["ghi"]])

        if out["dni"] < 0:
            out["dni"] = 0.0
        if out["dhi"] < 0:
            out["dhi"] = 0.0
        if out["wind_speed"] < 0:
            raise HTTPException(status_code=400, detail={"error": "invalid_wind_speed", "value": out["wind_speed"]})

        out["_weather_source"] = "file"
        out["_matched_by"] = "timestamp_real_utc"
        return out

    def build_timestamps_from_weather(
        self,
        *,
        weather_host_path: str,
        weather_columns: Dict[str, str],
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
    ) -> List[datetime]:
        """
        Build the list of real timestamps from a weather dataset.

        Policy:
          - Timeline is taken from weather data AFTER 15-minute resampling
          - All timestamps are parsed as UTC (timezone-aware)
          - Sorted deterministically
        """
        df_weather, _, _ = self.load_weather_table_for_batch(
            weather_host_path=weather_host_path,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
            timezone=timezone,
        )
        return self.timestamps_from_weather_index(df_weather)

    def timestamps_from_weather_index(self, df_weather: pd.DataFrame) -> List[datetime]:
        if df_weather.empty:
            return []
        return [pd.Timestamp(t).to_pydatetime() for t in df_weather.index.drop_duplicates().sort_values()]

    def normalize_requested_timestamps_utc(
        self,
        timestamps_real: List[datetime],
    ) -> pd.DatetimeIndex:
        ts_list: List[pd.Timestamp] = []
        for t in timestamps_real:
            ts = pd.Timestamp(t)
            if ts.tzinfo is None:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "timestamp_not_utc_aware", "message": "timestamps_real must be UTC-aware datetimes."},
                )
            ts_list.append(ts.tz_convert("UTC"))
        if not ts_list:
            return pd.DatetimeIndex([])
        return pd.DatetimeIndex(ts_list).drop_duplicates().sort_values()

    def align_weather_to_timestamps(
        self,
        *,
        df_weather: pd.DataFrame,
        target_index_utc: pd.DatetimeIndex,
        col_map: Dict[str, str],
    ) -> pd.DataFrame:
        if target_index_utc.empty:
            return df_weather

        missing = target_index_utc.difference(df_weather.index)
        if missing.empty:
            return df_weather.loc[target_index_utc]

        non_15m = [
            ts.isoformat()
            for ts in target_index_utc
            if (int(ts.minute) % 15) != 0 or int(ts.second) != 0 or int(ts.microsecond) != 0
        ][:8]
        if non_15m:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "timestamps_not_15min_aligned",
                    "message": "Requested timestamps_real must align to a 15-minute grid.",
                    "examples": non_15m,
                },
            )

        value_cols = list(col_map.values())
        union_index = df_weather.index.union(target_index_utc).sort_values()
        aligned = df_weather.loc[:, value_cols].reindex(union_index)
        aligned[value_cols] = aligned[value_cols].interpolate(method="time", limit_direction="both")
        aligned[value_cols] = aligned[value_cols].ffill().bfill()
        aligned = aligned.loc[target_index_utc]
        irradiance_cols = tuple(col_map[k] for k in ("dni", "dhi", "ghi") if k in col_map)
        aligned = self._sources._clip_irradiance_nonnegative(aligned, cols=irradiance_cols)

        required_cols = [col_map[k] for k in CANON_REQUIRED]
        bad_cols = [c for c in required_cols if aligned[c].isna().any()]
        if bad_cols:
            examples: Dict[str, List[str]] = {}
            for col in bad_cols:
                examples[col] = aligned.index[aligned[col].isna()].astype(str).tolist()[:8]
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_alignment_missing_values",
                    "message": "Weather values contain NaNs after alignment to requested timestamps.",
                    "missing_columns": bad_cols,
                    "missing_examples": examples,
                },
            )

        logger.info(
            "Aligned resampled weather to requested timeline: steps=%s missing_before_alignment=%s",
            len(target_index_utc),
            len(missing),
        )
        return aligned
