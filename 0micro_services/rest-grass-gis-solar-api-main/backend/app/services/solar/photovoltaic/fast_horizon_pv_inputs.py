from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.db.repositories.parquet_points_static import PointsStaticParquetRepository
from backend.app.models.models import Job as JobModel
from backend.app.services.solar.artifacts.parquet_area_clearsky_means_support import (
    AreaClearskyMeansParquetResolver,
)
from backend.app.services.solar.artifacts.parquet_points_static_support import (
    PointsStaticParquetResolver,
)
from backend.app.services.solar.artifacts.parquet_suitable_areas_support import (
    SuitableAreasParquetResolver,
)
from backend.app.services.solar.photovoltaic.real_sky_batch_inputs import (
    RealSkyBatchInputService,
)
from backend.app.services.solar.weather.real_sky_batch_weather import (
    WEATHER_ALLOWED_EXTS,
    WEATHER_ALLOWED_FORMATS_MESSAGE,
    RealSkyBatchWeatherService,
)
from backend.app.utils.geodata import cleanup_empty_dir
from backend.app.utils.geodata_storage import GeodataStorageService
from backend.app.utils.geodata_vector import GeodataVectorService

logger = logging.getLogger(__name__)

_GEODATA_STORAGE = GeodataStorageService()
_GEODATA_VECTOR = GeodataVectorService()

_SUITABLE_AREAS_ALLOWED_EXTS = {".gpkg", ".geojson", ".json", ".shp", ".zip", ".parquet", ".pq"}


@dataclass(frozen=True)
class FastHorizonSuitableAreasInput:
    source_mode: str
    path: str
    row_count: int
    gdf: Any


@dataclass(frozen=True)
class FastHorizonHorizonContext:
    location: str
    mapset: str
    horizon_output_base: str
    step: float
    outputs: list[str]


@dataclass(frozen=True)
class FastHorizonWeatherInput:
    source_mode: str
    source_detail: str
    path: str
    df_prepared: pd.DataFrame
    col_map: Dict[str, str]
    weather_columns: Optional[Dict[str, str]]
    timestamp_format: Optional[str]
    first_timestamp: str
    last_timestamp: str
    timesteps_count: int


@dataclass(frozen=True)
class FastHorizonPVResolvedInputs:
    user_id: int
    session_id: int
    actinia_owner: str
    location: str
    mapset: str
    input_dsm_raster: str
    smoothed_dsm: str
    slope_raster: str
    aspect_raster: str
    suitable_areas: FastHorizonSuitableAreasInput
    horizon: FastHorizonHorizonContext
    weather: FastHorizonWeatherInput


