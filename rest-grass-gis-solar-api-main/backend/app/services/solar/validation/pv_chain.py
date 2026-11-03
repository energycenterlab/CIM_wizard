from __future__ import annotations

from typing import Optional

import pandas as pd
import pvlib

DEFAULT_SAPM_CLASS = "open_rack_glass_polymer"
DEFAULT_PVSYST_CLASS = "freestanding"


def resolve_temp_params(*, temp_model: str, temp_class: Optional[str]) -> dict:
    model = (temp_model or "sapm").strip().lower()
    presets = pvlib.temperature.TEMPERATURE_MODEL_PARAMETERS.get(model)
    if presets is None:
        raise ValueError(f"Unsupported temp_model={temp_model!r}; must be 'sapm' or 'pvsyst'.")

    cls = (temp_class or "").strip() or (DEFAULT_SAPM_CLASS if model == "sapm" else DEFAULT_PVSYST_CLASS)
    if cls not in presets:
        raise ValueError(
            f"Unknown temp_class={cls!r} for temp_model={model!r}; allowed: {sorted(presets.keys())}"
        )
    return dict(presets[cls])


def simulate_ac_power_kw(
    *,
    ghi: pd.Series,
    dni: pd.Series,
    dhi: pd.Series,
    sun: pd.DataFrame,
    temp_air: pd.Series,
    wind: pd.Series,
    dni_extra: pd.Series,
    tilt_deg: float,
    azimuth_deg: float,
    pdc0_w: float,
    gamma_pdc: float,
    pac0_w: float,
    eta_inv: float,
    temp_model: str,
    temp_class: Optional[str],
) -> pd.Series:
    """One irradiance triplet (measured or model-derived) -> AC power [kW] time series."""
    poa = pvlib.irradiance.get_total_irradiance(
        surface_tilt=tilt_deg,
        surface_azimuth=azimuth_deg,
        solar_zenith=sun["apparent_zenith"].to_numpy(),
        solar_azimuth=sun["azimuth"].to_numpy(),
        dni=dni.to_numpy(),
        ghi=ghi.to_numpy(),
        dhi=dhi.to_numpy(),
        dni_extra=dni_extra,
        model="perez",
    )
    poa_global = poa["poa_global"]

    temp_params = resolve_temp_params(temp_model=temp_model, temp_class=temp_class)
    model_norm = (temp_model or "sapm").strip().lower()
    if model_norm == "sapm":
        cell_temp = pvlib.temperature.sapm_cell(
            poa_global=poa_global,
            temp_air=temp_air.to_numpy(),
            wind_speed=wind.to_numpy(),
            **temp_params,
        )
    else:
        cell_temp = pvlib.temperature.pvsyst_cell(
            poa_global=poa_global,
            temp_air=temp_air.to_numpy(),
            wind_speed=wind.to_numpy(),
            **temp_params,
        )

    dc = pvlib.pvsystem.pvwatts_dc(
        effective_irradiance=poa_global,
        temp_cell=cell_temp,
        pdc0=pdc0_w,
        gamma_pdc=gamma_pdc,
        temp_ref=25.0,
    )
    pdc0_inv_w = pac0_w / eta_inv
    ac = pvlib.inverter.pvwatts(pdc=dc, pdc0=pdc0_inv_w, eta_inv_nom=eta_inv)
    return (ac.clip(lower=0) / 1000.0).rename("ac_kw")
