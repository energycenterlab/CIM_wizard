from __future__ import annotations

import os
from typing import Any, Dict, Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.core.result_store import ResultStore
from backend.app.models.models import Job as JobModel
from backend.app.services.solar.photovoltaic.fast_horizon_pv_artifacts import (
    FastHorizonPVArtifacts,
)
from backend.app.services.solar.photovoltaic.fast_horizon_pv_engine import (
    FastHorizonPVEngine,
)
from backend.app.services.solar.photovoltaic.fast_horizon_pv_horizon import (
    FastHorizonPVHorizon,
)
from backend.app.services.solar.photovoltaic.fast_horizon_pv_inputs import (
    FastHorizonPVInputService,
)


class FastHorizonPVSimulationService:
    def __init__(self, *, db: Session) -> None:
        self.db = db
        self.result_store = ResultStore()
        self.inputs = FastHorizonPVInputService(db=db)
        self.horizon = FastHorizonPVHorizon()
        self.engine = FastHorizonPVEngine()
        self.artifacts = FastHorizonPVArtifacts()
        self._merged_horizon_profiles_by_area: Dict[int, Dict[str, Any]] = {}

    def _ensure_owner(self, actinia_owner: str) -> None:
        if not actinia_owner or not str(actinia_owner).strip():
            raise HTTPException(status_code=401, detail={"error": "owner_missing"})

    def _insert_job_row(
        self,
        *,
        user_id: int,
        job_type: str,
        status: str,
        parameters: Dict[str, Any],
        error_message: Optional[str] = None,
    ) -> JobModel:
        job_row = JobModel(
            user_id=user_id,
            job_type=job_type,
            status=status,
            error_message=error_message,
            parameters=parameters,
        )
        self.db.add(job_row)
        self.db.flush()
        self.result_store.persist_result_manifest(
            db=self.db,
            job_id=int(job_row.id),
            user_id=user_id,
            manifest=(parameters or {}).get("result_manifest", []),
        )
        self.db.commit()
        self.db.refresh(job_row)
        return job_row

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: str,
        suitable_areas_file: UploadFile | None,
        suitable_area_id_column: Optional[str],
        effective_area_column: Optional[str],
        slope_mean_column: Optional[str],
        aspect_mean_column: Optional[str],
        weather_file: UploadFile | None,
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str],
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
        gamma_pdc: float,
        temp_model: str,
        temp_class: Optional[str],
    ) -> Dict[str, Any]:
        self._ensure_owner(actinia_owner)

        resolved = self.inputs.resolve_inputs(
            user_id=user_id,
            session_id=session_id,
            actinia_owner=actinia_owner,
            suitable_areas_file=suitable_areas_file,
            suitable_area_id_column=suitable_area_id_column,
            effective_area_column=effective_area_column,
            slope_mean_column=slope_mean_column,
            aspect_mean_column=aspect_mean_column,
            weather_file=weather_file,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
        )

        artifacts = self.artifacts.planned_artifacts(location=resolved.location, mapset=resolved.mapset)
        merged_horizon_profiles = self.horizon.build_merged_horizon_profiles_by_area(
            actinia_owner=actinia_owner,
            resolved_inputs=resolved,
        )
        self._merged_horizon_profiles_by_area = merged_horizon_profiles

        simulation_results = self.engine.build_area_timeseries(
            resolved_inputs=resolved,
            merged_horizon_profiles=merged_horizon_profiles,
            power_density_W_per_m2=power_density_W_per_m2,
            output_mode=output_mode,
            dc_ac_ratio=dc_ac_ratio,
            eta_inv_nom=eta_inv_nom,
            eta_inv_ref=eta_inv_ref,
            gamma_pdc=float(gamma_pdc),
            temp_model=temp_model,
            temp_class=temp_class,
        )
        persisted_outputs = self.artifacts.write_area_timeseries_outputs(
            area_timeseries_by_id=simulation_results["area_timeseries_by_id"],
            area_energy_by_id=simulation_results["area_energy_by_id"],
            timeseries_root=artifacts["timeseries_root"],
        )
        areas = self._build_area_summaries(
            resolved_inputs=resolved,
            timeseries_root=artifacts["timeseries_root"],
            output_mode=output_mode,
            merged_horizon_profiles=merged_horizon_profiles,
            simulation_outputs=persisted_outputs["areas"],
        )

        message = (
            "Fast-horizon PV simulation completed successfully. "
            f"Resolved horizon base={resolved.horizon.horizon_output_base}, "
            f"step={resolved.horizon.step}, outputs={len(resolved.horizon.outputs)}. "
            f"Built merged horizon profiles for {len(merged_horizon_profiles)} suitable areas. "
            "Centroid-based PVGIS horizon fetch and azimuth normalization were applied per area "
            "and pvlib-based horizon-aware irradiance adjustment and per-area timeseries "
            "persistence were executed."
        )

        params: Dict[str, Any] = {
            "session_id": int(session_id),
            "owner": str(actinia_owner),
            "location": resolved.location,
            "mapset": resolved.mapset,
            "suitable_areas_source": resolved.suitable_areas.source_mode,
            "suitable_areas_path": resolved.suitable_areas.path,
            "suitable_areas_count": int(resolved.suitable_areas.row_count),
            "weather_input_mode": resolved.weather.source_mode,
            "weather_source_detail": resolved.weather.source_detail,
            "weather_path": resolved.weather.path,
            "timesteps_count": int(resolved.weather.timesteps_count),
            "first_timestamp": resolved.weather.first_timestamp,
            "last_timestamp": resolved.weather.last_timestamp,
            "horizon_output_base": resolved.horizon.horizon_output_base,
            "horizon_step": float(resolved.horizon.step),
            "horizon_outputs_count": int(len(resolved.horizon.outputs)),
            "merged_horizon_profile_count": int(len(merged_horizon_profiles)),
            "areas_output_summary": [
                {
                    "suitable_area_id": int(area["suitable_area_id"]),
                    "timeseries_path": str(area.get("timeseries_path") or ""),
                    "annual_energy_dc_Wh": float(area.get("annual_energy_dc_Wh") or 0.0),
                    "annual_energy_ac_Wh": (
                        float(area["annual_energy_ac_Wh"])
                        if area.get("annual_energy_ac_Wh") is not None
                        else None
                    ),
                }
                for area in areas
            ],
            "areas_horizon_summary": [
                {
                    "suitable_area_id": int(area["suitable_area_id"]),
                    "contributing_local_points": int(area.get("contributing_local_points") or 0),
                    "horizon_angle_count": int(area.get("horizon_angle_count") or 0),
                    "external_horizon_source": str(area.get("external_horizon_source") or ""),
                    "external_horizon_angle_count": int(area.get("external_horizon_angle_count") or 0),
                    "azimuth_normalization_applied": bool(area.get("azimuth_normalization_applied") or False),
                }
                for area in areas
            ],
            "power_density_W_per_m2": float(power_density_W_per_m2),
            "output_mode": str(output_mode),
            "dc_ac_ratio": float(dc_ac_ratio) if str(output_mode).lower() == "dc_ac" else None,
            "eta_inv_nom": float(eta_inv_nom) if str(output_mode).lower() == "dc_ac" else None,
            "eta_inv_ref": float(eta_inv_ref) if str(output_mode).lower() == "dc_ac" else None,
            "gamma_pdc": float(gamma_pdc),
            "temp_model": str(temp_model),
            "temp_class": temp_class,
            "out_root": artifacts["out_root"],
            "timeseries_root": artifacts["timeseries_root"],
            "result_manifest": persisted_outputs["result_manifest"],
            "message": message,
        }
        job = self._insert_job_row(
            user_id=user_id,
            job_type="fast_horizon_pv_simulation",
            status="finished",
            parameters=params,
        )

        return {
            "status": "finished",
            "message": message,
            "job_id": int(job.id),
            "location": resolved.location,
            "mapset": resolved.mapset,
            "session_id": int(session_id),
            "suitable_areas_source": resolved.suitable_areas.source_mode,
            "weather_input_mode": resolved.weather.source_mode,
            "suitable_areas_count": int(resolved.suitable_areas.row_count),
            "timesteps_count": int(resolved.weather.timesteps_count),
            "first_timestamp": resolved.weather.first_timestamp,
            "last_timestamp": resolved.weather.last_timestamp,
            "power_density_W_per_m2": float(power_density_W_per_m2),
            "output_mode": str(output_mode),
            "dc_ac_ratio": float(dc_ac_ratio) if str(output_mode).lower() == "dc_ac" else None,
            "eta_inv_nom": float(eta_inv_nom) if str(output_mode).lower() == "dc_ac" else None,
            "eta_inv_ref": float(eta_inv_ref) if str(output_mode).lower() == "dc_ac" else None,
            "gamma_pdc": float(gamma_pdc),
            "temp_model": str(temp_model),
            "temp_class": temp_class,
            "artifacts": artifacts,
            "areas": areas,
            "result_manifest": persisted_outputs["result_manifest"],
        }

    def _build_area_summaries(
        self,
        *,
        resolved_inputs,
        timeseries_root: str,
        output_mode: str,
        merged_horizon_profiles: Dict[int, Dict[str, Any]],
        simulation_outputs: Dict[int, Dict[str, Any]],
    ) -> list[Dict[str, Any]]:
        gdf = resolved_inputs.suitable_areas.gdf
        output_mode_norm = str(output_mode).strip().lower()
        areas: list[Dict[str, Any]] = []

        for row in gdf.itertuples(index=False):
            suitable_area_id = int(getattr(row, "suitable_area_id"))
            horizon_profile = merged_horizon_profiles.get(suitable_area_id) or {}
            area_output = simulation_outputs.get(suitable_area_id) or {}
            areas.append(
                {
                    "suitable_area_id": suitable_area_id,
                    "effective_area_m2": float(getattr(row, "effective_area_m2")),
                    "slope_mean": float(getattr(row, "slope_mean")),
                    "aspect_mean": float(getattr(row, "aspect_mean")),
                    "contributing_local_points": int(horizon_profile.get("contributing_local_points") or 0),
                    "horizon_angle_count": int(horizon_profile.get("horizon_angle_count") or 0),
                    "external_horizon_source": str(horizon_profile.get("external_horizon_source") or ""),
                    "external_horizon_angle_count": int(horizon_profile.get("external_horizon_angle_count") or 0),
                    "azimuth_normalization_applied": bool(
                        horizon_profile.get("azimuth_normalization_applied") or False
                    ),
                    "annual_energy_dc_Wh": float(area_output.get("annual_energy_dc_Wh") or 0.0),
                    "annual_energy_ac_Wh": (
                        float(area_output["annual_energy_ac_Wh"])
                        if output_mode_norm == "dc_ac" and area_output.get("annual_energy_ac_Wh") is not None
                        else None
                    ),
                    # Merged horizon profiles are intermediate state for the downstream
                    # irradiance/PV calculation, not planned final persisted outputs.
                    "merged_horizon_profile_path": None,
                    "timeseries_path": str(
                        area_output.get(
                            "timeseries_path",
                            os.path.join(timeseries_root, f"suitable_area_id-{suitable_area_id}.parquet"),
                        )
                    ),
                }
            )
        return areas
