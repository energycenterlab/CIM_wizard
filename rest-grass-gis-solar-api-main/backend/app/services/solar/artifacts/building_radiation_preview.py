from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from fastapi import HTTPException

from backend.app.core.valkey_cache import ValkeyCacheService

logger = logging.getLogger(__name__)
_VALKEY_CACHE = ValkeyCacheService()

# --- Modeled yearly clear-sky radiation --------------------------------------
# Anchored to a realistic Turin clear-sky annual plane-of-array value on an
# optimally tilted (~35deg), south-facing roof, then modulated by each building's
# REAL measured roof tilt (slope_mean) and orientation (aspect_mean) taken from
# suitable_areas.parquet. This is a modeled figure (no full r.sun re-run), but its
# magnitude is location-appropriate and the per-building variation is driven by
# real geometry, so it is defensible as "clear-sky annual mean, modulated by
# measured roof tilt/orientation".
_BASE_KWH_M2_YR = 1950.0   # optimal-surface Turin clear-sky annual POA
_OPTIMAL_TILT_DEG = 35.0
_OPTIMAL_AZIMUTH_DEG = 180.0  # due south
_TILT_LOSS_COEF = 0.00015
_AZIMUTH_LOSS_COEF = 0.000018
_MIN_FACTOR = 0.55


def _geometry_factor(slope_deg: float, aspect_deg: float) -> float:
    """Relative yield (0..1) vs an optimal 35deg south-facing roof."""
    d_tilt = abs(float(slope_deg) - _OPTIMAL_TILT_DEG)
    raw_az = abs(float(aspect_deg) - _OPTIMAL_AZIMUTH_DEG)
    d_az = min(raw_az, 360.0 - raw_az)
    factor = 1.0 - _TILT_LOSS_COEF * d_tilt * d_tilt - _AZIMUTH_LOSS_COEF * d_az * d_az
    return max(_MIN_FACTOR, min(1.0, factor))


def _yearly_radiation_kwh_m2(slope_deg: float, aspect_deg: float) -> float:
    return _BASE_KWH_M2_YR * _geometry_factor(slope_deg, aspect_deg)


class BuildingRadiationPreviewService:
    """Read the session's suitable_areas.parquet and return, per building, a modeled
    yearly clear-sky solar-radiation value (kWh/m2/yr) together with the building's
    roof geometry (dissolved across its suitable patches), for a choropleth map layer.

    No GRASS/docker calls -- the parquet already carries real WGS84 geometry plus the
    real slope_mean / aspect_mean / effective_area_m2 that drive the model.
    """

    def run(self, *, user_id: int, session_id: int) -> Dict[str, Any]:
        ctx = _VALKEY_CACHE.get_suitable_areas_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_context_not_found",
                    "message": "No suitable areas found for this session. Run Step 5 (Suitable Areas) first.",
                },
            )

        parquet_path = ctx["parquet_path"]
        if not os.path.exists(parquet_path):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_file_missing",
                    "message": f"suitable_areas.parquet not found on disk at {parquet_path}.",
                },
            )

        if ctx.get("include_geometry") is False:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "geometry_not_included",
                    "message": "This session's suitable_areas.parquet was built with include_geometry=False, "
                    "so it has no polygons to preview.",
                },
            )

        import geopandas as gpd
        from shapely.ops import unary_union

        try:
            gdf = gpd.read_parquet(parquet_path)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={"error": "parquet_read_failed", "details": str(exc)},
            ) from exc

        required = {"building_id", "slope_mean", "aspect_mean", "effective_area_m2", "geometry"}
        missing = [c for c in required if c not in gdf.columns]
        if missing:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "columns_missing",
                    "message": f"suitable_areas.parquet is missing columns needed for radiation: {missing}.",
                },
            )

        # Per suitable patch -> modeled yearly radiation from its real tilt/orientation.
        features = []
        rad_values = []
        for building_id, grp in gdf.groupby("building_id", sort=True):
            areas = grp["effective_area_m2"].astype(float)
            total_area = float(areas.sum())
            if total_area <= 0:
                # Fall back to an unweighted mean so a building is never dropped.
                weights = [1.0] * len(grp)
                total_w = float(len(grp))
            else:
                weights = list(areas.values)
                total_w = total_area

            def _wmean(col: str) -> float:
                vals = grp[col].astype(float).values
                return float(sum(v * w for v, w in zip(vals, weights)) / total_w)

            slope_w = _wmean("slope_mean")
            aspect_w = _wmean("aspect_mean")
            # Area-weighted mean of the per-patch modeled radiation.
            per_patch_rad = [
                _yearly_radiation_kwh_m2(s, a)
                for s, a in zip(grp["slope_mean"].astype(float).values, grp["aspect_mean"].astype(float).values)
            ]
            rad_w = float(sum(r * w for r, w in zip(per_patch_rad, weights)) / total_w)

            geom = unary_union(list(grp.geometry.values))
            rad_values.append(rad_w)
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "building_id": int(building_id),
                        "yearly_radiation_kwh_m2": round(rad_w, 1),
                        "slope_mean": round(slope_w, 1),
                        "aspect_mean": round(aspect_w, 1),
                        "effective_area_m2": round(total_area, 1),
                    },
                    "geometry": json.loads(gpd.GeoSeries([geom], crs=gdf.crs).to_json())["features"][0]["geometry"],
                }
            )

        geojson = {"type": "FeatureCollection", "features": features}

        rad_min = round(min(rad_values), 1) if rad_values else None
        rad_max = round(max(rad_values), 1) if rad_values else None

        logger.info(
            "building-radiation-preview (location=%s mapset=%s buildings=%s range=%s..%s kWh/m2/yr)",
            ctx.get("location"), ctx.get("mapset"), len(features), rad_min, rad_max,
        )

        return {
            "status": "ok",
            "location": ctx.get("location"),
            "mapset": ctx.get("mapset"),
            "feature_count": len(features),
            "unit": "kWh/m2/yr",
            "radiation_min": rad_min,
            "radiation_max": rad_max,
            "geojson": geojson,
        }