class FastHorizonPVInputService:
    def __init__(
        self,
        *,
        db: Session,
        suitable_areas_resolver: Optional[AreaClearskyMeansParquetResolver] = None,
        slope_aspect_resolver: Optional[SuitableAreasParquetResolver] = None,
        horizon_resolver: Optional[PointsStaticParquetResolver] = None,
        weather: Optional[RealSkyBatchWeatherService] = None,
        batch_inputs: Optional[RealSkyBatchInputService] = None,
    ) -> None:
        self.db = db
        self.suitable_areas_resolver = suitable_areas_resolver or AreaClearskyMeansParquetResolver()
        self.slope_aspect_resolver = slope_aspect_resolver or SuitableAreasParquetResolver()
        self.horizon_resolver = horizon_resolver or PointsStaticParquetResolver(
            PointsStaticParquetRepository(db=db)
        )
        self.weather = weather or RealSkyBatchWeatherService()
        self.batch_inputs = batch_inputs or RealSkyBatchInputService(db=db)

    def resolve_inputs(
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
    ) -> FastHorizonPVResolvedInputs:
        location, mapset, input_dsm_raster, smoothed_dsm, slope_raster, aspect_raster = (
            self.slope_aspect_resolver.resolve_slope_aspect_context_for_session(
                db=self.db,
                user_id=user_id,
                session_id=session_id,
            )
        )

        suitable_areas = self.resolve_suitable_areas_input(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            actinia_owner=actinia_owner,
            suitable_areas_file=suitable_areas_file,
            suitable_area_id_column=suitable_area_id_column,
            effective_area_column=effective_area_column,
            slope_mean_column=slope_mean_column,
            aspect_mean_column=aspect_mean_column,
        )
        horizon = self.resolve_horizon_prerequisites(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
        )
        weather = self.resolve_weather_input(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            actinia_owner=actinia_owner,
            weather_file=weather_file,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
        )

        return FastHorizonPVResolvedInputs(
            user_id=int(user_id),
            session_id=int(session_id),
            actinia_owner=str(actinia_owner),
            location=str(location),
            mapset=str(mapset),
            input_dsm_raster=str(input_dsm_raster),
            smoothed_dsm=str(smoothed_dsm),
            slope_raster=str(slope_raster),
            aspect_raster=str(aspect_raster),
            suitable_areas=suitable_areas,
            horizon=horizon,
            weather=weather,
        )

    def resolve_suitable_areas_input(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        actinia_owner: str,
        suitable_areas_file: UploadFile | None,
        suitable_area_id_column: Optional[str],
        effective_area_column: Optional[str],
        slope_mean_column: Optional[str],
        aspect_mean_column: Optional[str],
    ) -> FastHorizonSuitableAreasInput:
        if suitable_areas_file is None:
            gdf = self.suitable_areas_resolver.resolve_suitable_areas_with_geometry(
                db=self.db,
                user_id=user_id,
                session_id=session_id,
            )
            gdf = self._finalize_suitable_areas_gdf(
                gdf=gdf,
                source_mode="resolve_existing_artifact",
                source_path=str(gdf.attrs.get("source_path") or ""),
            )
            return FastHorizonSuitableAreasInput(
                source_mode="resolve_existing_artifact",
                path=str(gdf.attrs.get("source_path") or ""),
                row_count=int(len(gdf)),
                gdf=gdf,
            )

        upload_path = self._save_uploaded_suitable_areas_file(
            suitable_areas_file=suitable_areas_file,
            actinia_owner=actinia_owner,
            location=location,
            mapset=mapset,
        )
        gdf = self._read_uploaded_suitable_areas(upload_path=upload_path)
        gdf = self._apply_uploaded_suitable_area_column_mappings(
            gdf=gdf,
            source_path=upload_path,
            suitable_area_id_column=suitable_area_id_column,
            effective_area_column=effective_area_column,
            slope_mean_column=slope_mean_column,
            aspect_mean_column=aspect_mean_column,
        )

        missing = self._missing_required_suitable_area_fields(gdf)
        if not missing:
            gdf = self._finalize_suitable_areas_gdf(
                gdf=gdf,
                source_mode="upload_enriched",
                source_path=upload_path,
            )
            return FastHorizonSuitableAreasInput(
                source_mode="upload_enriched",
                path=upload_path,
                row_count=int(len(gdf)),
                gdf=gdf,
            )

        upstream_gdf = self.suitable_areas_resolver.resolve_suitable_areas_with_geometry(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
        )
        enriched_gdf = self._enrich_uploaded_suitable_areas_from_existing_artifact(
            upload_gdf=gdf,
            existing_gdf=upstream_gdf,
            source_path=upload_path,
            missing_fields=missing,
        )
        enriched_gdf = self._finalize_suitable_areas_gdf(
            gdf=enriched_gdf,
            source_mode="upload_auto_enrich",
            source_path=upload_path,
        )
        return FastHorizonSuitableAreasInput(
            source_mode="upload_auto_enrich",
            path=upload_path,
            row_count=int(len(enriched_gdf)),
            gdf=enriched_gdf,
        )

    def resolve_horizon_prerequisites(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
    ) -> FastHorizonHorizonContext:
        try:
            horizon_output_base, step, outputs = self.horizon_resolver.resolve_horizon_outputs_for_session(
                user_id=user_id,
                session_id=session_id,
            )
        except HTTPException as exc:
            if isinstance(exc.detail, dict) and str(exc.detail.get("error")) == "horizon_not_found":
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "horizon_prerequisite_missing",
                        "message": "Missing prerequisite: horizon analysis outputs not found. Run the horizon service first.",
                    },
                ) from exc
            raise

        outputs_norm = [str(x).strip() for x in outputs if str(x).strip()]
        if not outputs_norm:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "horizon_outputs_invalid",
                    "message": "Resolved horizon context has no usable outputs.",
                },
            )
        if float(step) <= 0:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "horizon_outputs_invalid",
                    "message": "Resolved horizon context has invalid step metadata.",
                    "step": step,
                },
            )

        return FastHorizonHorizonContext(
            location=str(location),
            mapset=str(mapset),
            horizon_output_base=str(horizon_output_base),
            step=float(step),
            outputs=outputs_norm,
        )

    def resolve_weather_input(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        actinia_owner: str,
        weather_file: UploadFile | None,
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str],
    ) -> FastHorizonWeatherInput:
        if weather_file is not None:
            return self._resolve_uploaded_weather(
                user_id=user_id,
                actinia_owner=actinia_owner,
                location=location,
                mapset=mapset,
                weather_file=weather_file,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
            )

        return self._resolve_existing_weather_artifact(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
        )

    def _resolve_uploaded_weather(
        self,
        *,
        user_id: int,
        actinia_owner: str,
        location: str,
        mapset: str,
        weather_file: UploadFile,
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str],
    ) -> FastHorizonWeatherInput:
        if not isinstance(weather_columns, dict):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_columns_missing",
                    "message": "weather_columns_json is required when weather_file is provided.",
                },
            )

        timezone_norm = "UTC"
        weather_host_path, _stored_filename, _weather_file_ext = self.batch_inputs.register_weather_upload(
            user_id=user_id,
            actinia_owner=actinia_owner,
            location=location,
            mapset=mapset,
            weather_file=weather_file,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
            timezone_norm=timezone_norm,
            weather_loader=self.weather.load_weather_table_for_batch,
            weather_allowed_exts=WEATHER_ALLOWED_EXTS,
            weather_allowed_formats_message=WEATHER_ALLOWED_FORMATS_MESSAGE,
        )
        df_weather, _time_col_real, col_map = self.weather.load_weather_table_for_batch(
            weather_host_path=weather_host_path,
            weather_columns=weather_columns,
            timestamp_format=timestamp_format,
            timezone=timezone_norm,
        )
        return self._build_weather_input(
            source_mode="upload",
            source_detail="uploaded_weather_file",
            path=weather_host_path,
            df_weather=df_weather,
            col_map=col_map,
            weather_columns=dict(weather_columns),
            timestamp_format=timestamp_format,
        )

    def _resolve_existing_weather_artifact(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
    ) -> FastHorizonWeatherInput:
        target_mapset = f"session_{session_id}"

        query = (
            self.db.query(JobModel)
            .filter(JobModel.user_id == user_id)
            .filter(JobModel.job_type == "real_sky_batch")
            .order_by(JobModel.id.desc())
        )
        for job in query.yield_per(50):
            if not self.batch_inputs.is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if str(params.get("mapset") or "").strip() != target_mapset:
                continue

            weather_host_path = str(params.get("weather_host_path") or "").strip()
            weather_columns = params.get("weather_columns")
            if not weather_host_path or not isinstance(weather_columns, dict):
                continue
            if not os.path.isfile(weather_host_path):
                continue

            timestamp_format = self._normalize_optional_str(params.get("timestamp_format"))
            timezone = self._normalize_optional_str(params.get("timezone")) or "UTC"
            df_weather, _time_col_real, col_map = self.weather.load_weather_table_for_batch(
                weather_host_path=weather_host_path,
                weather_columns=weather_columns,
                timestamp_format=timestamp_format,
                timezone=timezone,
            )
            return self._build_weather_input(
                source_mode="resolved_existing_artifact",
                source_detail="real_sky_batch_job",
                path=weather_host_path,
                df_weather=df_weather,
                col_map=col_map,
                weather_columns=dict(weather_columns),
                timestamp_format=timestamp_format,
            )

        openmeteo_path = self._resolve_latest_openmeteo_weather_artifact(location=location, mapset=mapset)
        if openmeteo_path is not None:
            resolved = self.weather.resolve_weather_parquet_input_path(openmeteo_path)
            df_weather, col_map = self.weather.load_weather_table_from_parquet_artifact(
                weather_parquet_path=resolved,
                timezone="UTC",
            )
            return self._build_weather_input(
                source_mode="resolved_existing_artifact",
                source_detail="openmeteo_parquet_artifact",
                path=resolved,
                df_weather=df_weather,
                col_map=col_map,
                weather_columns=None,
                timestamp_format=None,
            )

        raise HTTPException(
            status_code=400,
            detail={
                "error": "weather_not_found",
                "message": (
                    "No weather dataset found for this session. Upload weather_file or create a weather artifact first."
                ),
            },
        )

    def _build_weather_input(
        self,
        *,
        source_mode: str,
        source_detail: str,
        path: str,
        df_weather: pd.DataFrame,
        col_map: Dict[str, str],
        weather_columns: Optional[Dict[str, str]],
        timestamp_format: Optional[str],
    ) -> FastHorizonWeatherInput:
        if df_weather.empty:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_empty",
                    "message": "Resolved weather dataset is empty after normalization.",
                    "path": path,
                },
            )

        index_sorted = df_weather.index.sort_values()
        first_timestamp = pd.Timestamp(index_sorted.min()).isoformat()
        last_timestamp = pd.Timestamp(index_sorted.max()).isoformat()
        return FastHorizonWeatherInput(
            source_mode=str(source_mode),
            source_detail=str(source_detail),
            path=str(path),
            df_prepared=df_weather.sort_index(),
            col_map=dict(col_map),
            weather_columns=dict(weather_columns) if isinstance(weather_columns, dict) else None,
            timestamp_format=self._normalize_optional_str(timestamp_format),
            first_timestamp=first_timestamp,
            last_timestamp=last_timestamp,
            timesteps_count=int(len(index_sorted)),
        )

    def _resolve_latest_openmeteo_weather_artifact(self, *, location: str, mapset: str) -> Optional[str]:
        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})

        base_dir = Path(storage_root) / "weather_openmeteo" / str(location) / str(mapset)
        if not base_dir.is_dir():
            return None

        candidates = sorted(
            [p for p in base_dir.glob("*.parquet") if p.is_file()],
            key=lambda p: (p.stat().st_mtime, p.name),
            reverse=True,
        )
        if not candidates:
            return None
        return str(candidates[0])

    def _save_uploaded_suitable_areas_file(
        self,
        *,
        suitable_areas_file: UploadFile,
        actinia_owner: str,
        location: str,
        mapset: str,
    ) -> str:
        if not suitable_areas_file or not suitable_areas_file.filename:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_suitable_areas_file", "message": "suitable_areas_file is required."},
            )

        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise HTTPException(status_code=500, detail={"error": "missing_file_storage_root"})
        tmp_root = str(settings.WORKSPACE_TMP_HOST_ROOT or "").strip()
        if not tmp_root:
            raise HTTPException(status_code=500, detail={"error": "missing_workspace_tmp"})

        fs_owner = self.batch_inputs.safe_fs_owner(actinia_owner)
        saved = _GEODATA_STORAGE.save_upload_under_storage_vector(
            file=suitable_areas_file,
            storage_root=tmp_root,
            username=fs_owner,
            session_id=mapset,
        )
        upload_host_path = str(saved["host_path"])
        uploads_root = Path(storage_root) / "uploads" / str(location) / str(mapset)
        uploads_root.mkdir(parents=True, exist_ok=True)

        final_upload_path = self.batch_inputs.unique_dest_path(uploads_root / Path(upload_host_path).name)
        if str(final_upload_path) != upload_host_path:
            shutil.move(upload_host_path, str(final_upload_path))
        cleanup_empty_dir(str(saved.get("target_dir") or ""), stop_at=tmp_root)
        return str(final_upload_path)

    def _read_uploaded_suitable_areas(self, *, upload_path: str):
        try:
            import geopandas as gpd
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "geopandas_missing",
                    "message": "geopandas is required to read uploaded suitable-area geometry.",
                    "detail": str(exc),
                },
            ) from exc

        ext = Path(upload_path).suffix.lower()
        if ext not in _SUITABLE_AREAS_ALLOWED_EXTS:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_suitable_areas_file_type",
                    "message": (
                        "Suitable areas file must be GeoPackage (.gpkg), GeoJSON (.geojson/.json), "
                        "Shapefile (.shp or .zip), or GeoParquet (.parquet/.pq)."
                    ),
                },
            )

        read_path = upload_path
        if ext == ".zip":
            read_path = _GEODATA_STORAGE.unzip_shapefile_zip(upload_path)
            ext = Path(read_path).suffix.lower()

        if ext == ".gpkg":
            gpkg_layers = _GEODATA_VECTOR.list_gpkg_vector_layers(read_path)
            if len(gpkg_layers) > 1:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "suitable_areas_gpkg_ambiguous",
                        "message": (
                            "Uploaded GeoPackage contains multiple vector layers. "
                            "Provide a single-layer suitable-area dataset."
                        ),
                        "layers": gpkg_layers,
                    },
                )

        try:
            if ext in {".parquet", ".pq"}:
                gdf = gpd.read_parquet(read_path)
            else:
                gdf = gpd.read_file(read_path)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_read_failed",
                    "message": "Could not read uploaded suitable-area dataset.",
                    "path": read_path,
                    "details": str(exc),
                },
            ) from exc

        if gdf.empty:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_empty",
                    "message": "Uploaded suitable-area dataset contains no rows.",
                    "path": read_path,
                },
            )
        if "geometry" not in gdf.columns or getattr(gdf, "geometry", None) is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_geometry_missing",
                    "message": "Uploaded suitable-area dataset must contain geometry.",
                    "path": read_path,
                },
            )
        if gdf.geometry.dropna().empty:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_geometry_missing",
                    "message": "Uploaded suitable-area dataset contains no valid geometries.",
                    "path": read_path,
                },
            )
        if getattr(gdf, "crs", None) is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_crs_missing",
                    "message": "Uploaded suitable-area dataset must have a CRS.",
                    "path": read_path,
                },
            )

        gdf = gdf.copy()
        gdf.attrs["source_path"] = str(upload_path)
        return gdf

    def _apply_uploaded_suitable_area_column_mappings(
        self,
        *,
        gdf,
        source_path: str,
        suitable_area_id_column: Optional[str],
        effective_area_column: Optional[str],
        slope_mean_column: Optional[str],
        aspect_mean_column: Optional[str],
    ):
        rename_map: Dict[str, str] = {}
        mapping_inputs = {
            "suitable_area_id": self._normalize_optional_str(suitable_area_id_column),
            "effective_area_m2": self._normalize_optional_str(effective_area_column),
            "slope_mean": self._normalize_optional_str(slope_mean_column),
            "aspect_mean": self._normalize_optional_str(aspect_mean_column),
        }

        for canonical, raw_name in mapping_inputs.items():
            if not raw_name:
                continue
            if raw_name not in gdf.columns:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "suitable_areas_column_missing",
                        "message": f"Mapped column '{raw_name}' was not found in uploaded suitable-area data.",
                        "canonical_column": canonical,
                        "path": source_path,
                    },
                )
            if canonical not in gdf.columns:
                rename_map[raw_name] = canonical

        if rename_map:
            gdf = gdf.rename(columns=rename_map)

        gdf.attrs["source_path"] = str(source_path)
        return gdf

    def _missing_required_suitable_area_fields(self, gdf) -> list[str]:
        required = ["suitable_area_id", "effective_area_m2", "slope_mean", "aspect_mean"]
        return [col for col in required if col not in gdf.columns]

    def _enrich_uploaded_suitable_areas_from_existing_artifact(
        self,
        *,
        upload_gdf,
        existing_gdf,
        source_path: str,
        missing_fields: list[str],
    ):
        try:
            import geopandas as gpd
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "geopandas_missing",
                    "message": "geopandas is required to auto-enrich uploaded suitable-area data.",
                    "detail": str(exc),
                },
            ) from exc

        if getattr(existing_gdf, "crs", None) is None:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "upstream_suitable_areas_crs_missing",
                    "message": "Existing suitable-area artifact has no CRS, so upload auto-enrichment cannot proceed.",
                },
            )

        upload_native = upload_gdf.copy()
        if str(upload_native.crs) != str(existing_gdf.crs):
            try:
                upload_native = upload_native.to_crs(existing_gdf.crs)
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "suitable_areas_reprojection_failed",
                        "message": "Failed to align uploaded suitable-area CRS with existing workflow artifact.",
                        "details": str(exc),
                    },
                ) from exc

        working = upload_native.copy()
        working["_upload_row_id"] = range(len(working))
        centroid_gdf = gpd.GeoDataFrame(
            working[["_upload_row_id"]].copy(),
            geometry=working.geometry.centroid,
            crs=working.crs,
        )
        candidate_cols = ["geometry"] + [c for c in ["suitable_area_id", "effective_area_m2", "slope_mean", "aspect_mean"] if c in existing_gdf.columns]
        existing_subset = existing_gdf[candidate_cols].copy()
        existing_subset["_existing_row_id"] = range(len(existing_subset))

        try:
            joined = gpd.sjoin(
                centroid_gdf,
                existing_subset,
                how="left",
                predicate="within",
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "suitable_areas_auto_enrich_failed",
                    "message": "Spatial join failed while enriching uploaded suitable-area data.",
                    "details": str(exc),
                },
            ) from exc

        matched_row_ids = {
            int(row_id)
            for row_id in joined.loc[joined["_existing_row_id"].notna(), "_upload_row_id"].tolist()
        }
        all_row_ids = {int(row_id) for row_id in working["_upload_row_id"].tolist()}
        unmatched_row_ids = sorted(all_row_ids.difference(matched_row_ids))

        if unmatched_row_ids:
            matched_joined = joined.loc[joined["_upload_row_id"].isin(matched_row_ids)].copy()
            fallback_gdf = gpd.GeoDataFrame(
                working.loc[working["_upload_row_id"].isin(unmatched_row_ids), ["_upload_row_id"]].copy(),
                geometry=working.loc[working["_upload_row_id"].isin(unmatched_row_ids), "geometry"],
                crs=working.crs,
            )
            try:
                fallback_joined = gpd.sjoin(
                    fallback_gdf,
                    existing_subset,
                    how="left",
                    predicate="intersects",
                )
            except Exception:
                fallback_joined = fallback_gdf.copy()
                fallback_joined["_existing_row_id"] = pd.NA

            joined = pd.concat([matched_joined, fallback_joined], ignore_index=False, sort=False)

        dup_counts = joined.groupby("_upload_row_id")["_existing_row_id"].nunique(dropna=True)
        ambiguous_rows = [int(idx) for idx, count in dup_counts.items() if int(count) > 1]
        if ambiguous_rows:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_auto_enrich_ambiguous",
                    "message": "Uploaded suitable-area geometries matched multiple existing workflow areas.",
                    "rows": ambiguous_rows[:20],
                },
            )

        joined_unique = (
            joined.sort_values(["_upload_row_id"])
            .drop_duplicates(subset=["_upload_row_id"], keep="first")
            .set_index("_upload_row_id")
        )
        unmatched_rows = [
            int(row_id)
            for row_id, value in joined_unique["_existing_row_id"].items()
            if pd.isna(value)
        ]
        if unmatched_rows:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_auto_enrich_unmatched",
                    "message": (
                        "Uploaded suitable-area enrichment could not be completed from existing workflow context."
                    ),
                    "rows": unmatched_rows[:20],
                    "missing_fields": list(missing_fields),
                },
            )

        enriched = upload_native.copy()
        enriched["_upload_row_id"] = range(len(enriched))
        for field in missing_fields:
            if field not in joined_unique.columns:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "error": "suitable_areas_auto_enrich_source_missing",
                        "message": f"Existing workflow artifact is missing '{field}' required for upload enrichment.",
                    },
                )
            enriched[field] = enriched["_upload_row_id"].map(joined_unique[field].to_dict())

        enriched = enriched.drop(columns=["_upload_row_id"])
        enriched.attrs["source_path"] = str(source_path)
        return enriched

    def _finalize_suitable_areas_gdf(self, *, gdf, source_mode: str, source_path: str):
        required = ["geometry", "suitable_area_id", "effective_area_m2", "slope_mean", "aspect_mean"]
        missing = [c for c in required if c not in gdf.columns]
        if missing:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_schema_invalid",
                    "message": "Suitable-area input is missing required columns after normalization.",
                    "missing_columns": missing,
                    "source_mode": source_mode,
                    "path": source_path,
                },
            )

        out = gdf.copy()
        if out.geometry.dropna().empty:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_geometry_missing",
                    "message": "Suitable-area input contains no valid geometries after normalization.",
                    "source_mode": source_mode,
                    "path": source_path,
                },
            )

        out["suitable_area_id"] = pd.to_numeric(out["suitable_area_id"], errors="coerce")
        out["effective_area_m2"] = pd.to_numeric(out["effective_area_m2"], errors="coerce")
        out["slope_mean"] = pd.to_numeric(out["slope_mean"], errors="coerce")
        out["aspect_mean"] = pd.to_numeric(out["aspect_mean"], errors="coerce")

        null_mask = (
            out["suitable_area_id"].isna()
            | out["effective_area_m2"].isna()
            | out["slope_mean"].isna()
            | out["aspect_mean"].isna()
        )
        if bool(null_mask.any()):
            bad_rows = out.index[null_mask].tolist()[:20]
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "suitable_areas_invalid_values",
                    "message": "Suitable-area input contains null or non-numeric required values after normalization.",
                    "rows": [int(x) for x in bad_rows],
                    "source_mode": source_mode,
                    "path": source_path,
                },
            )

        out["suitable_area_id"] = out["suitable_area_id"].astype(int)
        if not out["suitable_area_id"].is_unique:
            duplicates = out["suitable_area_id"][out["suitable_area_id"].duplicated()].tolist()[:20]
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "duplicate_suitable_area_ids",
                    "message": "Suitable-area input contains duplicate suitable_area_id values.",
                    "duplicates": [int(x) for x in duplicates],
                    "source_mode": source_mode,
                    "path": source_path,
                },
            )

        out = out.reset_index(drop=True)
        out.attrs["source_path"] = str(source_path)
        out.attrs["source_mode"] = str(source_mode)
        return out

    @staticmethod
    def _normalize_optional_str(value: Any) -> Optional[str]:
        if value is None:
            return None
        s = str(value).strip()
        return s or None
