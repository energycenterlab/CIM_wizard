from __future__ import annotations

from typing import Tuple, Dict, Any, List, Optional, Mapping
from datetime import datetime
import pandas as pd
import pvlib
import os
import math
import logging



#Constants and column names
BEAM_COL = "beam_clear_area_mean"
DIFF_COL = "diff_clear_area_mean"
TIME_COL_CLEAR = "timestamp_clear"

RSUN_DAYS: List[int] = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]
RSUN_START_HOUR = 4
RSUN_END_HOUR = 22
RSUN_STEP_MINUTES = 15

# Configurable safety parameters (defaults chosen conservatively)
# - K_CS_MAX: maximum allowed clear-sky index (real / clear) to avoid
#   non-physical amplification. Default ~1.2 allows modest cloud-enhanced
#   peaks while blocking extreme amplification.
DEFAULT_K_CS_MAX = 1.2

# - MIN_SOLAR_ELEVATION_DEG: below this apparent solar elevation (deg)
#   the clear-sky/airmass models and RSUN tilted-beam references lose
#   practical validity; we zero GTI below this elevation. Typical
#   values: 3.0 - 5.0 degrees. Default chosen: 3.0 deg.
DEFAULT_MIN_SOLAR_ELEVATION_DEG = 3.0


logger = logging.getLogger(__name__)
class RealSkySimError(Exception):
    pass
class RealSkySimInputError(RealSkySimError):
    pass
class RealSkySimDataError(RealSkySimError):
    pass


