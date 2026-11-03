from __future__ import annotations

import logging
import math
from typing import Any, Dict, Optional

import pandas as pd
from fastapi import HTTPException

from backend.app.services.solar.photovoltaic.fast_horizon_pv_azimuth import (
    grass_angle_to_pvlib_azimuth,
)

_GAMMA_PDC = -0.003  # Default; keep consistent with backend.app.core.pv_simulator.
_SAPM_TEMP_PRESETS: Dict[str, Dict[str, float]] = {
    "glass_glass__open_rack": {"a": -3.47, "b": -0.0594, "deltaT": 3.0},
    "glass_glass__close_mount": {"a": -2.98, "b": -0.0471, "deltaT": 1.0},
    "glass_polymer__open_rack": {"a": -3.56, "b": -0.0750, "deltaT": 3.0},
    "glass_polymer__insulated_back": {"a": -2.81, "b": -0.0455, "deltaT": 0.0},
}
_PVSYST_TEMP_PRESETS: Dict[str, Dict[str, float]] = {
    "freestanding": {"u_c": 29.0, "u_v": 0.0},
    "insulated": {"u_c": 15.0, "u_v": 0.0},
    "semi_integrated": {"u_c": 20.0, "u_v": 0.0},
}
_DEFAULT_SAPM_TEMP_CLASS = "glass_polymer__open_rack"
_DEFAULT_PVSYST_TEMP_CLASS = "freestanding"
logger = logging.getLogger(__name__)


def grass_aspect_to_pvlib_azimuth(angle: float) -> float:
    return grass_angle_to_pvlib_azimuth(angle)


