from __future__ import annotations

from typing import Any, Dict, Mapping, Optional
import logging
from zoneinfo import ZoneInfo

import pandas as pd


logger = logging.getLogger(__name__)


class WeatherResamplingError(ValueError):
    def __init__(self, detail: Dict[str, Any]) -> None:
        super().__init__(str(detail.get("message") or detail.get("error") or "weather resampling failed"))
        self.detail = detail


_DEFAULT_VAR_POLICY: Dict[str, Dict[str, Any]] = {
    "dni": {"agg": "mean", "interpolate": True, "required": True},
    "dhi": {"agg": "mean", "interpolate": True, "required": True},
    "ghi": {"agg": "mean", "interpolate": True, "required": False},
    "temp_air": {"agg": "mean", "interpolate": True, "required": True},
    "wind_speed": {"agg": "mean", "interpolate": True, "required": True},
}


class WeatherResamplingService:
    def __init__(self) -> None:
        pass

    def parse_time_series_utc(
        self,
        s: pd.Series,
        *,
        field_name: str,
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
    ) -> pd.Series:
        """
        Parse heterogeneous weather time columns into timezone-aware UTC timestamps.
        """
        tz_name = self._validate_timezone_or_raise(timezone)

        if isinstance(s.dtype, pd.DatetimeTZDtype):
            ts = pd.Series(pd.DatetimeIndex(s), index=s.index)
            if ts.isna().any():
                bad_examples = s[ts.isna()].astype(str).head(8).tolist()
                self._raise_resampling_error(
                    "invalid_time_column",
                    "Could not parse some timestamps in weather file.",
                    field=field_name,
                    bad_examples=bad_examples,
                    hint="Provide ISO or epoch timestamps, preferably UTC.",
                )
            return ts.dt.tz_convert("UTC")

        if pd.api.types.is_datetime64_dtype(s.dtype):
            ts = pd.Series(pd.DatetimeIndex(s), index=s.index)
            if ts.isna().any():
                bad_examples = s[ts.isna()].astype(str).head(8).tolist()
                self._raise_resampling_error(
                    "invalid_time_column",
                    "Could not parse some timestamps in weather file.",
                    field=field_name,
                    bad_examples=bad_examples,
                    hint="Provide ISO or epoch timestamps, preferably UTC.",
                )
            return self._localize_naive_to_utc(ts, timezone=tz_name, field_name=field_name)

        raw = s.astype(str).str.strip()
        if timestamp_format:
            try:
                ts = pd.to_datetime(raw, format=timestamp_format, errors="coerce")
            except Exception as exc:
                self._raise_resampling_error(
                    "invalid_timestamp_format",
                    "Could not parse timestamps using provided timestamp_format.",
                    field=field_name,
                    timestamp_format=timestamp_format,
                    details=str(exc),
                )

            if ts.isna().any():
                bad_examples = raw[ts.isna()].head(8).tolist()
                self._raise_resampling_error(
                    "invalid_timestamp_format",
                    "Could not parse timestamps using provided timestamp_format.",
                    field=field_name,
                    timestamp_format=timestamp_format,
                    bad_examples=bad_examples,
                )
        else:
            ts = pd.to_datetime(raw, errors="coerce")

            def _patch(mask: pd.Series, fmt: str) -> None:
                nonlocal ts
                if mask.any():
                    ts.loc[mask] = pd.to_datetime(raw[mask], format=fmt, errors="coerce")

            mask_na = ts.isna()
            _patch(mask_na & raw.str.match(r"^\d{8}:\d{4}$"), "%Y%m%d:%H%M")
            mask_na = ts.isna()
            _patch(mask_na & raw.str.match(r"^\d{8}:\d{2}$"), "%Y%m%d:%H")
            mask_na = ts.isna()
            _patch(mask_na & raw.str.match(r"^\d{12}$"), "%Y%m%d%H%M")
            mask_na = ts.isna()
            _patch(mask_na & raw.str.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}$"), "%Y-%m-%d %H:%M")
            mask_na = ts.isna()
            _patch(mask_na & raw.str.match(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}$"), "%Y-%m-%d %H:%M:%S")

            mask_na = ts.isna()
            digits = raw.str.match(r"^\d+$")
            mask_epoch = mask_na & digits
            if mask_epoch.any():
                vals = pd.to_numeric(raw[mask_epoch], errors="coerce")
                ms_mask = vals > 1_000_000_000_000
                sec_mask = ~ms_mask
                if sec_mask.any():
                    ts.loc[vals[sec_mask].index] = pd.to_datetime(vals[sec_mask], unit="s", errors="coerce", utc=True)
                if ms_mask.any():
                    ts.loc[vals[ms_mask].index] = pd.to_datetime(vals[ms_mask], unit="ms", errors="coerce", utc=True)

            if ts.isna().any():
                bad_examples = raw[ts.isna()].head(8).tolist()
                self._raise_resampling_error(
                    "invalid_time_column",
                    "Could not parse some timestamps in weather file.",
                    field=field_name,
                    bad_examples=bad_examples,
                    hint="Provide ISO or epoch timestamps, preferably UTC.",
                )

        if getattr(ts.dt, "tz", None) is not None:
            return ts.dt.tz_convert("UTC")
        return self._localize_naive_to_utc(ts, timezone=tz_name, field_name=field_name)

    def resample(
        self,
        df: pd.DataFrame,
        *,
        time_col: str,
        target_freq: str = "15min",
        interpolation_method: str = "linear",
        fill_method: str = "interpolate_then_fill",
        tz_policy: str = "utc",
        timestamp_format: Optional[str] = None,
        timezone: str = "UTC",
        variable_policy: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ) -> pd.DataFrame:
        """
        Resample weather time series to a fixed grid using pandas.resample.
        """
        if tz_policy.strip().lower() != "utc":
            self._raise_resampling_error(
                "unsupported_tz_policy",
                "Only tz_policy='utc' is supported.",
                tz_policy=tz_policy,
            )
        if interpolation_method not in {"linear", "cubic"}:
            self._raise_resampling_error(
                "invalid_interpolation_method",
                "interpolation_method must be 'linear' or 'cubic'.",
                interpolation_method=interpolation_method,
            )
        if fill_method not in {"ffill_bfill", "interpolate_then_fill"}:
            self._raise_resampling_error(
                "invalid_fill_method",
                "fill_method must be 'ffill_bfill' or 'interpolate_then_fill'.",
                fill_method=fill_method,
            )
        if time_col not in df.columns:
            self._raise_resampling_error(
                "weather_time_mapping_missing",
                "time_col was not found in dataframe.",
                time_col=time_col,
                available_columns=df.columns.tolist(),
            )

        value_cols = [c for c in df.columns if c != time_col]
        if not value_cols:
            self._raise_resampling_error(
                "weather_schema_error",
                "No weather value columns found for resampling.",
            )

        work = df.copy()
        ts_utc = self.parse_time_series_utc(
            work[time_col],
            field_name=time_col,
            timestamp_format=timestamp_format,
            timezone=timezone,
        )
        work["_ts_utc"] = pd.DatetimeIndex(ts_utc)
        work = work.set_index("_ts_utc", drop=True).sort_index()

        for col in value_cols:
            work[col] = pd.to_numeric(work[col], errors="coerce")

        policy = self._normalize_policy(columns=value_cols, variable_policy=variable_policy)
        agg_map = {col: policy[col]["agg"] for col in value_cols}

        if work.index.duplicated().any():
            dup_rows = int(work.index.duplicated(keep=False).sum())
            logger.info("weather_resampling: aggregating duplicate timestamps rows=%s", dup_rows)
        deduped = work[value_cols].groupby(level=0).agg(agg_map).sort_index()

        input_start = deduped.index.min()
        input_end = deduped.index.max()
        logger.info(
            "weather_resampling input: start=%s end=%s rows=%s freq_guess=%s target_freq=%s",
            input_start,
            input_end,
            len(deduped),
            self._guess_frequency(deduped.index),
            target_freq,
        )

        resampled = deduped.resample(target_freq).agg(agg_map)

        if fill_method == "interpolate_then_fill":
            interp_cols = [col for col in value_cols if policy[col]["interpolate"]]
            if interp_cols:
                try:
                    resampled[interp_cols] = resampled[interp_cols].interpolate(
                        method=interpolation_method,
                        limit_direction="both",
                    )
                except Exception as exc:
                    self._raise_resampling_error(
                        "weather_interpolation_failed",
                        "Interpolation failed during weather resampling.",
                        interpolation_method=interpolation_method,
                        details=str(exc),
                    )
            resampled = resampled.ffill().bfill()
        else:
            resampled = resampled.ffill().bfill()

        resampled = self._clip_irradiance_nonnegative(resampled)

        required_cols = [col for col in value_cols if policy[col]["required"]]
        nan_required = [col for col in required_cols if resampled[col].isna().any()]
        if nan_required:
            missing_examples: Dict[str, list[str]] = {}
            for col in nan_required:
                missing_examples[col] = (
                    resampled.index[resampled[col].isna()].astype(str).tolist()[:8]
                )
            self._raise_resampling_error(
                "weather_resampling_missing_values",
                "Required weather columns still contain NaN values after resampling.",
                missing_columns=nan_required,
                missing_examples=missing_examples,
            )

        output_start = resampled.index.min()
        output_end = resampled.index.max()
        logger.info(
            "weather_resampling output: start=%s end=%s steps=%s interpolation=%s fill=%s",
            output_start,
            output_end,
            len(resampled),
            interpolation_method,
            fill_method,
        )

        resampled[time_col] = resampled.index
        return resampled

    def _validate_timezone_or_raise(self, timezone: Optional[str]) -> str:
        tz_name = str(timezone or "UTC").strip() or "UTC"
        try:
            ZoneInfo(tz_name)
        except Exception:
            self._raise_resampling_error(
                "invalid_timezone",
                "Invalid timezone. Use IANA names like 'UTC' or 'Europe/Rome'.",
                timezone=tz_name,
            )
        return tz_name

    def _localize_naive_to_utc(self, ts: pd.Series, *, timezone: str, field_name: str) -> pd.Series:
        try:
            ts_local = ts.dt.tz_localize(timezone, ambiguous="infer", nonexistent="shift_forward")
        except Exception as exc:
            self._raise_resampling_error(
                "invalid_time_column",
                "Failed to localize naive timestamps with provided timezone.",
                field=field_name,
                timezone=timezone,
                details=str(exc),
            )
        return ts_local.dt.tz_convert("UTC")

    def _clip_irradiance_nonnegative(self, df: pd.DataFrame) -> pd.DataFrame:
        irradiance_names = {"dni", "dhi", "ghi"}
        clip_cols = [c for c in df.columns if str(c).strip().lower() in irradiance_names]
        if not clip_cols:
            return df
        for col in clip_cols:
            df[col] = pd.to_numeric(df[col], errors="coerce").clip(lower=0.0)
        return df

    @staticmethod
    def _guess_frequency(index: pd.DatetimeIndex) -> str:
        if len(index) < 2:
            return "single_sample"
        diffs = pd.Series(index).diff().dropna()
        if diffs.empty:
            return "unknown"
        sec = int(diffs.dt.total_seconds().median())
        if sec <= 0:
            return "unknown"
        if sec % 3600 == 0:
            return f"{sec // 3600}h"
        if sec % 60 == 0:
            return f"{sec // 60}min"
        return f"{sec}s"

    def _normalize_policy(
        self,
        *,
        columns: list[str],
        variable_policy: Optional[Mapping[str, Mapping[str, Any]]],
    ) -> Dict[str, Dict[str, Any]]:
        policy: Dict[str, Dict[str, Any]] = {}

        for col in columns:
            defaults = _DEFAULT_VAR_POLICY.get(col, {"agg": "mean", "interpolate": True, "required": False})
            merged = dict(defaults)

            if variable_policy and col in variable_policy:
                user_cfg_raw = variable_policy[col] or {}
                if not isinstance(user_cfg_raw, Mapping):
                    self._raise_resampling_error(
                        "invalid_variable_policy",
                        "Each variable policy must be a mapping.",
                        column=col,
                    )
                user_cfg = user_cfg_raw
                merged["agg"] = str(user_cfg.get("agg", merged["agg"])).strip().lower()
                merged["interpolate"] = bool(user_cfg.get("interpolate", merged["interpolate"]))
                merged["required"] = bool(user_cfg.get("required", merged["required"]))

            if merged["agg"] not in {"mean", "first", "last", "median"}:
                self._raise_resampling_error(
                    "invalid_variable_policy",
                    "Unsupported aggregation method in variable_policy.",
                    column=col,
                    agg=merged["agg"],
                    allowed=["mean", "first", "last", "median"],
                )
            policy[col] = merged

        return policy

    @staticmethod
    def _raise_resampling_error(error: str, message: str, **extra: Any) -> None:
        payload: Dict[str, Any] = {"error": error, "message": message}
        payload.update(extra)
        raise WeatherResamplingError(payload)