def load_epw_weather(path: str) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Library helper to read EPW weather files.
    Raises RealSkySimDataError on parse failures.
    """
    try:
        return pvlib.iotools.read_epw(path)
    except Exception as exc:
        raise RealSkySimDataError(
            {
                "error": "epw_read_failed",
                "message": "Could not parse EPW weather file.",
                "path": path,
                "details": str(exc),
            }
        ) from exc

#Mapping time → timestamp_clear
def _map_timestamp_to_timestamp_clear(
    *,
    timestamp_real: datetime,
) -> str:
    """
    Deterministic mapping from real timestamp to clear-sky snapshot.

    Mapping rule:
      - same solar hour
      - nearest available 15-min clear-sky snapshot
      - nearest typical-day (RSUN day)
    """
    ts = pd.Timestamp(timestamp_real)

    if ts.tzinfo is None:
        raise RealSkySimInputError(
            {
                "error": "timestamp_not_utc_aware",
                "message": "timestamp_real must be timezone-aware UTC.",
            }
        )
    # normalize to UTC before extracting hour/minute/doy
    ts = ts.tz_convert("UTC")


    # --- 1) Extract solar hour from timestamp ---
    hour = int(ts.hour)
    minute = int(ts.minute)

    # --- 2) Clamp to RSUN time window ---
    if hour < RSUN_START_HOUR:
        hour = RSUN_START_HOUR
        minute = 0
    elif hour > RSUN_END_HOUR:
        hour = RSUN_END_HOUR
        minute = 0

    # --- 3) Round to nearest 15-minute step ---
    step = RSUN_STEP_MINUTES
    minute = int(((minute + step / 2) // step) * step)

    # Handle overflow (e.g. 13:53 → 14:00)
    if minute == 60:
        minute = 0
        hour = min(hour + 1, RSUN_END_HOUR)

    # Enforce end-hour rule (22:00 only)
    if hour == RSUN_END_HOUR:
        minute = 0

    # --- 4) Map day-of-year to nearest RSUN typical day ---
    doy_real = int(ts.strftime("%j"))
    doy = min(RSUN_DAYS, key=lambda d: abs(d - doy_real))

    timestamp_clear = f"{doy}_{hour:02d}-{minute:02d}"

    logger.debug(
        "mapped timestamp_real_utc=%s (doy=%s) -> timestamp_clear=%s",
        ts.to_pydatetime(),
        doy_real,
        timestamp_clear,
    )

    return timestamp_clear

#Data access (hot + suitable areas)
_SUITABLE_AREAS_CACHE: Dict[str, pd.DataFrame] = {}
def _get_suitable_areas_df(path: str) -> pd.DataFrame:
    """
    Read suitable_areas.parquet once per process and reuse.
    This is a minimal performance fix for batch loops and Ray workers.
    """
    df = _SUITABLE_AREAS_CACHE.get(path)
    if df is None:
        df = pd.read_parquet(
            path,
            columns=["suitable_area_id", "latitude", "longitude", "effective_area_m2", "slope_mean", "aspect_mean"],
        )
        _SUITABLE_AREAS_CACHE[path] = df
    return df

def _load_hot_means_for_area_timestamp(
    *,
    hot_root: str,
    location: str,
    mapset: str,
    suitable_area_id: int,
    timestamp_clear: str,
) -> Tuple[float, float]:
    """
    Read hot clear-sky area means for one (suitable_area_id, timestamp_clear).

    Returns:
      (beam_clear_area_mean, diff_clear_area_mean)
    """
    part_path = _resolve_area_hot_part_path(
        hot_root=hot_root,
        location=location,
        mapset=mapset,
        suitable_area_id=suitable_area_id,
    )

    try:
        df = pd.read_parquet(part_path, columns=[TIME_COL_CLEAR, BEAM_COL, DIFF_COL])
    except Exception as e:
        logger.exception("failed reading hot parquet (path=%s)", part_path)
        raise RealSkySimDataError(
            {
                "error": "hot_parquet_read_failed",
                "message": "Failed to read hot parquet.",
                "path": part_path,
                "details": str(e),
            }
        )


    sub = df.loc[df[TIME_COL_CLEAR] == timestamp_clear, [BEAM_COL, DIFF_COL]]

    if sub.empty:
        logger.warning(
            "hot value not found (area=%s ts=%s path=%s)",
            suitable_area_id, timestamp_clear, part_path
        )
        raise RealSkySimDataError(
            {
                "error": "hot_value_not_found",
                "message": "No row found for this timestamp_clear in the hot dataset.",
                "suitable_area_id": suitable_area_id,
                "timestamp_clear": timestamp_clear,
                "path": part_path,
            }
        )

    if len(sub) > 1:
        uniq = sub.drop_duplicates()
        if len(uniq) == 1:
            logger.info(
                "duplicate hot rows detected but identical -> ignored (area=%s ts=%s count=%s path=%s)",
                suitable_area_id, timestamp_clear, int(len(sub)), part_path
            )
        else:
            logger.warning(
                "duplicate hot rows with DIFFERENT values -> keeping first (area=%s ts=%s count=%s unique=%s path=%s)",
                suitable_area_id, timestamp_clear, int(len(sub)), int(len(uniq)), part_path
            )

    row = sub.iloc[0]
    return float(row[BEAM_COL]), float(row[DIFF_COL])

#Helpers for reading hot dataset and weather dataset
def _resolve_area_hot_part_path(
    *,
    hot_root: str,
    location: str,
    mapset: str,
    suitable_area_id: int,
) -> str:
    """
    Resolve:
      <hot_root>/<location>/<mapset>/suitable_area_id-<id>/part-*.parquet
    Backward compatible fallback: legacy part.parquet
    """
    candidate_dirs = [
        os.path.join(hot_root, location, mapset, f"suitable_area_id-{suitable_area_id}"),
        os.path.join(hot_root, location, mapset, f"suitable_area_id={suitable_area_id}"),
    ]

    for area_dir in candidate_dirs:
        part_files: List[str] = []
        if os.path.isdir(area_dir):
            part_files = sorted(
                [
                    os.path.join(area_dir, fn)
                    for fn in os.listdir(area_dir)
                    if fn.startswith("part-") and fn.endswith(".parquet")
                ]
            )

        if part_files:
            if len(part_files) > 1:
                logger.warning(
                    "multiple hot part files found for area=%s, using first sorted file=%s",
                    suitable_area_id,
                    part_files[0],
                )
            logger.debug("resolved hot part path: %s", part_files[0])
            return part_files[0]

        legacy_part_path = os.path.join(area_dir, "part.parquet")
        if os.path.isfile(legacy_part_path):
            logger.debug("resolved legacy hot part path: %s", legacy_part_path)
            return legacy_part_path

    logger.warning("hot part file not found (area=%s dirs=%s)", suitable_area_id, candidate_dirs)
    raise RealSkySimDataError(
        {
            "error": "hot_part_not_found",
            "message": "Hot dataset part-*.parquet not found for this suitable_area_id.",
            "suitable_area_id": suitable_area_id,
            "expected_dir": area_dir,
        }
    )

#PV sizing + PVSimulator
#PV sizing + model parameters
GAMMA_PDC = -0.003  # 1/C
TEMP_MODEL = "sapm"  # "sapm" or "pvsyst"
# --- pvlib temperature presets (from pvlib docs) ---
SAPM_PRESETS = {
    # key: (module, mounting)
    "glass_glass__open_rack": {"a": -3.47, "b": -0.0594, "deltaT": 3.0},
    "glass_glass__close_mount": {"a": -2.98, "b": -0.0471, "deltaT": 1.0},
    "glass_polymer__open_rack": {"a": -3.56, "b": -0.0750, "deltaT": 3.0},
    "glass_polymer__insulated_back": {"a": -2.81, "b": -0.0455, "deltaT": 0.0},
}
PVSYST_PRESETS = {
    "freestanding": {"u_c": 29.0, "u_v": 0.0},
    "insulated": {"u_c": 15.0, "u_v": 0.0},
    "semi_integrated": {"u_c": 20.0, "u_v": 0.0},
}

DEFAULT_TEMP_MODEL = "sapm"
DEFAULT_SAPM_CLASS = "glass_polymer__open_rack"
DEFAULT_PVSYST_CLASS = "freestanding"

def _resolve_temp_preset(*, temp_model: str, temp_class: Optional[str]) -> Tuple[str, str, Dict[str, float]]:
    """
    Resolve temperature model preset using pvlib documented parameter tables.

    Returns:
      (temp_model_normalized, temp_class_resolved, params_dict)
    """
    model = (temp_model or DEFAULT_TEMP_MODEL).strip().lower()

    if model == "sapm":
        cls = temp_class or DEFAULT_SAPM_CLASS
        if cls not in SAPM_PRESETS:
            raise RealSkySimInputError(
                {
                    "error": "invalid_temp_class",
                    "message": "Invalid SAPM temperature class.",
                    "temp_model": model,
                    "temp_class": cls,
                    "allowed_classes": sorted(SAPM_PRESETS.keys()),
                },
            )
        return model, cls, SAPM_PRESETS[cls]

    if model == "pvsyst":
        cls = temp_class or DEFAULT_PVSYST_CLASS
        if cls not in PVSYST_PRESETS:
            raise RealSkySimInputError(
                {
                    "error": "invalid_temp_class",
                    "message": "Invalid PVSyst temperature class.",
                    "temp_model": model,
                    "temp_class": cls,
                    "allowed_classes": sorted(PVSYST_PRESETS.keys()),
                },
            )
        return model, cls, PVSYST_PRESETS[cls]

    raise RealSkySimInputError(
        {
            "error": "unsupported_temp_model",
            "message": "temp_model must be 'sapm' or 'pvsyst'.",
            "temp_model": model,
            "allowed_models": ["sapm", "pvsyst"],
        },
    )

def _safe_ratio(numer: float, denom: float) -> float:
    """
    Safe ratio for clear-sky scaling.
    Returns 0.0 for nighttime or near-zero denominators, NaN/inf, or negative ratios.
    """
    # Near-zero or invalid denominator -> zero power (nighttime / sunrise / sunset)
    EPS_IRR = 10.0  # W/m^2, physical threshold for irradiance

    if denom is None or denom <= EPS_IRR:
        return 0.0

    r = numer / denom

    if not math.isfinite(r):
        return 0.0

    if r < 0:
        return 0.0

    return float(r)

#Simulator construction + caching
_PV_SIM_CACHE: Dict[str, "PVSimulator"] = {}
def _pv_sim_cache_key(
    *,
    suitable_areas_parquet_path: str,
    hot_root: str,
    location: str,
    mapset: str,
    suitable_area_id: int,
    power_density_W_per_m2: float,
    output_mode: str,
    dc_ac_ratio: float,
    eta_inv_nom: float,
    eta_inv_ref: float,
    gamma_pdc: float,
    temp_model: str,
    temp_class: Optional[str],
    k_cs_max: float,
    min_solar_elevation_deg: float,

) -> str:
    def f(x: float) -> str:
        # stable float formatting
        return f"{float(x):.6f}"

    return (
        f"{suitable_areas_parquet_path}|{hot_root}|{location}|{mapset}|"
        f"{int(suitable_area_id)}|pd={f(power_density_W_per_m2)}|"
        f"mode={str(output_mode).strip().lower()}|r={f(dc_ac_ratio)}|"
        f"etaN={f(eta_inv_nom)}|etaR={f(eta_inv_ref)}|"
        f"gamma={f(gamma_pdc)}|"
        f"tempModel={str(temp_model).lower()}|"
        f"tempClass={str(temp_class)}|"
        f"kcs={f(k_cs_max)}|"
        f"minElev={f(min_solar_elevation_deg)}|"

    )

def get_pv_simulator(
    *,
    suitable_areas_parquet_path: str,
    hot_root: str,
    location: str,
    mapset: str,
    suitable_area_id: int,
    power_density_W_per_m2: float,
    output_mode: str,
    dc_ac_ratio: float,
    eta_inv_nom: float,
    eta_inv_ref: float,
    temp_model: str,
    temp_class: Optional[str],
    gamma_pdc: float = GAMMA_PDC,
    k_cs_max: float = DEFAULT_K_CS_MAX,
    min_solar_elevation_deg: float = DEFAULT_MIN_SOLAR_ELEVATION_DEG,
) -> PVSimulator:

    """
    Returns cached PVSimulator instance per process (Ray worker process safe).

    Step 10 (library-only):
      - No FastAPI exceptions here.
      - Any errors propagate as standard Python exceptions from PVSimulator.
    """

    # ---- normalize inputs to avoid duplicate cache entries ----
    output_mode_norm = str(output_mode).strip().lower()
    suitable_area_id_int = int(suitable_area_id)

    power_density = float(power_density_W_per_m2)
    dc_ac_ratio_f = float(dc_ac_ratio)
    eta_inv_nom_f = float(eta_inv_nom)
    eta_inv_ref_f = float(eta_inv_ref)
    gamma_pdc_f = float(gamma_pdc)
    k_cs_max_f = float(k_cs_max)
    min_solar_elevation_deg_f = float(min_solar_elevation_deg)
    temp_model_norm = str(temp_model).strip().lower()
    temp_class_norm = temp_class.strip() if isinstance(temp_class, str) and temp_class.strip() else None

    key = _pv_sim_cache_key(
        suitable_areas_parquet_path=str(suitable_areas_parquet_path),
        hot_root=str(hot_root),
        location=str(location),
        mapset=str(mapset),
        suitable_area_id=suitable_area_id_int,
        power_density_W_per_m2=power_density,
        output_mode=output_mode_norm,
        dc_ac_ratio=dc_ac_ratio_f,
        eta_inv_nom=eta_inv_nom_f,
        eta_inv_ref=eta_inv_ref_f,
        gamma_pdc=gamma_pdc_f,
        temp_model=temp_model_norm,
        temp_class=temp_class_norm,
        k_cs_max=k_cs_max_f,
        min_solar_elevation_deg=min_solar_elevation_deg_f,
    )

    sim = _PV_SIM_CACHE.get(key)
    if sim is not None:
        return sim

    try:
        sim = PVSimulator(
            suitable_areas_parquet_path=str(suitable_areas_parquet_path),
            hot_root=str(hot_root),
            location=str(location),
            mapset=str(mapset),
            suitable_area_id=suitable_area_id_int,
            power_density_W_per_m2=power_density,
            output_mode=output_mode_norm,
            dc_ac_ratio=dc_ac_ratio_f,
            eta_inv_nom=eta_inv_nom_f,
            eta_inv_ref=eta_inv_ref_f,
            gamma_pdc=gamma_pdc_f,
            temp_model=temp_model_norm,
            temp_class=temp_class_norm,
            k_cs_max=k_cs_max_f,
            min_solar_elevation_deg=min_solar_elevation_deg_f,
        )
    except Exception as e:
        # add context for debugging in batch/cosim runs (still library-only)
        raise RealSkySimError(
            "failed creating PVSimulator",
        ) from e

    _PV_SIM_CACHE[key] = sim
    return sim

#Simulation core

class PVSimulator:
    """
    PV simulation for one suitable area.
      - One instance per suitable_area_id
      - Constructor stores only static per-area state
      - do_step() does all time-dependent computations
      - DC always, AC only if output_mode == "dc_ac"
    """

    def __init__(
        self,
        *,
        suitable_areas_parquet_path: str,
        hot_root: str,
        location: str,
        mapset: str,
        suitable_area_id: int,
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
        clearsky_model: str = "ineichen",
        temp_model: str,
        temp_class: Optional[str],
        gamma_pdc: float = GAMMA_PDC,
        k_cs_max: float = DEFAULT_K_CS_MAX,
        min_solar_elevation_deg: float = DEFAULT_MIN_SOLAR_ELEVATION_DEG,
    ) -> None:
        self.suitable_areas_parquet_path = suitable_areas_parquet_path
        self.hot_root = hot_root
        self.location_name = location
        self.mapset_name = mapset
        self.suitable_area_id = int(suitable_area_id)

        if not os.path.isfile(suitable_areas_parquet_path):
            raise RealSkySimDataError(
                {"error": "suitable_areas_not_found", "path": suitable_areas_parquet_path},
            )

        df_area = _get_suitable_areas_df(suitable_areas_parquet_path)
        sub = df_area.loc[df_area["suitable_area_id"] == self.suitable_area_id]
        if sub.empty:
            raise RealSkySimDataError(
                {
                    "error": "suitable_area_id_not_found",
                    "suitable_area_id": self.suitable_area_id,
                    "path": suitable_areas_parquet_path,
                }
            )
        area = sub.iloc[0]

        self.latitude = float(area["latitude"])
        self.longitude = float(area["longitude"])
        self.effective_area_m2 = float(area["effective_area_m2"])
        self.slope_mean = float(area["slope_mean"])
        self.aspect_mean = float(area["aspect_mean"])

        if power_density_W_per_m2 <= 0:
            raise RealSkySimInputError({"error": "invalid_power_density", "value": power_density_W_per_m2})

        self.power_density_W_per_m2 = float(power_density_W_per_m2)
        self.pdc0_W = float(self.effective_area_m2) * float(self.power_density_W_per_m2)

        self.output_mode = str(output_mode).strip().lower()
        if self.output_mode not in {"dc", "dc_ac"}:
            raise RealSkySimInputError({"error": "invalid_output_mode", "value": output_mode})

        self.dc_ac_ratio = float(dc_ac_ratio)
        self.eta_inv_nom = float(eta_inv_nom)
        self.eta_inv_ref = float(eta_inv_ref)

        if self.output_mode == "dc_ac":
            if self.dc_ac_ratio <= 0:
                raise RealSkySimInputError(
                    {
                        "error": "invalid_dc_ac_ratio",
                        "value": dc_ac_ratio,
                    }
                )

            if self.eta_inv_nom <= 0 or self.eta_inv_nom > 1.0:
                raise RealSkySimInputError(
                    {
                        "error": "invalid_eta_inv_nom",
                        "value": eta_inv_nom,
                    }
                )

            if self.eta_inv_ref <= 0 or self.eta_inv_ref > 1.0:
                raise RealSkySimInputError(
                    {
                        "error": "invalid_eta_inv_ref",
                        "value": eta_inv_ref,
                    }
                )

            self.pac0_W = float(self.pdc0_W) / float(self.dc_ac_ratio)

        else:
            self.pac0_W = None

        #pvlib Location
        self.pv_location = pvlib.location.Location(
            latitude=self.latitude,
            longitude=self.longitude,
            tz="UTC",
        )

        self.clearsky_model = str(clearsky_model).strip().lower()
        if not self.clearsky_model:
            raise RealSkySimInputError(
                {
                    "error": "invalid_clearsky_model",
                    "value": clearsky_model,
                }
            )

        self.gamma_pdc = float(gamma_pdc)

        # Configurable safety parameters
        self.k_cs_max = None if k_cs_max is None else float(k_cs_max)
        self.min_solar_elevation_deg = float(min_solar_elevation_deg)

        self.temp_model, self.temp_class, self.temp_params = _resolve_temp_preset(
            temp_model=temp_model,
            temp_class=temp_class,
        )

        if self.temp_model not in {"sapm", "pvsyst"}:
            raise RealSkySimInputError(
                {
                    "error": "unsupported_temp_model",
                    "temp_model": self.temp_model,
                }
            )


    def _parse_weather_values(self, weather: Mapping[str, Any]) -> Dict[str, float]:
        if not isinstance(weather, Mapping):
            raise RealSkySimInputError(
                {
                    "error": "invalid_weather_payload",
                    "message": "weather must be a mapping with keys dni, dhi, temp_air, wind_speed.",
                }
            )

        required = ("dni", "dhi", "temp_air", "wind_speed")
        missing = [k for k in required if k not in weather]
        if missing:
            raise RealSkySimInputError(
                {
                    "error": "missing_weather_fields",
                    "missing": missing,
                }
            )
        try:
            return {
                "dni": float(weather["dni"]),
                "dhi": float(weather["dhi"]),
                "temp_air": float(weather["temp_air"]),
                "wind_speed": float(weather["wind_speed"]),
            }
        except (TypeError, ValueError) as exc:
            raise RealSkySimInputError(
                {
                    "error": "invalid_weather_fields",
                    "message": "weather fields must be numeric values.",
                }
            ) from exc

    def do_step(
        self,
        *,
        timestamp: datetime,
        weather: Optional[Mapping[str, Any]] = None,
        dni_real: Optional[float] = None,
        dhi_real: Optional[float] = None,
        temp_air: Optional[float] = None,
        wind_speed: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Run one deterministic PV step for a UTC timestamp.

        Preferred API:
          do_step(timestamp=<aware datetime>, weather={"dni": ..., "dhi": ..., "temp_air": ..., "wind_speed": ...})
        """
        # 1) Enforce timestamp
        if timestamp.tzinfo is None:
            raise RealSkySimInputError(
                {
                    "error": "timestamp_not_utc_aware",
                    "message": "timestamp must be UTC-aware",
                }
            )

        ts_utc = pd.Timestamp(timestamp).tz_convert("UTC")
        if weather is None:
            weather = {
                "dni": dni_real,
                "dhi": dhi_real,
                "temp_air": temp_air,
                "wind_speed": wind_speed,
            }
        step_weather = self._parse_weather_values(weather)


        # 2) clear-sky reference
        cs = self.pv_location.get_clearsky(pd.DatetimeIndex([ts_utc]), model=self.clearsky_model)
        dni_clear = float(cs["dni"].iloc[0])
        dhi_clear = float(cs["dhi"].iloc[0])

        # 2.5) solar position check: avoid applying RSUN area means when the sun is below horizon
        solar_position = self.pv_location.get_solarposition(pd.DatetimeIndex([ts_utc]))
        apparent_elevation = float(solar_position["apparent_elevation"].iloc[0])

        # 3) scaling factors
        k_dir = _safe_ratio(step_weather["dni"], dni_clear)
        k_diff = _safe_ratio(step_weather["dhi"], dhi_clear)

        # 3.1) Physical cap on clear-sky index to avoid non-physical amplification
        # Default controlled by self.k_cs_max (configurable). Values >~1.2 are
        # allowed to pass as modest cloud enhancements, larger values are
        # suspicious and likely due to reference inconsistencies.
        if self.k_cs_max is not None and self.k_cs_max > 0:
            k_dir = float(min(k_dir, self.k_cs_max))
            k_diff = float(min(k_diff, self.k_cs_max))

        # 4) map real time → clear-sky snapshot key
        timestamp_clear = _map_timestamp_to_timestamp_clear(timestamp_real=ts_utc.to_pydatetime())

        # Use a configurable solar-elevation floor (deg) to disable GTI
        # when the sun is too low for the clear-sky and RSUN tiled references
        # to remain physically meaningful.
        if apparent_elevation <= float(self.min_solar_elevation_deg):
            beam_clear_area_mean = 0.0
            diff_clear_area_mean = 0.0
            gti_area = 0.0
        else:
            # 5) load hot means
            beam_clear_area_mean, diff_clear_area_mean = _load_hot_means_for_area_timestamp(
                hot_root=self.hot_root,
                location=self.location_name,
                mapset=self.mapset_name,
                suitable_area_id=self.suitable_area_id,
                timestamp_clear=timestamp_clear,
            )

            # 6) GTI on area plane
            beam_real = float(beam_clear_area_mean) * k_dir
            diff_real = float(diff_clear_area_mean) * k_diff
            gti_area = beam_real + diff_real

        # 7) cell temperature (pvlib)
        if self.temp_model == "sapm":
            temp_cell_c = float(
                pvlib.temperature.sapm_cell(
                    poa_global=gti_area,
                    temp_air=step_weather["temp_air"],
                    wind_speed=step_weather["wind_speed"],
                    a=float(self.temp_params["a"]),
                    b=float(self.temp_params["b"]),
                    deltaT=float(self.temp_params["deltaT"]),
                )
            )
        elif self.temp_model == "pvsyst":
            temp_cell_c = float(
                pvlib.temperature.pvsyst_cell(
                    poa_global=gti_area,
                    temp_air=step_weather["temp_air"],
                    wind_speed=step_weather["wind_speed"],
                    u_c=float(self.temp_params["u_c"]),
                    u_v=float(self.temp_params["u_v"]),
                )
            )
        else:
            raise RealSkySimInputError(
                {
                    "error": "unsupported_temp_model",
                    "temp_model": self.temp_model,
                }
            )


        # 8) PVWatts DC (always)
        pdc_w = float(
            pvlib.pvsystem.pvwatts_dc(
                effective_irradiance=gti_area,
                temp_cell=temp_cell_c,
                pdc0=float(self.pdc0_W),
                gamma_pdc=float(self.gamma_pdc),
                temp_ref=25.0,
            )
        )

        # 9) PVWatts AC (optional)
        pac_w: Optional[float] = None
        if self.output_mode == "dc_ac":
            pac_w = float(
                pvlib.inverter.pvwatts(
                    pdc_w,
                    pdc0=float(self.pac0_W),
                    eta_inv_nom=float(self.eta_inv_nom),
                    eta_inv_ref=float(self.eta_inv_ref),
                )
            )

        result: Dict[str, Any] = {
            "suitable_area_id": self.suitable_area_id,

            "timestamp_real": ts_utc.isoformat(),
            "timestamp_clear": timestamp_clear,

            "latitude": self.latitude,
            "longitude": self.longitude,
            "slope_mean": self.slope_mean,
            "aspect_mean": self.aspect_mean,
            "effective_area_m2": self.effective_area_m2,

            "dni_clear": dni_clear,
            "dhi_clear": dhi_clear,
            "k_dir": float(k_dir),
            "k_diff": float(k_diff),
            "beam_clear_area_mean": float(beam_clear_area_mean),
            "diff_clear_area_mean": float(diff_clear_area_mean),
            "gti_area": float(gti_area),

            "temp_model": self.temp_model,
            "temp_class": self.temp_class,
            "temp_cell": float(temp_cell_c),

            "power_density_W_per_m2": float(self.power_density_W_per_m2),
            "gamma_pdc": float(self.gamma_pdc),

            "pdc0_w": float(self.pdc0_W),
            "p_dc_w": float(pdc_w),

            "output_mode": self.output_mode,

            # QA/debug
            "dni_real": step_weather["dni"],
            "dhi_real": step_weather["dhi"],
            "temp_air": step_weather["temp_air"],
            "wind_speed": step_weather["wind_speed"],
        }

        if self.output_mode == "dc_ac":
            result.update(
                {
                    "dc_ac_ratio": float(self.dc_ac_ratio),
                    "eta_inv_nom": float(self.eta_inv_nom),
                    "eta_inv_ref": float(self.eta_inv_ref),
                    "pac0_w": float(self.pac0_W),
                    "p_ac_w": float(pac_w),
                }
            )

        return result
