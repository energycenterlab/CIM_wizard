from __future__ import annotations

from datetime import datetime
from typing import Any, Dict
import logging

import pandas as pd


logger = logging.getLogger(__name__)


class OpenMeteoWeatherError(ValueError):
    def __init__(self, detail: Dict[str, Any]) -> None:
        super().__init__(str(detail.get("message") or detail.get("error") or "open-meteo fetch failed"))
        self.detail = detail


class OpenMeteoWeatherService:
    def __init__(self) -> None:
        pass

    def run(
        self,
        *,
        latitude: float,
        longitude: float,
        start_date: str,
        end_date: str,
        timezone: str = "UTC",
    ) -> pd.DataFrame:
        """
        Fetch weather data from Open-Meteo and return canonical columns for batch PV simulation.
        """
        # Keep parameter for signature compatibility; request axis is always UTC for reproducibility.
        _ = timezone
        self._validate_query_inputs(
            latitude=latitude,
            longitude=longitude,
            start_date=start_date,
            end_date=end_date,
        )

        hourly = [
            "temperature_2m",
            "wind_speed_10m",
            "direct_normal_irradiance",
            "diffuse_radiation",
            "shortwave_radiation",
        ]
        params: Dict[str, Any] = {
            "latitude": float(latitude),
            "longitude": float(longitude),
            "start_date": str(start_date),
            "end_date": str(end_date),
            "hourly": hourly,
            "timezone": "UTC",
        }
        url = "https://archive-api.open-meteo.com/v1/archive"

        try:
            df = self._fetch_via_openmeteo_requests(url, params)
            logger.info("Fetched Open-Meteo weather using openmeteo_requests client.")
        except RuntimeError:
            df = self._fetch_via_requests(url, params)
            logger.info("Fetched Open-Meteo weather using requests client.")

        if df.empty:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo returned empty hourly data.",
                start_date=start_date,
                end_date=end_date,
            )

        for col in ("dni", "dhi", "temp_air", "wind_speed"):
            if col not in df.columns:
                if col in {"dni", "dhi"}:
                    self._raise_open_meteo_error(
                        "open_meteo_missing_fields",
                        "Open-Meteo response is missing required radiation fields (dni/dhi).",
                        missing_columns=[col],
                    )
                self._raise_open_meteo_error(
                    "open_meteo_fetch_failed",
                    "Open-Meteo response is missing required weather fields.",
                    missing_columns=[col],
                )

        return df

    def _validate_query_inputs(
        self,
        *,
        latitude: float,
        longitude: float,
        start_date: str,
        end_date: str,
    ) -> None:
        lat = float(latitude)
        lon = float(longitude)
        if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0:
            self._raise_open_meteo_error(
                "invalid_weather_query_coordinates",
                "Invalid weather query coordinates. latitude must be in [-90, 90] and longitude in [-180, 180].",
                latitude=lat,
                longitude=lon,
            )

        try:
            start = datetime.strptime(str(start_date), "%Y-%m-%d").date()
            end = datetime.strptime(str(end_date), "%Y-%m-%d").date()
        except Exception:
            self._raise_open_meteo_error(
                "invalid_open_meteo_date_range",
                "start_date and end_date must be in YYYY-MM-DD format.",
                start_date=start_date,
                end_date=end_date,
            )
        if start > end:
            self._raise_open_meteo_error(
                "invalid_open_meteo_date_range",
                "start_date must be on or before end_date.",
                start_date=start_date,
                end_date=end_date,
            )

    def _fetch_via_openmeteo_requests(self, url: str, params: Dict[str, Any]) -> pd.DataFrame:
        try:
            import openmeteo_requests
        except Exception as exc:
            raise RuntimeError("openmeteo_requests_unavailable") from exc

        client = openmeteo_requests.Client()
        responses = client.weather_api(url, params=params)
        if not responses:
            self._raise_open_meteo_error("open_meteo_fetch_failed", "Open-Meteo returned no response payload.")

        resp = responses[0]
        hourly = resp.Hourly()
        if hourly is None:
            self._raise_open_meteo_error("open_meteo_fetch_failed", "Open-Meteo response has no hourly block.")

        requested_hourly = list(params.get("hourly") or [])
        values: Dict[str, Any] = {}
        for i, name in enumerate(requested_hourly):
            try:
                values[name] = hourly.Variables(i).ValuesAsNumpy()
            except Exception as exc:
                self._raise_open_meteo_error(
                    "open_meteo_fetch_failed",
                    "Failed parsing hourly variable values from openmeteo_requests response.",
                    variable=name,
                    details=str(exc),
                )

        time_start = int(hourly.Time())
        time_end = int(hourly.TimeEnd())
        interval = int(hourly.Interval())
        if interval <= 0:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo returned invalid hourly interval.",
                interval=interval,
            )

        values["time"] = pd.date_range(
            start=pd.to_datetime(time_start, unit="s", utc=True),
            end=pd.to_datetime(time_end, unit="s", utc=True),
            freq=pd.Timedelta(seconds=interval),
            inclusive="left",
        )
        return self._rows_from_hourly_json(values)

    def _fetch_via_requests(self, url: str, params: Dict[str, Any]) -> pd.DataFrame:
        try:
            import requests
        except Exception as exc:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "requests library is required for Open-Meteo fetch.",
                details=str(exc),
            )

        try:
            response = requests.get(url, params=params, timeout=60)
        except Exception as exc:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Failed connecting to Open-Meteo API.",
                details=str(exc),
            )

        if response.status_code >= 400:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo API returned an error response.",
                status_code=response.status_code,
                response_text=response.text[:400],
            )

        try:
            payload = response.json()
        except Exception as exc:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo response is not valid JSON.",
                details=str(exc),
            )

        hourly = payload.get("hourly")
        if not isinstance(hourly, dict):
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo response has no hourly data.",
                payload_keys=sorted(payload.keys()) if isinstance(payload, dict) else None,
            )

        return self._rows_from_hourly_json(hourly)

    def _rows_from_hourly_json(self, hourly: Dict[str, Any]) -> pd.DataFrame:
        if "time" not in hourly:
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo response has no hourly time axis.",
            )

        col_map = {
            "time": "timestamp",
            "direct_normal_irradiance": "dni",
            "diffuse_radiation": "dhi",
            "shortwave_radiation": "ghi",
            "temperature_2m": "temp_air",
            "wind_speed_10m": "wind_speed",
        }

        out: Dict[str, Any] = {}
        for src_name, dst_name in col_map.items():
            if src_name in hourly:
                out[dst_name] = hourly[src_name]

        df = pd.DataFrame(out)
        ts_raw = df["timestamp"].copy()
        # Open-Meteo time axis is forced to UTC to match batch UTC policy.
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce", utc=True)
        if df["timestamp"].isna().any():
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Failed to parse Open-Meteo timestamp values as UTC.",
                bad_examples=ts_raw.loc[df["timestamp"].isna()].head(8).astype(str).tolist(),
            )
        missing_required = [c for c in ("timestamp", "dni", "dhi", "temp_air", "wind_speed") if c not in df.columns]
        if missing_required:
            if "dni" in missing_required or "dhi" in missing_required:
                self._raise_open_meteo_error(
                    "open_meteo_missing_fields",
                    "Open-Meteo response is missing required radiation fields (dni/dhi).",
                    missing_columns=missing_required,
                )
            self._raise_open_meteo_error(
                "open_meteo_fetch_failed",
                "Open-Meteo response is missing required weather fields.",
                missing_columns=missing_required,
            )
        return df

    @staticmethod
    def _raise_open_meteo_error(error: str, message: str, **extra: Any) -> None:
        payload: Dict[str, Any] = {"error": error, "message": message}
        payload.update(extra)
        raise OpenMeteoWeatherError(payload)
