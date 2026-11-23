from __future__ import annotations

import logging
from typing import Any, Dict

import pandas as pd
from fastapi import HTTPException

from backend.app.services.solar.artifacts.parquet_points_static_artifacts import (
    PointsStaticParquetArtifacts,
)
from backend.app.services.solar.photovoltaic.fast_horizon_pv_azimuth import (
    grass_angle_to_pvlib_azimuth,
    local_horizon_profile_points_in_pvlib_order,
)
from backend.app.utils.actinia_runner import ActiniaRunner

_ACTINIA_RUNNER = ActiniaRunner()
logger = logging.getLogger(__name__)


def grass_horizon_angle_to_pvlib_azimuth(angle: float) -> float:
    return grass_angle_to_pvlib_azimuth(angle)


class FastHorizonPVHorizon:
    def build_merged_horizon_profiles_by_area(
        self,
        *,
        actinia_owner: str,
        resolved_inputs,
    ) -> Dict[int, Dict[str, Any]]:
        try:
            import numpy as np
            from pvlib import iotools
            from pyproj import Transformer
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "geometry_dependencies_missing",
                    "message": (
                        "pyproj, numpy, and pvlib are required to aggregate "
                        "fast-horizon PV profiles."
                    ),
                    "detail": str(exc),
                },
            ) from exc

        sorted_outputs = sorted(
            resolved_inputs.horizon.outputs,
            key=PointsStaticParquetArtifacts.extract_angle_suffix,
        )
        grass_angles_deg = [
            int(PointsStaticParquetArtifacts.extract_angle_suffix(name))
            for name in sorted_outputs
        ]
        horizon_angle_count = int(len(grass_angles_deg))
        if horizon_angle_count <= 0:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "horizon_outputs_invalid",
                    "message": "Resolved horizon outputs do not define a usable azimuth grid.",
                },
            )

        logger.info(
            "fast_horizon_pv: converting GRASS r.horizon raster suffixes to pvlib azimuths "
            "before PVGIS interpolation and local/external merge"
        )

        merged_profiles: Dict[int, Dict[str, Any]] = {}
        areas_gdf = resolved_inputs.suitable_areas.gdf
        if areas_gdf.crs is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_crs_missing",
                    "message": "Suitable-area CRS is required to transform centroids to WGS84 for PVGIS.",
                },
            )
        centroid_to_wgs84 = Transformer.from_crs(areas_gdf.crs, "EPSG:4326", always_xy=True)

        for row in areas_gdf.itertuples(index=False):
            suitable_area_id = int(getattr(row, "suitable_area_id"))
            area_geometry = getattr(row, "geometry")
            if area_geometry is None or getattr(area_geometry, "is_empty", True):
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "suitable_area_geometry_invalid",
                        "message": "Suitable-area geometry is missing or empty during horizon aggregation.",
                        "suitable_area_id": suitable_area_id,
                    },
                )

            centroid_native = area_geometry.centroid
            local_horizon_profile = self._sample_local_horizon_profile_at_centroid(
                location=resolved_inputs.location,
                mapset=resolved_inputs.mapset,
                actinia_owner=actinia_owner,
                suitable_area_id=suitable_area_id,
                raster_names=sorted_outputs,
                centroid_native_x=float(centroid_native.x),
                centroid_native_y=float(centroid_native.y),
            )
            centroid_lon_wgs84, centroid_lat_wgs84 = centroid_to_wgs84.transform(
                float(centroid_native.x),
                float(centroid_native.y),
            )
            try:
                local_profile_points = local_horizon_profile_points_in_pvlib_order(
                    local_horizon_profile=local_horizon_profile,
                    grass_angles_deg=grass_angles_deg,
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "local_horizon_profile_invalid",
                        "message": str(exc),
                    },
                ) from exc
            local_pvlib_azimuths_deg = [int(item[0]) for item in local_profile_points]
            local_profile_pvlib_order = [float(item[1]) for item in local_profile_points]
            local_grass_angles_pvlib_order = [int(item[2]) for item in local_profile_points]
            external_profile = self._build_external_horizon_profile(
                suitable_area_id=suitable_area_id,
                centroid_native_x=float(centroid_native.x),
                centroid_native_y=float(centroid_native.y),
                centroid_lat_wgs84=float(centroid_lat_wgs84),
                centroid_lon_wgs84=float(centroid_lon_wgs84),
                local_azimuths_deg=local_pvlib_azimuths_deg,
                np_module=np,
                pvgis_iotools=iotools,
            )

            merged_profile = [
                max(float(local_profile_pvlib_order[i]), float(external_profile["profile_deg"][i]))
                for i in range(horizon_angle_count)
            ]

            merged_profiles[suitable_area_id] = {
                "suitable_area_id": suitable_area_id,
                "azimuths_deg": local_pvlib_azimuths_deg,
                "grass_horizon_angles_deg": local_grass_angles_pvlib_order,
                "local_horizon_profile_deg": local_profile_pvlib_order,
                "external_horizon_profile_deg": list(external_profile["profile_deg"]),
                "merged_horizon_profile_deg": merged_profile,
                # Legacy response field kept for compatibility; local horizon now comes from
                # one centroid raster sample rather than aggregation over points_static points.
                "contributing_local_points": 1,
                "horizon_angle_count": horizon_angle_count,
                "external_horizon_source": str(external_profile["source"]),
                "external_horizon_angle_count": int(external_profile.get("raw_angle_count") or 0),
                "azimuth_normalization_applied": bool(
                    external_profile.get("azimuth_normalization_applied") or False
                ),
                "centroid_native_x": float(centroid_native.x),
                "centroid_native_y": float(centroid_native.y),
                "centroid_lon_wgs84": float(centroid_lon_wgs84),
                "centroid_lat_wgs84": float(centroid_lat_wgs84),
            }

        return merged_profiles

    def _sample_local_horizon_profile_at_centroid(
        self,
        *,
        location: str,
        mapset: str,
        actinia_owner: str,
        suitable_area_id: int,
        raster_names: list[str],
        centroid_native_x: float,
        centroid_native_y: float,
    ) -> list[float]:
        local_profile: list[float] = []
        coordinates_arg = f"coordinates={float(centroid_native_x)},{float(centroid_native_y)}"
        for raster_name in raster_names:
            proc = _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=actinia_owner,
                args=[
                    "r.what",
                    f"map={str(raster_name)}",
                    coordinates_arg,
                    "separator=|",
                ],
                check=False,
            )
            if proc.returncode != 0:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "local_horizon_raster_sampling_failed",
                        "message": "Failed to sample a local horizon raster at the suitable-area centroid.",
                        "suitable_area_id": suitable_area_id,
                        "raster": str(raster_name),
                        "stdout": str(proc.stdout or "").strip(),
                        "stderr": str(proc.stderr or "").strip(),
                    },
                )

            sample_line = next((line.strip() for line in (proc.stdout or "").splitlines() if line.strip()), "")
            if not sample_line:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "local_horizon_raster_sample_missing",
                        "message": "No local horizon raster sample was returned for the suitable-area centroid.",
                        "suitable_area_id": suitable_area_id,
                        "raster": str(raster_name),
                    },
                )

            raw_value = sample_line.split("|")[-1].strip()
            if raw_value in {"*", "", "null", "NULL", "nan", "NaN"}:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "local_horizon_raster_sample_null",
                        "message": "Local horizon raster sampling returned a null value at the suitable-area centroid.",
                        "suitable_area_id": suitable_area_id,
                        "raster": str(raster_name),
                        "sample": sample_line,
                    },
                )

            try:
                local_profile.append(float(raw_value))
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "local_horizon_raster_sample_invalid",
                        "message": "Local horizon raster sampling returned a non-numeric value at the centroid.",
                        "suitable_area_id": suitable_area_id,
                        "raster": str(raster_name),
                        "sample": sample_line,
                    },
                ) from exc

        return local_profile

    def _build_external_horizon_profile(
        self,
        *,
        suitable_area_id: int,
        centroid_native_x: float,
        centroid_native_y: float,
        centroid_lat_wgs84: float,
        centroid_lon_wgs84: float,
        local_azimuths_deg: list[int],
        np_module,
        pvgis_iotools,
    ) -> Dict[str, Any]:
        try:
            raw_series, _metadata = pvgis_iotools.get_pvgis_horizon(
                latitude=float(centroid_lat_wgs84),
                longitude=float(centroid_lon_wgs84),
            )
            raw_points = self._coerce_external_horizon_points(raw_series)
            if not raw_points:
                raise ValueError("PVGIS returned an empty horizon profile.")

            normalized_profile = self._normalize_external_horizon_to_local_grid(
                raw_points=raw_points,
                local_azimuths_deg=local_azimuths_deg,
                np_module=np_module,
            )
            return {
                "source": "real_pvgis",
                "profile_deg": normalized_profile,
                "raw_angle_count": int(len(raw_points)),
                "azimuth_normalization_applied": True,
                "suitable_area_id": int(suitable_area_id),
                "centroid_native_x": float(centroid_native_x),
                "centroid_native_y": float(centroid_native_y),
                "centroid_lat_wgs84": float(centroid_lat_wgs84),
                "centroid_lon_wgs84": float(centroid_lon_wgs84),
            }
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "error": "pvgis_horizon_fetch_failed",
                    "message": "Failed to fetch PVGIS horizon for the suitable-area centroid.",
                    "suitable_area_id": int(suitable_area_id),
                    "centroid_native_x": float(centroid_native_x),
                    "centroid_native_y": float(centroid_native_y),
                    "centroid_lat_wgs84": float(centroid_lat_wgs84),
                    "centroid_lon_wgs84": float(centroid_lon_wgs84),
                    "detail": str(exc),
                },
            ) from exc

    def _coerce_external_horizon_points(self, raw_series: Any) -> list[tuple[float, float]]:
        if isinstance(raw_series, pd.DataFrame):
            if raw_series.shape[1] != 1:
                raise ValueError("PVGIS horizon dataframe must have exactly one elevation column.")
            series = raw_series.iloc[:, 0]
        elif isinstance(raw_series, pd.Series):
            series = raw_series
        else:
            raise ValueError(f"Unsupported PVGIS horizon payload type: {type(raw_series)!r}")

        points: list[tuple[float, float]] = []
        for azimuth_deg, elevation_deg in series.items():
            if azimuth_deg is None or elevation_deg is None:
                continue
            if pd.isna(azimuth_deg) or pd.isna(elevation_deg):
                continue
            points.append((float(azimuth_deg), float(elevation_deg)))
        return points

    def _normalize_external_horizon_to_local_grid(
        self,
        *,
        raw_points: list[tuple[float, float]],
        local_azimuths_deg: list[int],
        np_module,
    ) -> list[float]:
        if not raw_points:
            raise ValueError("External horizon profile is empty after coercion.")
        if not local_azimuths_deg:
            raise ValueError("Local horizon azimuth grid is empty.")

        # local_azimuths_deg is already in pvlib/PVGIS convention:
        # clockwise from north (0=N, 90=E, 180=S, 270=W). Raw PVGIS values
        # from pvlib.iotools.get_pvgis_horizon use the same convention, so
        # interpolation and max(local, external) happen on a common grid.
        collapsed: dict[float, float] = {}
        for azimuth_deg, elevation_deg in raw_points:
            normalized_azimuth = float(azimuth_deg) % 360.0
            current = collapsed.get(normalized_azimuth)
            if current is None or float(elevation_deg) > current:
                collapsed[normalized_azimuth] = float(elevation_deg)

        ordered_points = sorted(collapsed.items(), key=lambda item: item[0])
        if len(ordered_points) == 1:
            return [float(ordered_points[0][1])] * int(len(local_azimuths_deg))

        azimuths = [float(item[0]) for item in ordered_points]
        elevations = [float(item[1]) for item in ordered_points]
        extended_azimuths = [azimuths[-1] - 360.0] + azimuths + [azimuths[0] + 360.0]
        extended_elevations = [elevations[-1]] + elevations + [elevations[0]]
        return (
            np_module.interp(
                [float(a) % 360.0 for a in local_azimuths_deg],
                extended_azimuths,
                extended_elevations,
            )
            .astype(float)
            .tolist()
        )
