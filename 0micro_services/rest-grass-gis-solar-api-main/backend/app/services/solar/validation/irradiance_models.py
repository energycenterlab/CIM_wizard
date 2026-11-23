from __future__ import annotations

from typing import Tuple

import numpy as np
import pandas as pd
import pvlib

DHI_MAX = 1000.0


def compute_clearsky_threshold(
    *,
    df: pd.DataFrame,
    site: pvlib.location.Location,
    ghi_col: str,
    dni_col: str,
    dhi_col: str,
    clearsky_model: str,
    elevation_min_deg: float,
) -> pd.DataFrame:
    """
    Adds GHI_clear, DNI_clear, DHI_clear, kb, kd columns.
    df.index must be a UTC-aware DatetimeIndex.

    kb/kd rule (Reno, Hansen & Stein 2012, SAND2012-2389):
      - NaN only when an input is missing
      - if sun elevation <= elevation_min_deg or clear-sky is 0 -> 0
      - otherwise the real ratio
    """
    idx = df.index
    clear_sky = site.get_clearsky(idx, model=clearsky_model)
    solar_position = site.get_solarposition(idx)
    elevation = solar_position["elevation"].to_numpy()

    out = df.copy()
    out["GHI_clear"] = np.round(clear_sky["ghi"].to_numpy(), 4)
    out["DNI_clear"] = np.round(clear_sky["dni"].to_numpy(), 4)
    out["DHI_clear"] = np.round(clear_sky["dhi"].to_numpy(), 4)

    dni_real = pd.to_numeric(out[dni_col], errors="coerce").to_numpy()
    dhi_real = pd.to_numeric(out[dhi_col], errors="coerce").to_numpy()

    out["kb"] = np.round(
        _clear_sky_index(dni_real, out["DNI_clear"].to_numpy(), elevation, elevation_min_deg), 6
    )
    out["kd"] = np.round(
        _clear_sky_index(dhi_real, out["DHI_clear"].to_numpy(), elevation, elevation_min_deg), 6
    )
    return out


def _clear_sky_index(
    real_values: np.ndarray,
    clear_values: np.ndarray,
    sun_elevation: np.ndarray,
    elevation_min_deg: float,
) -> np.ndarray:
    real_values = np.asarray(real_values, dtype=float)
    clear_values = np.asarray(clear_values, dtype=float)
    sun_elevation = np.asarray(sun_elevation, dtype=float)
    result = np.full(len(real_values), np.nan)
    have_both = np.isfinite(real_values) & np.isfinite(clear_values)
    sun_up_enough = have_both & (sun_elevation > elevation_min_deg) & (clear_values > 0)
    too_low = have_both & ~sun_up_enough
    result[too_low] = 0.0
    result[sun_up_enough] = real_values[sun_up_enough] / clear_values[sun_up_enough]
    return result


