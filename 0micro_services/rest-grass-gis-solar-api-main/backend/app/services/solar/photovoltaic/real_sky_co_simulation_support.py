from __future__ import annotations

import logging
import os
from typing import Dict, Optional

from backend.app.core.pv_simulator import PVSimulator, get_pv_simulator
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()


class RealSkyCoSimulationSupport:
    def __init__(self, *, logger: Optional[logging.Logger] = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    def normalize_temp_params(self, *, temp_model: str, temp_class: Optional[str]) -> tuple[str, Optional[str]]:
        temp_model_norm = str(temp_model).strip().lower()
        if temp_model_norm not in {"sapm", "pvsyst"}:
            raise ValueError(f"invalid temp_model: {temp_model} (expected 'sapm' or 'pvsyst')")

        temp_class_norm = str(temp_class).strip() if temp_class else None
        if temp_class_norm is None:
            temp_class_norm = "glass_polymer__open_rack" if temp_model_norm == "sapm" else "freestanding"

        return temp_model_norm, temp_class_norm

    def normalize_output_params(
        self,
        *,
        power_density_W_per_m2: float,
        output_mode: str,
        dc_ac_ratio: float,
        eta_inv_nom: float,
        eta_inv_ref: float,
    ) -> str:
        output_mode_norm = str(output_mode).strip().lower()
        if output_mode_norm not in {"dc", "dc_ac"}:
            raise ValueError(f"invalid output_mode: {output_mode} (expected 'dc' or 'dc_ac')")

        if float(power_density_W_per_m2) <= 0:
            raise ValueError(f"invalid power_density_W_per_m2: {power_density_W_per_m2}")

        if output_mode_norm == "dc_ac":
            if float(dc_ac_ratio) <= 0:
                raise ValueError(f"invalid dc_ac_ratio: {dc_ac_ratio}")
            if not (0 < float(eta_inv_nom) <= 1.0):
                raise ValueError(f"invalid eta_inv_nom: {eta_inv_nom}")
            if not (0 < float(eta_inv_ref) <= 1.0):
                raise ValueError(f"invalid eta_inv_ref: {eta_inv_ref}")

        return output_mode_norm

    def build_simulator(
        self,
        *,
        suitable_areas_parquet_path: Optional[str],
        suitable_areas_root: Optional[str],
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
    ) -> PVSimulator:
        suitable_areas_parquet_path_resolved = self.resolve_suitable_areas_parquet_path(
            suitable_areas_parquet_path=suitable_areas_parquet_path,
            suitable_areas_root=suitable_areas_root,
            location=location,
            mapset=mapset,
        )
        temp_model_norm, temp_class_norm = self.normalize_temp_params(
            temp_model=temp_model,
            temp_class=temp_class,
        )
        output_mode_norm = self.normalize_output_params(
            power_density_W_per_m2=power_density_W_per_m2,
            output_mode=output_mode,
            dc_ac_ratio=dc_ac_ratio,
            eta_inv_nom=eta_inv_nom,
            eta_inv_ref=eta_inv_ref,
        )
        return get_pv_simulator(
            suitable_areas_parquet_path=suitable_areas_parquet_path_resolved,
            hot_root=str(hot_root),
            location=str(location),
            mapset=str(mapset),
            suitable_area_id=int(suitable_area_id),
            power_density_W_per_m2=float(power_density_W_per_m2),
            output_mode=output_mode_norm,
            dc_ac_ratio=float(dc_ac_ratio),
            eta_inv_nom=float(eta_inv_nom),
            eta_inv_ref=float(eta_inv_ref),
            temp_model=temp_model_norm,
            temp_class=temp_class_norm,
        )

    def resolve_suitable_areas_parquet_path(
        self,
        *,
        suitable_areas_parquet_path: Optional[str],
        suitable_areas_root: Optional[str],
        location: str,
        mapset: str,
    ) -> str:
        raw_path = str(suitable_areas_parquet_path or "").strip()
        raw_root = str(suitable_areas_root or "").strip()
        location_norm = str(location or "").strip()
        mapset_norm = str(mapset or "").strip()

        if raw_root:
            candidate = os.path.join(raw_root, location_norm, mapset_norm, "suitable_areas.parquet")
            if os.path.isfile(candidate):
                return candidate
            if raw_path and os.path.isfile(raw_path):
                self._logger.warning(
                    "suitable_areas_root did not resolve to an existing parquet; falling back to explicit parquet_path. "
                    "root=%s candidate=%s parquet_path=%s",
                    raw_root,
                    candidate,
                    raw_path,
                )
                return raw_path
            raise ValueError(f"suitable_areas parquet path does not exist under root: {candidate}")

        if raw_path and os.path.isfile(raw_path):
            return raw_path

        if raw_path:
            raise ValueError(f"suitable_areas parquet path does not exist: {raw_path}")
        raise ValueError("suitable_areas input is missing: provide suitable_areas_root or suitable_areas_parquet_path.")

    def resolve_suitable_areas_root_from_parquet_path(
        self,
        *,
        suitable_areas_parquet_path: str,
        location: str,
        mapset: str,
    ) -> str:
        parquet_path = str(suitable_areas_parquet_path or "").strip()
        location_norm = str(location or "").strip()
        mapset_norm = str(mapset or "").strip()

        suffix = os.path.join(location_norm, mapset_norm, "suitable_areas.parquet")
        if parquet_path.endswith(suffix):
            root = parquet_path[: -len(suffix)].rstrip(os.sep)
            if root:
                return root

        return os.path.dirname(os.path.dirname(os.path.dirname(parquet_path)))

    def resolve_cosim_context_from_valkey(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Dict[str, str]:
        target_mapset = f"session_{int(session_id)}"

        suitable_ctx = _VALKEY_CACHE.get_suitable_areas_context_for_session(
            user_id=int(user_id),
            session_id=int(session_id),
        )
        area_ctx = _VALKEY_CACHE.get_area_clearsky_means_context_for_session(
            user_id=int(user_id),
            session_id=int(session_id),
        )

        if not isinstance(suitable_ctx, dict):
            raise ValueError("suitable_areas context missing: suitable_areas_context not found in Valkey.")
        if not isinstance(area_ctx, dict):
            raise ValueError("area_clearsky_means context missing: area_clearsky_means_context not found in Valkey.")

        location_22 = str(suitable_ctx.get("location") or "").strip()
        mapset_22 = str(suitable_ctx.get("mapset") or "").strip()
        suitable_areas_path = str(suitable_ctx.get("parquet_path") or "").strip()

        location_23 = str(area_ctx.get("location") or "").strip()
        mapset_23 = str(area_ctx.get("mapset") or "").strip()
        hot_root = str(area_ctx.get("out_dir") or "").strip()

        if mapset_22 != target_mapset or mapset_23 != target_mapset:
            raise ValueError(
                f"context mapset mismatch in Valkey (expected {target_mapset}, got {mapset_22}, {mapset_23})."
            )
        if not location_22 or not suitable_areas_path:
            raise ValueError("suitable_areas context is incomplete in Valkey.")
        if not hot_root:
            raise ValueError("area_clearsky_means context is incomplete in Valkey.")

        if location_22 != location_23:
            self._logger.warning(
                "context location mismatch between System suitable areas and System area clearsky means in Valkey "
                "(using System suitable areas as canonical): loc22=%s loc23=%s",
                location_22,
                location_23,
            )

        if not os.path.isfile(suitable_areas_path):
            raise ValueError(f"suitable_areas parquet path does not exist: {suitable_areas_path}")
        if not os.path.isdir(hot_root):
            raise ValueError(f"hot dataset root does not exist: {hot_root}")

        suitable_areas_root = self.resolve_suitable_areas_root_from_parquet_path(
            suitable_areas_parquet_path=suitable_areas_path,
            location=location_22,
            mapset=target_mapset,
        )

        return {
            "location": location_22,
            "mapset": target_mapset,
            "suitable_areas_parquet_path": suitable_areas_path,
            "suitable_areas_root": suitable_areas_root,
            "hot_root": hot_root,
        }
