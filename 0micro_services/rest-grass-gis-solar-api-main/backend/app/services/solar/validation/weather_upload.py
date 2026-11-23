from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

import pandas as pd
from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)

REQUIRED_COLUMN_ROLES = (
    "time_col",
    "ghi_col",
    "dni_col",
    "dhi_col",
    "temp_air_col",
    "wind_speed_col",
)


class ValidationWeatherUploadService:
    """Step 7: parse and store a merged station weather file for validation."""

    def run(
        self,
        *,
        weather_file: UploadFile,
        host_dir: str,
        time_col: str,
        ghi_col: str,
        dni_col: str,
        dhi_col: str,
        temp_air_col: str,
        wind_speed_col: str,
        measured_pv_col: Optional[str],
        timezone_name: str,
        timestamp_format: Optional[str],
    ) -> Dict[str, Any]:
        filename = (weather_file.filename or "").lower()

        if not filename.endswith((".csv", ".xlsx")):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_weather_file_type",
                    "message": "Weather file must be .csv or .xlsx.",
                },
            )

        os.makedirs(host_dir, exist_ok=True)

        ext = ".xlsx" if filename.endswith(".xlsx") else ".csv"
        host_path = os.path.join(host_dir, f"weather{ext}")
        tmp_path = os.path.join(host_dir, f"weather_upload_tmp{ext}")

        try:
            self._save_temporary_file(
                weather_file=weather_file,
                tmp_path=tmp_path,
            )

            # Read and validate the temporary file before replacing an existing
            # valid weather file belonging to the same validation session.
            df = self._read_table(tmp_path, ext)

            column_map = {
                "time_col": time_col,
                "ghi_col": ghi_col,
                "dni_col": dni_col,
                "dhi_col": dhi_col,
                "temp_air_col": temp_air_col,
                "wind_speed_col": wind_speed_col,
            }

            if measured_pv_col:
                column_map["measured_pv_col"] = measured_pv_col

            missing_cols = {
                role: column
                for role, column in column_map.items()
                if column not in df.columns
            }

            if missing_cols:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "weather_columns_missing",
                        "message": (
                            "One or more mapped columns were not found "
                            "in the uploaded file."
                        ),
                        "missing": missing_cols,
                        "available_columns": list(df.columns),
                    },
                )

            idx = self._parse_timestamps(
                df[time_col],
                timezone_name=timezone_name,
                timestamp_format=timestamp_format,
            )

            row_count = int(len(idx))

            if row_count == 0:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "empty_weather_file",
                        "message": (
                            "No usable rows found after parsing timestamps."
                        ),
                    },
                )

            first_timestamp = idx.min().isoformat()
            last_timestamp = idx.max().isoformat()

            # The uploaded file is made permanent only after all validation
            # steps have completed successfully.
            try:
                os.replace(tmp_path, host_path)
            except Exception as exc:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "weather_file_save_failed",
                        "details": str(exc),
                    },
                ) from exc

            return {
                "weather_host_path": host_path,
                "column_map": column_map,
                "time_col_real": time_col,
                "timezone": timezone_name,
                "timestamp_format": timestamp_format,
                "row_count": row_count,
                "first_timestamp": first_timestamp,
                "last_timestamp": last_timestamp,
                "available_columns": list(df.columns),
            }

        finally:
            # Remove only an unfinished temporary upload. After a successful
            # os.replace(), this path no longer exists.
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    @staticmethod
    def _save_temporary_file(
        *,
        weather_file: UploadFile,
        tmp_path: str,
    ) -> None:
        try:
            with open(tmp_path, "wb") as file_handle:
                while True:
                    chunk = weather_file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    file_handle.write(chunk)

        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "weather_file_save_failed",
                    "details": str(exc),
                },
            ) from exc

    @staticmethod
    def _read_table(host_path: str, ext: str) -> pd.DataFrame:
        try:
            if ext == ".xlsx":
                return pd.read_excel(host_path)

            return pd.read_csv(host_path)

        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_file_read_failed",
                    "details": str(exc),
                },
            ) from exc

    @staticmethod
    def _parse_timestamps(
        raw: pd.Series,
        *,
        timezone_name: str,
        timestamp_format: Optional[str],
    ) -> pd.DatetimeIndex:
        try:
            if timestamp_format:
                parsed = pd.to_datetime(
                    raw,
                    format=timestamp_format,
                    errors="coerce",
                )
            else:
                parsed = pd.to_datetime(raw, errors="coerce")

        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timestamp_format",
                    "details": str(exc),
                },
            ) from exc

        bad = int(parsed.isna().sum())

        if bad > 0:
            examples = (
                raw[parsed.isna()]
                .astype(str)
                .head(5)
                .tolist()
            )

            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unparseable_timestamps",
                    "message": (
                        f"{bad} timestamp value(s) could not be parsed."
                    ),
                    "examples": examples,
                },
            )

        try:
            if parsed.dt.tz is None:
                localized = parsed.dt.tz_localize(
                    timezone_name,
                    ambiguous=False,
                    nonexistent="shift_forward",
                )
            else:
                localized = parsed.dt.tz_convert(timezone_name)

        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_timezone",
                    "message": (
                        "Could not localize timestamps to "
                        f"timezone={timezone_name!r}."
                    ),
                    "details": str(exc),
                },
            ) from exc

        return pd.DatetimeIndex(localized.dt.tz_convert("UTC"))