def compute_irradiance_models(
    *,
    df: pd.DataFrame,
    site: pvlib.location.Location,
    ghi_col: str,
    dni_col: str,
    dhi_col: str,
    clearsky_model: str,
) -> pd.DataFrame:
    """
    Adds, for every timestamp:
      model1_ghi_computed                                  (closure: measured DNI+DHI -> GHI)
      model2_{disc,dirint,dirindex,erbs}_dni_computed        (decomposition: measured GHI -> DNI)
      model2_{disc,dirint,dirindex,erbs}_dhi_computed        (decomposition: measured GHI -> DHI)

    Requires df.index to be a UTC-aware DatetimeIndex. Reuses GHI_clear/DNI_clear from
    compute_clearsky_threshold() if already present (falls back to computing them here).
    """
    idx = df.index
    out = df.copy()

    ghi = pd.to_numeric(out[ghi_col], errors="coerce")
    dni = pd.to_numeric(out[dni_col], errors="coerce")
    dhi = pd.to_numeric(out[dhi_col], errors="coerce")

    sp = site.get_solarposition(idx)
    zenith = sp["apparent_zenith"]

    if "GHI_clear" in out.columns and "DNI_clear" in out.columns:
        ghi_clear = pd.to_numeric(out["GHI_clear"], errors="coerce")
        dni_clear = pd.to_numeric(out["DNI_clear"], errors="coerce")
    else:
        cs = site.get_clearsky(idx, model=clearsky_model)
        ghi_clear, dni_clear = cs["ghi"], cs["dni"]

    # ---- MODEL 1: closure -> compute GHI only ----
    m1 = pvlib.irradiance.complete_irradiance(solar_zenith=zenith, dni=dni, dhi=dhi, ghi=None)
    out["model1_ghi_computed"] = np.round(np.clip(m1["ghi"].values, 0, None), 4)

    # ---- MODEL 2: decomposition -> compute DNI & DHI only ----
    dni_clear_arr = np.asarray(dni_clear, dtype=float)

    def clean_dni(s: pd.Series) -> pd.Series:
        series = pd.to_numeric(
            pd.Series(s),
            errors="coerce",
        ).replace([np.inf, -np.inf], np.nan)

        values = series.to_numpy(dtype=float)
        clear_values = np.asarray(dni_clear_arr, dtype=float)

        cleaned = np.full(values.shape, np.nan, dtype=float)

        valid = np.isfinite(values) & np.isfinite(clear_values)

        cleaned[valid] = np.clip(
            values[valid],
            0.0,
            clear_values[valid],
        )

        return pd.Series(cleaned, index=series.index)

    def clean_dhi(s: pd.Series) -> pd.Series:
        series = pd.to_numeric(
            pd.Series(s),
            errors="coerce",
        ).replace([np.inf, -np.inf], np.nan)

        values = series.to_numpy(dtype=float)
        cleaned = np.full(values.shape, np.nan, dtype=float)

        valid = np.isfinite(values)

        cleaned[valid] = np.where(
            (values[valid] >= 0.0)
            & (values[valid] <= DHI_MAX),
            values[valid],
            0.0,
        )

        return pd.Series(cleaned, index=series.index)

    def dhi_from_dni(ghi_: pd.Series, dni_: pd.Series, zenith_: pd.Series) -> pd.Series:
        out_ = pvlib.irradiance.complete_irradiance(solar_zenith=zenith_, ghi=ghi_, dni=dni_, dhi=None)
        return out_["dhi"]

    disc_dni = pvlib.irradiance.disc(ghi, zenith, idx)["dni"]
    dirint_dni = pvlib.irradiance.dirint(ghi, zenith, idx)
    dirindex_dni = pvlib.irradiance.dirindex(ghi, ghi_clear, dni_clear, zenith, idx)
    erbs = pvlib.irradiance.erbs(ghi, zenith, idx)

    for name, dni_dec in [("disc", disc_dni), ("dirint", dirint_dni), ("dirindex", dirindex_dni)]:
        dni_dec = clean_dni(dni_dec)
        dhi_dec = clean_dhi(dhi_from_dni(ghi, dni_dec, zenith))
        out[f"model2_{name}_dni_computed"] = np.round(dni_dec.values, 4)
        out[f"model2_{name}_dhi_computed"] = np.round(dhi_dec.values, 4)

    out["model2_erbs_dni_computed"] = np.round(clean_dni(erbs["dni"]).values, 4)
    out["model2_erbs_dhi_computed"] = np.round(clean_dhi(erbs["dhi"]).values, 4)

    return out


MODEL_NAMES: Tuple[str, ...] = ("model1", "model2_disc", "model2_dirint", "model2_dirindex", "model2_erbs")


def build_triplets(*, ghi_col: str, dni_col: str, dhi_col: str) -> dict[str, Tuple[str, str, str]]:
    """Maps each of the 5 models to the (ghi_col, dni_col, dhi_col) to feed the PV chain."""
    return {
        "model1": ("model1_ghi_computed", dni_col, dhi_col),
        "model2_disc": (ghi_col, "model2_disc_dni_computed", "model2_disc_dhi_computed"),
        "model2_dirint": (ghi_col, "model2_dirint_dni_computed", "model2_dirint_dhi_computed"),
        "model2_dirindex": (ghi_col, "model2_dirindex_dni_computed", "model2_dirindex_dhi_computed"),
        "model2_erbs": (ghi_col, "model2_erbs_dni_computed", "model2_erbs_dhi_computed"),
    }
