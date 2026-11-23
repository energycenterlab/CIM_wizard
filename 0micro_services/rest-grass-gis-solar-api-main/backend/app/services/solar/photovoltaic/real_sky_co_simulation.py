"""
Co-simulation PV runner contract.

Batch mode handles weather file parsing, timestamp_format/timezone handling, and
15-minute resampling before simulation.

Co-simulation is step-based. The orchestrator provides one timestamp and one
weather payload per step. This module requires timezone-aware timestamps and
normalizes them to UTC internally. Naive timestamps are rejected.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime
import pandas as pd
import logging
from backend.app.core.pv_simulator import PVSimulator, RealSkySimError
from backend.app.services.solar.photovoltaic.real_sky_co_simulation_support import RealSkyCoSimulationSupport

logger = logging.getLogger(__name__)


class RealSkyCoSimulationService:
    def __init__(self, *, support: Optional[RealSkyCoSimulationSupport] = None) -> None:
        self._support = support or RealSkyCoSimulationSupport(logger=logger)

    def run_step(
        self,
        *,
        suitable_areas_parquet_path: Optional[str] = None,
        suitable_areas_root: Optional[str] = None,
        hot_root: str,
        location: str,
        mapset: str,
        suitable_area_id: int,
        timestamp: datetime,
        dni_real: float,
        dhi_real: float,
        temp_air: float,
        wind_speed: float,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
        simulator: Optional[PVSimulator] = None,
    ) -> Dict[str, Any]:
        ts_utc = self._normalize_timestamp_utc(timestamp=timestamp, log_context="run_cosim_step")

        output_mode_norm = self._support.normalize_output_params(
            power_density_W_per_m2=power_density_W_per_m2,
            output_mode=output_mode,
            dc_ac_ratio=dc_ac_ratio,
            eta_inv_nom=eta_inv_nom,
            eta_inv_ref=eta_inv_ref,
        )

        try:
            sim = simulator or self._support.build_simulator(
                suitable_areas_parquet_path=suitable_areas_parquet_path,
                suitable_areas_root=suitable_areas_root,
                hot_root=hot_root,
                location=location,
                mapset=mapset,
                suitable_area_id=int(suitable_area_id),
                power_density_W_per_m2=float(power_density_W_per_m2),
                output_mode=output_mode_norm,
                dc_ac_ratio=float(dc_ac_ratio),
                eta_inv_nom=float(eta_inv_nom),
                eta_inv_ref=float(eta_inv_ref),
                temp_model=str(temp_model),
                temp_class=temp_class,
            )

            out = sim.do_step(
                timestamp=ts_utc,
                weather={
                    "dni": float(dni_real),
                    "dhi": float(dhi_real),
                    "temp_air": float(temp_air),
                    "wind_speed": float(wind_speed),
                },
            )

            out["timestamp_real_input"] = ts_utc.isoformat()
            out["output_mode"] = output_mode_norm
            return out

        except (ValueError, FileNotFoundError, KeyError):
            raise
        except Exception as e:
            raise RealSkySimError("run_cosim_step failed") from e

    def run_step_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        suitable_area_id: int,
        timestamp: datetime,
        dni_real: float,
        dhi_real: float,
        temp_air: float,
        wind_speed: float,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        System10 helper:
          resolve suitable_areas + hot_root from Valkey by (user_id, session_id),
          then run one co-sim step.
        """
        ctx = self._support.resolve_cosim_context_from_valkey(user_id=user_id, session_id=session_id)
        return self.run_step(
            suitable_areas_root=ctx.get("suitable_areas_root"),
            suitable_areas_parquet_path=ctx.get("suitable_areas_parquet_path"),
            hot_root=ctx["hot_root"],
            location=ctx["location"],
            mapset=ctx["mapset"],
            suitable_area_id=int(suitable_area_id),
            timestamp=timestamp,
            dni_real=float(dni_real),
            dhi_real=float(dhi_real),
            temp_air=float(temp_air),
            wind_speed=float(wind_speed),
            power_density_W_per_m2=float(power_density_W_per_m2),
            output_mode=str(output_mode),
            dc_ac_ratio=float(dc_ac_ratio),
            eta_inv_nom=float(eta_inv_nom),
            eta_inv_ref=float(eta_inv_ref),
            temp_model=str(temp_model),
            temp_class=temp_class,
        )

    def run_step_parallel(
        self,
        *,
        suitable_areas_parquet_path: Optional[str] = None,
        suitable_areas_root: Optional[str] = None,
        hot_root: str,
        location: str,
        mapset: str,
        suitable_area_ids: List[int],
        timestamp: datetime,
        weather_by_area: Dict[int, Dict[str, float]],
        ray_num_cpus: Optional[int] = None,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
        result_format: str = "list",
        simulators_by_area: Optional[Dict[int, PVSimulator]] = None,
    ) -> List[Dict[str, Any]] | Dict[int, Dict[str, Any]]:
        """
        Co-simulation stepping (library-only):
          - Orchestrator owns the clock and provides weather values each step.
          - Wrappers only map external weather values to simulator.do_step().
        """
        if not suitable_area_ids:
            return {} if str(result_format).strip().lower() == "by_area" else []

        output_mode_norm = self._support.normalize_output_params(
            power_density_W_per_m2=power_density_W_per_m2,
            output_mode=output_mode,
            dc_ac_ratio=dc_ac_ratio,
            eta_inv_nom=eta_inv_nom,
            eta_inv_ref=eta_inv_ref,
        )
        temp_model_norm, temp_class_norm = self._support.normalize_temp_params(
            temp_model=temp_model,
            temp_class=temp_class,
        )

        ts_utc = self._normalize_timestamp_utc(timestamp=timestamp, log_context="cosim_step_parallel")

        if ray_num_cpus is not None:
            logger.info(
                "cosim_step_parallel uses shared in-process PV simulators; ray_num_cpus is ignored.",
                extra={"ray_num_cpus": ray_num_cpus},
            )

        local_simulators: Dict[int, PVSimulator] = simulators_by_area or {}
        if simulators_by_area is None:
            for area_id in suitable_area_ids:
                area_key = int(area_id)
                local_simulators[area_key] = self._support.build_simulator(
                    suitable_areas_parquet_path=suitable_areas_parquet_path,
                    suitable_areas_root=suitable_areas_root,
                    hot_root=hot_root,
                    location=location,
                    mapset=mapset,
                    suitable_area_id=area_key,
                    power_density_W_per_m2=float(power_density_W_per_m2),
                    output_mode=output_mode_norm,
                    dc_ac_ratio=float(dc_ac_ratio),
                    eta_inv_nom=float(eta_inv_nom),
                    eta_inv_ref=float(eta_inv_ref),
                    temp_model=temp_model_norm,
                    temp_class=temp_class_norm,
                )

        results: List[Dict[str, Any]] = []
        for area_id in suitable_area_ids:
            w = weather_by_area.get(int(area_id))
            if not w:
                continue

            area_key = int(area_id)
            sim = local_simulators[area_key]
            out = sim.do_step(
                timestamp=ts_utc,
                weather={
                    "dni": float(w["dni"]),
                    "dhi": float(w["dhi"]),
                    "temp_air": float(w["temp_air"]),
                    "wind_speed": float(w["wind_speed"]),
                    "_weather_source": "cosim_inline",
                    "_matched_by": "orchestrator",
                },
            )
            out["timestamp_real_input"] = ts_utc.isoformat()
            out["output_mode"] = output_mode_norm
            results.append(out)

        return self._format_parallel_results(results=results, result_format=result_format)

    def run_step_parallel_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        suitable_area_ids: List[int],
        timestamp: datetime,
        weather_by_area: Dict[int, Dict[str, float]],
        ray_num_cpus: Optional[int] = None,
        power_density_W_per_m2: float = 180.0,
        output_mode: str = "dc_ac",
        dc_ac_ratio: float = 1.2,
        eta_inv_nom: float = 0.96,
        eta_inv_ref: float = 0.9637,
        temp_model: str = "sapm",
        temp_class: Optional[str] = None,
        result_format: str = "list",
    ) -> List[Dict[str, Any]] | Dict[int, Dict[str, Any]]:
        """
        System10 helper:
          resolve suitable_areas + hot_root from Valkey by (user_id, session_id),
          then run parallel co-sim step.
        """
        ctx = self._support.resolve_cosim_context_from_valkey(user_id=user_id, session_id=session_id)
        return self.run_step_parallel(
            suitable_areas_root=ctx.get("suitable_areas_root"),
            suitable_areas_parquet_path=ctx.get("suitable_areas_parquet_path"),
            hot_root=ctx["hot_root"],
            location=ctx["location"],
            mapset=ctx["mapset"],
            suitable_area_ids=suitable_area_ids,
            timestamp=timestamp,
            weather_by_area=weather_by_area,
            ray_num_cpus=ray_num_cpus,
            power_density_W_per_m2=float(power_density_W_per_m2),
            output_mode=str(output_mode),
            dc_ac_ratio=float(dc_ac_ratio),
            eta_inv_nom=float(eta_inv_nom),
            eta_inv_ref=float(eta_inv_ref),
            temp_model=str(temp_model),
            temp_class=temp_class,
            result_format=str(result_format),
        )

    @staticmethod
    def _format_parallel_results(
        *,
        results: List[Dict[str, Any]],
        result_format: str,
    ) -> List[Dict[str, Any]] | Dict[int, Dict[str, Any]]:
        result_format_norm = str(result_format or "list").strip().lower()
        if result_format_norm == "list":
            return results
        if result_format_norm == "by_area":
            return {
                int(row["suitable_area_id"]): row
                for row in results
                if row.get("suitable_area_id") is not None
            }
        if result_format_norm == "summary_list":
            return [RealSkyCoSimulationService._summarize_parallel_row(row) for row in results]
        if result_format_norm == "summary_by_area":
            return {
                int(row["suitable_area_id"]): RealSkyCoSimulationService._summarize_parallel_row(row)
                for row in results
                if row.get("suitable_area_id") is not None
            }
        raise ValueError("result_format must be 'list', 'by_area', 'summary_list', or 'summary_by_area'")

    @staticmethod
    def _summarize_parallel_row(row: Dict[str, Any]) -> Dict[str, Any]:
        p_ac_w = row.get("p_ac_w")
        p_dc_w = row.get("p_dc_w")
        return {
            "area_id": int(row["suitable_area_id"]),
            "timestamp_real": row.get("timestamp_real"),
            "timestamp_clear": row.get("timestamp_clear"),
            "p_ac_kw": round((float(p_ac_w) / 1000.0), 3) if p_ac_w is not None else None,
            "p_dc_kw": round((float(p_dc_w) / 1000.0), 3) if p_dc_w is not None else None,
            "gti_area": round(float(row["gti_area"]), 2),
            "effective_area_m2": round(float(row["effective_area_m2"]), 2),
            "temp_cell": round(float(row["temp_cell"]), 2),
        }

    def _normalize_timestamp_utc(self, *, timestamp: datetime, log_context: str) -> datetime:
        if timestamp.tzinfo is None:
            raise ValueError(
                "timestamp must be timezone-aware UTC (naive datetime is not allowed). "
                "Provide an aware datetime in UTC or with a timezone (e.g., ISO8601 with offset)."
            )
        ts_utc = pd.Timestamp(timestamp).tz_convert("UTC").to_pydatetime()
        logger.debug("%s normalized timestamp to UTC: input=%s utc=%s", log_context, timestamp, ts_utc)
        return ts_utc