class FastHorizonPVEngine:
    def build_area_timeseries(
        self,
        *,
        resolved_inputs,
        merged_horizon_profiles: Dict[int, Dict[str, Any]],
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
        gamma_pdc: float = _GAMMA_PDC,
        temp_model: str,
        temp_class: Optional[str],
    ) -> Dict[str, Any]:
        try:
            import numpy as np
            import pvlib
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "pvlib_dependencies_missing",
                    "message": "numpy and pvlib are required for fast-horizon PV simulation.",
                    "detail": str(exc),
                },
            ) from exc

        weather_df = resolved_inputs.weather.df_prepared.sort_index()
        if weather_df.empty:
            raise HTTPException(
                status_code=400,
                detail={"error": "weather_empty", "message": "Resolved weather dataset is empty."},
            )
        if weather_df.index.tz is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_index_not_utc_aware",
                    "message": "Resolved weather index must be timezone-aware UTC timestamps.",
                },
            )

        gamma_pdc_f = float(gamma_pdc)
        if gamma_pdc_f > 0 or gamma_pdc_f < -0.02:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_gamma_pdc", "value": gamma_pdc_f},
            )

        timestamps_utc = pd.DatetimeIndex(weather_df.index).tz_convert("UTC")
        dt_hours = self._resolve_time_step_hours(timestamps_utc=timestamps_utc)
        temp_model_norm, temp_class_norm, temp_params = self._resolve_temp_model_params(
            temp_model=temp_model,
            temp_class=temp_class,
        )
        output_mode_norm = str(output_mode).strip().lower()
        if output_mode_norm not in {"dc", "dc_ac"}:
            raise HTTPException(status_code=400, detail={"error": "invalid_output_mode", "value": output_mode})

        col_map = dict(resolved_inputs.weather.col_map or {})
        required_weather = ["dni", "dhi", "temp_air", "wind_speed"]
        missing_weather = [k for k in required_weather if k not in col_map]
        if missing_weather:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_columns_missing",
                    "message": "Resolved weather dataset is missing required canonical columns.",
                    "missing": missing_weather,
                },
            )

        area_timeseries_by_id: Dict[int, pd.DataFrame] = {}
        area_energy_by_id: Dict[int, Dict[str, Any]] = {}

        for row in resolved_inputs.suitable_areas.gdf.itertuples(index=False):
            suitable_area_id = int(getattr(row, "suitable_area_id"))
            effective_area_m2 = float(getattr(row, "effective_area_m2"))
            surface_tilt = float(getattr(row, "slope_mean"))
            aspect_mean_grass = float(getattr(row, "aspect_mean"))
            surface_azimuth = grass_aspect_to_pvlib_azimuth(aspect_mean_grass)
            logger.debug(
                "fast_horizon_pv: converted area %s GRASS aspect %.3f to pvlib surface_azimuth %.3f",
                suitable_area_id,
                aspect_mean_grass,
                surface_azimuth,
            )
            if effective_area_m2 <= 0:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "invalid_effective_area",
                        "message": "effective_area_m2 must be positive for fast-horizon PV simulation.",
                        "suitable_area_id": suitable_area_id,
                        "value": effective_area_m2,
                    },
                )

            horizon_profile = merged_horizon_profiles.get(suitable_area_id)
            if not isinstance(horizon_profile, dict):
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "merged_horizon_profile_missing",
                        "message": "Merged horizon profile is missing for a suitable area.",
                        "suitable_area_id": suitable_area_id,
                    },
                )

            area_df = self._simulate_single_area_timeseries(
                suitable_area_id=suitable_area_id,
                effective_area_m2=effective_area_m2,
                surface_tilt=surface_tilt,
                surface_azimuth=surface_azimuth,
                aspect_mean_grass=aspect_mean_grass,
                power_density_W_per_m2=power_density_W_per_m2,
                output_mode=output_mode_norm,
                dc_ac_ratio=dc_ac_ratio,
                eta_inv_nom=eta_inv_nom,
                eta_inv_ref=eta_inv_ref,
                gamma_pdc=gamma_pdc_f,
                temp_model=temp_model_norm,
                temp_class=temp_class_norm,
                temp_model_norm=temp_model_norm,
                temp_class_norm=temp_class_norm,
                temp_params=temp_params,
                timestamps_utc=timestamps_utc,
                weather_df=weather_df,
                col_map=col_map,
                horizon_profile=horizon_profile,
                np_module=np,
                pvlib_module=pvlib,
            )
            area_timeseries_by_id[suitable_area_id] = area_df
            area_energy_by_id[suitable_area_id] = {
                "annual_energy_dc_Wh": float(area_df["p_dc_w"].sum() * dt_hours),
                "annual_energy_ac_Wh": (
                    float(area_df["p_ac_w"].sum() * dt_hours)
                    if output_mode_norm == "dc_ac" and "p_ac_w" in area_df.columns
                    else None
                ),
            }

        return {
            "area_timeseries_by_id": area_timeseries_by_id,
            "area_energy_by_id": area_energy_by_id,
        }

    def _simulate_single_area_timeseries(
        self,
        *,
        suitable_area_id: int,
        effective_area_m2: float,
        surface_tilt: float,
        surface_azimuth: float,
        aspect_mean_grass: float,
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
        gamma_pdc: float,
        temp_model: str,
        temp_class: str,
        temp_model_norm: str,
        temp_class_norm: str,
        temp_params: Dict[str, float],
        timestamps_utc: pd.DatetimeIndex,
        weather_df: pd.DataFrame,
        col_map: Dict[str, str],
        horizon_profile: Dict[str, Any],
        np_module,
        pvlib_module,
    ) -> pd.DataFrame:
        latitude = horizon_profile.get("centroid_lat_wgs84")
        longitude = horizon_profile.get("centroid_lon_wgs84")
        if latitude is None or longitude is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "centroid_wgs84_missing",
                    "message": "Centroid WGS84 coordinates are required for fast-horizon PV simulation.",
                    "suitable_area_id": suitable_area_id,
                },
            )

        installed_dc_w = float(effective_area_m2) * float(power_density_W_per_m2)
        if installed_dc_w <= 0:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "installed_dc_invalid",
                    "message": "Installed DC capacity must be positive.",
                    "suitable_area_id": suitable_area_id,
                    "value": installed_dc_w,
                },
            )

        solar_position = pvlib_module.solarposition.get_solarposition(
            time=timestamps_utc,
            latitude=float(latitude),
            longitude=float(longitude),
        )
        apparent_zenith = solar_position["apparent_zenith"].astype(float)
        apparent_elevation = solar_position["apparent_elevation"].astype(float)
        solar_azimuth = solar_position["azimuth"].astype(float)

        dni = weather_df[col_map["dni"]].astype(float).clip(lower=0.0)
        dhi = weather_df[col_map["dhi"]].astype(float).clip(lower=0.0)
        temp_air = weather_df[col_map["temp_air"]].astype(float)
        wind_speed = weather_df[col_map["wind_speed"]].astype(float).clip(lower=0.0)

        if "ghi" in col_map and col_map["ghi"] in weather_df.columns:
            ghi = weather_df[col_map["ghi"]].astype(float).clip(lower=0.0)
        else:
            cos_zenith = np_module.cos(np_module.radians(apparent_zenith.to_numpy()))
            cos_zenith = np_module.clip(cos_zenith, 0.0, None)
            ghi = pd.Series(
                dni.to_numpy() * cos_zenith + dhi.to_numpy(),
                index=timestamps_utc,
                dtype="float64",
            ).clip(lower=0.0)

        horizon_elevation = pd.Series(
            self._interpolate_profile_to_azimuths(
                azimuths_deg=horizon_profile["azimuths_deg"],
                profile_deg=horizon_profile["merged_horizon_profile_deg"],
                target_azimuths_deg=solar_azimuth.to_numpy().tolist(),
                np_module=np_module,
            ),
            index=timestamps_utc,
            dtype="float64",
        )

        # Horizon shading rule follows the existing design brief:
        # when the solar elevation is at or below the merged horizon elevation,
        # direct irradiance is removed and GHI collapses to DHI.
        horizon_blocked = apparent_elevation <= horizon_elevation
        dni_adjusted = dni.where(~horizon_blocked, other=0.0)
        ghi_adjusted = ghi.where(dni_adjusted > 0.0, other=dhi)

        poa = pvlib_module.irradiance.get_total_irradiance(
            surface_tilt=float(surface_tilt),
            surface_azimuth=float(surface_azimuth),
            solar_zenith=apparent_zenith,
            solar_azimuth=solar_azimuth,
            dni=dni_adjusted,
            ghi=ghi_adjusted,
            dhi=dhi,
            model="isotropic",
        )
        poa_global = poa["poa_global"].astype(float).clip(lower=0.0)

        if temp_model == "sapm":
            temp_cell = pvlib_module.temperature.sapm_cell(
                poa_global=poa_global,
                temp_air=temp_air,
                wind_speed=wind_speed,
                a=float(temp_params["a"]),
                b=float(temp_params["b"]),
                deltaT=float(temp_params["deltaT"]),
            )
        elif temp_model == "pvsyst":
            temp_cell = pvlib_module.temperature.pvsyst_cell(
                poa_global=poa_global,
                temp_air=temp_air,
                wind_speed=wind_speed,
                u_c=float(temp_params["u_c"]),
                u_v=float(temp_params["u_v"]),
            )
        else:
            raise HTTPException(
                status_code=500,
                detail={"error": "unsupported_temp_model", "temp_model": temp_model},
            )
        temp_cell = pd.Series(temp_cell, index=timestamps_utc, dtype="float64")

        p_dc = pd.Series(
            pvlib_module.pvsystem.pvwatts_dc(
                effective_irradiance=poa_global,
                temp_cell=temp_cell,
                pdc0=float(installed_dc_w),
                gamma_pdc=float(gamma_pdc),
                temp_ref=25.0,
            ),
            index=timestamps_utc,
            dtype="float64",
        )

        out_df = pd.DataFrame(
            {
                "suitable_area_id": int(suitable_area_id),
                "timestamp": timestamps_utc.astype(str),
                "latitude": float(latitude),
                "longitude": float(longitude),
                "slope_mean": float(surface_tilt),
                "aspect_mean": float(aspect_mean_grass),
                "effective_area_m2": float(effective_area_m2),
                "solar_azimuth": solar_azimuth.to_numpy(dtype=float),
                "solar_elevation": apparent_elevation.to_numpy(dtype=float),
                "horizon_elevation": horizon_elevation.to_numpy(dtype=float),
                "dni": dni.to_numpy(dtype=float),
                "dhi": dhi.to_numpy(dtype=float),
                "ghi": ghi.to_numpy(dtype=float),
                "dni_adjusted": dni_adjusted.to_numpy(dtype=float),
                "poa_global": poa_global.to_numpy(dtype=float),
                "temp_model": temp_model_norm,
                "temp_class": temp_class_norm,
                "temp_cell": temp_cell.to_numpy(dtype=float),
                "power_density_W_per_m2": float(power_density_W_per_m2),
                "gamma_pdc": float(gamma_pdc),
                "pdc0_w": float(installed_dc_w),
                "p_dc_w": p_dc.to_numpy(dtype=float),
                "output_mode": output_mode,
                "temp_air": temp_air.to_numpy(dtype=float),
                "wind_speed": wind_speed.to_numpy(dtype=float),
                "dc_ac_ratio": float(dc_ac_ratio) if output_mode == "dc_ac" else None,
                "eta_inv_nom": float(eta_inv_nom) if output_mode == "dc_ac" else None,
                "eta_inv_ref": float(eta_inv_ref) if output_mode == "dc_ac" else None,
                "pac0_w": float(installed_dc_w) / float(dc_ac_ratio) if output_mode == "dc_ac" else None,
                "p_ac_w": None,  # Will be set below if dc_ac
            }
        )

        if output_mode == "dc_ac":
            pac0_w = float(installed_dc_w) / float(dc_ac_ratio)
            p_ac = pd.Series(
                pvlib_module.inverter.pvwatts(
                    pdc=p_dc,
                    pdc0=float(pac0_w),
                    eta_inv_nom=float(eta_inv_nom),
                    eta_inv_ref=float(eta_inv_ref),
                ),
                index=timestamps_utc,
                dtype="float64",
            )
            out_df["p_ac_w"] = p_ac.to_numpy(dtype=float)

        return out_df

    def _resolve_time_step_hours(self, *, timestamps_utc: pd.DatetimeIndex) -> float:
        if len(timestamps_utc) < 2:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "insufficient_timesteps",
                    "message": "At least two weather timesteps are required to compute energy totals.",
                },
            )
        deltas = timestamps_utc.to_series().diff().dropna()
        dt_hours = float(deltas.median().total_seconds() / 3600.0)
        if not math.isfinite(dt_hours) or dt_hours <= 0:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_timestep_invalid",
                    "message": "Resolved weather timesteps do not define a positive time step.",
                },
            )
        return dt_hours

    def _resolve_temp_model_params(
        self,
        *,
        temp_model: str,
        temp_class: Optional[str],
    ) -> tuple[str, str, Dict[str, float]]:
        temp_model_norm = str(temp_model or "").strip().lower()
        if temp_model_norm not in {"sapm", "pvsyst"}:
            raise HTTPException(status_code=400, detail={"error": "invalid_temp_model", "value": temp_model})

        temp_class_norm = str(temp_class).strip() if temp_class else None
        if temp_model_norm == "sapm":
            resolved_class = temp_class_norm or _DEFAULT_SAPM_TEMP_CLASS
            if resolved_class not in _SAPM_TEMP_PRESETS:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "invalid_temp_class",
                        "message": "Invalid SAPM temperature class.",
                        "temp_model": temp_model_norm,
                        "temp_class": resolved_class,
                        "allowed_classes": sorted(_SAPM_TEMP_PRESETS.keys()),
                    },
                )
            return temp_model_norm, resolved_class, dict(_SAPM_TEMP_PRESETS[resolved_class])

        resolved_class = temp_class_norm or _DEFAULT_PVSYST_TEMP_CLASS
        if resolved_class not in _PVSYST_TEMP_PRESETS:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_temp_class",
                    "message": "Invalid PVSyst temperature class.",
                    "temp_model": temp_model_norm,
                    "temp_class": resolved_class,
                    "allowed_classes": sorted(_PVSYST_TEMP_PRESETS.keys()),
                },
            )
        return temp_model_norm, resolved_class, dict(_PVSYST_TEMP_PRESETS[resolved_class])

    def _interpolate_profile_to_azimuths(
        self,
        *,
        azimuths_deg: list[int],
        profile_deg: list[float],
        target_azimuths_deg: list[float],
        np_module,
    ) -> list[float]:
        if len(azimuths_deg) != len(profile_deg):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "merged_horizon_profile_invalid",
                    "message": "Merged horizon profile length does not match its azimuth grid.",
                },
            )
        if not azimuths_deg:
            raise HTTPException(
                status_code=400,
                detail={"error": "merged_horizon_profile_invalid", "message": "Merged horizon profile is empty."},
            )

        base_azimuths = [float(a) % 360.0 for a in azimuths_deg]
        base_profile = [float(v) for v in profile_deg]
        if len(base_azimuths) == 1:
            return [base_profile[0]] * int(len(target_azimuths_deg))

        extended_azimuths = [base_azimuths[-1] - 360.0] + base_azimuths + [base_azimuths[0] + 360.0]
        extended_profile = [base_profile[-1]] + base_profile + [base_profile[0]]
        return (
            np_module.interp(
                [float(a) % 360.0 for a in target_azimuths_deg],
                extended_azimuths,
                extended_profile,
            )
            .astype(float)
            .tolist()
        )
