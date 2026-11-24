from __future__ import annotations

import logging
import math
import os
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.calculations.spatial import (
    compute_mean_latitude,
    detect_angular_crs_from_proj_and_region,
    parse_grass_key_value_text,
)
from backend.app.config import settings
from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.parquet_suitable_areas import SuitableAreasParquetRepository
from backend.app.services.solar.artifacts.parquet_suitable_areas_artifacts import (
    SuitableAreasParquetArtifacts,
)
from backend.app.services.solar.artifacts.parquet_suitable_areas_support import (
    SuitableAreasParquetResolver,
    SuitableAreasParquetRunner,
)
from backend.app.utils.geodata import (
    cleanup_empty_dir,
    rel_path_for_db,
    sanitize_grass_name,
    to_container_path,
)
from backend.app.utils.geodata_storage import GeodataStorageService
from backend.app.utils.geodata_vector import GeodataVectorService

logger = logging.getLogger(__name__)
_RESULT_MANIFEST = ResultManifest()
_GEODATA_STORAGE = GeodataStorageService()
_GEODATA_VECTOR = GeodataVectorService()


class SuitableAreasParquetService:
    def __init__(
        self,
        *,
        db: Session,
        repository: Optional[SuitableAreasParquetRepository] = None,
        resolver: Optional[SuitableAreasParquetResolver] = None,
        runner: Optional[SuitableAreasParquetRunner] = None,
        artifacts: Optional[SuitableAreasParquetArtifacts] = None,
    ) -> None:
        self.db = db
        self.repository = repository or SuitableAreasParquetRepository(db)
        self.resolver = resolver or SuitableAreasParquetResolver(repository=self.repository)
        self.runner = runner or SuitableAreasParquetRunner()
        self.artifacts = artifacts or SuitableAreasParquetArtifacts()

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str],
        suitable_areas_file: Optional[UploadFile],
        building_id_column_in_footprints: Optional[str],
        suitable_area_id_column: Optional[str],
        effective_area_column: Optional[str] = None,
        slope_min: float = 10.0,
        slope_max: float = 45.0,
        aspect_min: float = 230.0,
        aspect_max: float = 320.0,
        include_flat_roofs: bool = True,
        flat_slope_max: float = 10.0,
        include_geometry: bool = True,
        roof_mask_raster: Optional[str] = "roof_mask",
    ) -> Dict[str, Any]:
        """Suitable roof areas: pitched cells within the slope/aspect ranges, plus (when
        ``include_flat_roofs``) flat cells with slope < ``flat_slope_max``, any aspect."""
        flat_slope_max_deg = float(flat_slope_max) if include_flat_roofs else None
        location, mapset, input_dsm_raster, smoothed_dsm, slope_raster, aspect_raster = (
            self._resolve_slope_aspect_context_for_session(
                user_id=user_id,
                session_id=session_id,
            )
        )

        if not actinia_owner:
            raise HTTPException(
                status_code=401,
                detail={"error": "owner_missing", "message": "actinia_owner is required"},
            )

        fs_owner = sanitize_grass_name(actinia_owner.replace("-", "_"))
        effective_area_col_requested = (effective_area_column or "").strip() or None
        effective_area_col_final = "effective_area_m2"

        parquet_host_path = os.path.join(
            settings.FILE_STORAGE_ROOT,
            "suitable_areas",
            f"{location}",
            f"{mapset}",
            "suitable_areas.parquet",
        )

        tmp_dir_host = os.path.join(
            settings.WORKSPACE_TMP_HOST_ROOT,
            f"session_{session_id}",
            "suitable_areas",
        )
        os.makedirs(tmp_dir_host, exist_ok=True)

        geojson_host_path = os.path.join(tmp_dir_host, "suitable_areas_tmp.geojson")
        geojson_container_path = to_container_path(
            geojson_host_path,
            settings.WORKSPACE_TMP_HOST_ROOT,
            settings.WORKSPACE_TMP_CONTAINER_ROOT,
        )

        suitable_vector: Optional[str] = None
        footprints_vector: Optional[str] = None
        import_result: Optional[Dict[str, Any]] = None

        try:
            uploaded_vector_name: Optional[str] = None
            if suitable_areas_file is not None:
                import_result = self._import_suitable_areas_into_grass_from_upload(
                    user_id=user_id,
                    location=location,
                    mapset=mapset,
                    actinia_owner=actinia_owner,
                    suitable_areas_file=suitable_areas_file,
                    suitable_area_id_column=suitable_area_id_column,
                )
                uploaded_vector_name = import_result["chosen_suitable_areas_vector"]

            # Footprint building IDs are set first: computed suitable areas are split
            # along footprint edges while they are built, so each area belongs to
            # exactly one building.
            footprints_vector = self._resolve_buildings_vector_for_session(
                user_id=user_id,
                session_id=session_id,
                location=location,
                fs_owner=fs_owner,
            )
            self.runner.prepare_footprint_building_ids(
                location=location,
                mapset=mapset,
                fs_owner=fs_owner,
                footprints_vector=str(footprints_vector),
                building_id_column_in_footprints=building_id_column_in_footprints,
            )

            enrich = self._run_build_suitable_areas(
                user_id=user_id,
                session_id=session_id,
                actinia_owner=actinia_owner,
                uploaded_suitable_vector=uploaded_vector_name,
                footprints_vector=str(footprints_vector),
                roof_mask_raster=roof_mask_raster,
                slope_min_deg=float(slope_min),
                slope_max_deg=float(slope_max),
                aspect_min_deg=float(aspect_min),
                aspect_max_deg=float(aspect_max),
                flat_slope_max_deg=flat_slope_max_deg,
            )
            suitable_vector = enrich["suitable_vector"]
            building_id_assignment = enrich["building_id_assignment"]

            self.runner.prepare_vectors_join_and_export_geojson(
                location=location,
                mapset=mapset,
                fs_owner=fs_owner,
                suitable_vector=str(suitable_vector),
                footprints_vector=str(footprints_vector),
                building_id_from_value=(building_id_assignment == "split_by_footprint"),
                slope_min=float(slope_min),
                slope_max=float(slope_max),
                aspect_min=float(aspect_min),
                aspect_max=float(aspect_max),
                geojson_container_path=geojson_container_path,
                geojson_host_path=geojson_host_path,
            )

            out = self.artifacts.build_geo_parquet_from_geojson_with_latlon(
                geojson_host_path=geojson_host_path,
                parquet_host_path=parquet_host_path,
                suitable_area_id_column=suitable_area_id_column,
                effective_area_column=effective_area_col_requested,
                include_geometry=include_geometry,
            )
            suitable_vector_source = "uploaded" if uploaded_vector_name else "computed"

            job_parameters: Dict[str, Any] = {
                "location": location,
                "mapset": mapset,
                "suitable_vector": suitable_vector,
                "suitable_vector_source": suitable_vector_source,
                "footprints_vector": footprints_vector,
                "building_id_column_in_footprints": building_id_column_in_footprints,
                "building_id_assignment": building_id_assignment,
                "suitable_area_id_column": suitable_area_id_column,
                "include_geometry": include_geometry,
                "effective_area_column": effective_area_col_final,
                "effective_area_source_column": effective_area_col_requested,
                "parquet_path": parquet_host_path,
                "suitable_areas_count": out.get("suitable_areas_count"),
                "result_manifest": _RESULT_MANIFEST.unique_manifest(
                    [
                        _RESULT_MANIFEST.result_entry(
                            result_type="vector",
                            result_format="grass_vector",
                            path=_RESULT_MANIFEST.grass_vector_uri(location=location, mapset=mapset, name=str(suitable_vector)),
                            metadata={"name": str(suitable_vector), "role": "suitable_vector"},
                        ),
                        _RESULT_MANIFEST.result_entry(
                            result_type="vector",
                            result_format="grass_vector",
                            path=_RESULT_MANIFEST.grass_vector_uri(location=location, mapset=mapset, name=str(footprints_vector)),
                            metadata={"name": str(footprints_vector), "role": "footprints_vector"},
                        ),
                        _RESULT_MANIFEST.result_entry(
                            result_type="vector" if include_geometry else "tabular",
                            result_format="geoparquet" if include_geometry else "parquet",
                            path=parquet_host_path,
                            metadata={"suitable_areas_count": out.get("suitable_areas_count")},
                        ),
                    ]
                ),
            }
            if suitable_vector_source == "computed":
                job_parameters.update(
                    {
                        "slope_min": slope_min,
                        "slope_max": slope_max,
                        "aspect_min": aspect_min,
                        "aspect_max": aspect_max,
                        "include_flat_roofs": include_flat_roofs,
                        "flat_slope_max": flat_slope_max_deg,
                        "roof_mask_raster": roof_mask_raster,
                    }
                )

            job = self.repository.insert_job(
                user_id=user_id,
                job_type="suitable_areas_parquet",
                status="finished",
                error_message=None,
                parameters=job_parameters,
            )

            _VALKEY_CACHE.set_suitable_areas_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=location,
                mapset=mapset,
                parquet_path=parquet_host_path,
                include_geometry=include_geometry,
                effective_area_column=effective_area_col_final,
            )

            response: Dict[str, Any] = {
                "status": "finished",
                "message": "Suitable areas parquet created successfully.",
                "location": location,
                "mapset": mapset,
                "session_id": session_id,
                "suitable_vector": suitable_vector,
                "suitable_vector_source": suitable_vector_source,
                "suitable_areas_count": out.get("suitable_areas_count"),
                "effective_area_column": effective_area_col_final,
                "parquet_path": parquet_host_path,
                "warnings": list((import_result or {}).get("warnings") or []),
                "imports_summary": dict((import_result or {}).get("imports_summary") or {}),
                "imported_vectors": list((import_result or {}).get("imported_vectors") or []),
                "chosen_suitable_areas_vector": str(suitable_vector),
                "result_manifest": (job.parameters or {}).get("result_manifest", []),
            }
            if suitable_vector_source == "computed":
                response.update(
                    {
                        "slope_min": slope_min,
                        "slope_max": slope_max,
                        "aspect_min": aspect_min,
                        "aspect_max": aspect_max,
                        "include_flat_roofs": include_flat_roofs,
                        "flat_slope_max": flat_slope_max_deg,
                        "roof_type_counts": out.get("roof_type_counts") or {},
                    }
                )
            return response
        finally:
            try:
                if os.path.exists(geojson_host_path):
                    os.remove(geojson_host_path)
            except Exception:
                pass
            try:
                if os.path.isdir(tmp_dir_host) and not os.listdir(tmp_dir_host):
                    os.rmdir(tmp_dir_host)
            except Exception:
                pass

    def _resolve_slope_aspect_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str, str]:
        return self.resolver.resolve_slope_aspect_context_for_session(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
        )

    def _resolve_buildings_vector_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        fs_owner: str,
    ) -> str:
        return self.resolver.resolve_buildings_vector_for_session(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
            location=location,
            fs_owner=fs_owner,
        )

    def _insert_file_row(
        self,
        *,
        user_id: int,
        stored_filename: str,
        rel_path: str,
        file_type: str,
        validation_status: str,
        projection_epsg: Optional[int],
        validation_error: Optional[str] = None,
    ) -> None:
        self.repository.insert_file_row(
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=rel_path,
            file_type=file_type,
            validation_status=validation_status,
            projection_epsg=projection_epsg,
            validation_error=validation_error,
        )

    def _import_suitable_areas_into_grass_from_upload(
        self,
        *,
        user_id: int,
        location: str,
        mapset: str,
        actinia_owner: str,
        suitable_areas_file: UploadFile,
        suitable_area_id_column: Optional[str] = None,
        override_projection: bool = False,
        preferred_layer: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not suitable_areas_file or not suitable_areas_file.filename:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_file", "message": "suitable_areas_file is required"},
            )

        storage_root = str(settings.FILE_STORAGE_ROOT or "").strip()
        if not storage_root:
            raise RuntimeError("FILE_STORAGE_ROOT is not set.")
        tmp_root = str(settings.WORKSPACE_TMP_HOST_ROOT or "").strip()
        if not tmp_root:
            raise RuntimeError("WORKSPACE_TMP_HOST_ROOT is not set.")
        tmp_container_root = str(settings.WORKSPACE_TMP_CONTAINER_ROOT or "").strip()
        if not tmp_container_root:
            raise RuntimeError("WORKSPACE_TMP_CONTAINER_ROOT is not set.")
        userdata_container_root = str(settings.USERDATA_CONTAINER_ROOT or "").strip()
        if not userdata_container_root:
            raise RuntimeError("USERDATA_CONTAINER_ROOT is not set.")

        if not actinia_owner:
            raise HTTPException(
                status_code=401,
                detail={"error": "owner_missing", "message": "actinia_owner is required"},
            )

        fs_owner = sanitize_grass_name(actinia_owner.replace("-", "_"))

        saved = _GEODATA_STORAGE.save_upload_under_storage_vector(
            file=suitable_areas_file,
            storage_root=tmp_root,
            username=fs_owner,
            session_id=mapset,
        )
        original_upload_host_path = saved["host_path"]
        saved_name = saved["saved_name"]
        is_zip = saved["is_zip"]
        stored_filename = os.path.basename(suitable_areas_file.filename or saved_name)
        file_ext = os.path.splitext(stored_filename)[1].lower().lstrip(".") or "unknown"
        rel_path_initial = rel_path_for_db(
            original_upload_host_path,
            primary_root=storage_root,
            secondary_root=tmp_root,
        )

        uploads_root = os.path.join(storage_root, "uploads", location, mapset)
        os.makedirs(uploads_root, exist_ok=True)

        host_path = original_upload_host_path
        final_upload_host_path = original_upload_host_path
        if is_zip:
            try:
                host_path = _GEODATA_STORAGE.unzip_shapefile_zip(original_upload_host_path)
            except HTTPException as e:
                self._insert_file_row(
                    user_id=user_id,
                    stored_filename=stored_filename,
                    rel_path=rel_path_initial,
                    file_type="zip",
                    validation_status="invalid_content",
                    projection_epsg=None,
                    validation_error=str(e.detail),
                )
                raise
            final_upload_host_path = self._unique_dest_path(
                os.path.join(uploads_root, os.path.basename(original_upload_host_path))
            )
            if final_upload_host_path != original_upload_host_path:
                os.replace(original_upload_host_path, final_upload_host_path)
            saved_name = os.path.basename(final_upload_host_path)
        else:
            final_upload_host_path = self._unique_dest_path(
                os.path.join(uploads_root, os.path.basename(original_upload_host_path))
            )
            if final_upload_host_path != original_upload_host_path:
                os.replace(original_upload_host_path, final_upload_host_path)
            host_path = final_upload_host_path
            saved_name = os.path.basename(final_upload_host_path)
            cleanup_empty_dir(saved.get("target_dir", ""), stop_at=tmp_root)
        rel_path_final = os.path.relpath(final_upload_host_path, storage_root).replace("\\", "/")

        try:
            info = _GEODATA_VECTOR.detect_vector_info(host_path)
        except HTTPException as ex:
            if ex.status_code == 415:
                self._insert_file_row(
                    user_id=user_id,
                    stored_filename=stored_filename,
                    rel_path=rel_path_final,
                    file_type=("zip" if is_zip else file_ext),
                    validation_status="invalid_format",
                    projection_epsg=None,
                    validation_error=str(ex.detail),
                )
            raise

        if info.get("data_kind") != "vector":
            self._insert_file_row(
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=rel_path_final,
                file_type=("zip" if is_zip else file_ext),
                validation_status="invalid_format",
                projection_epsg=None,
                validation_error=f"Expected vector dataset; got {info.get('data_kind')}",
            )
            raise HTTPException(
                status_code=415,
                detail={
                    "error": "unsupported_format",
                    "message": f"Expected vector dataset; got {info.get('data_kind')}",
                },
            )

        data_format = info.get("format")
        gpkg_layers: List[str] = info.get("gpkg_layers", []) or []
        warnings: List[str] = info.get("warnings", []) or []

        if is_zip:
            container_path = to_container_path(host_path, tmp_root, tmp_container_root)
        else:
            container_path = to_container_path(host_path, storage_root, userdata_container_root)

        base = os.path.splitext(os.path.basename(suitable_areas_file.filename or saved_name))[0]
        base = sanitize_grass_name(base)

        if data_format == "gpkg" and not gpkg_layers:
            self._insert_file_row(
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=rel_path_final,
                file_type="gpkg",
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error="No vector layers found in GeoPackage.",
            )
            raise HTTPException(
                status_code=422,
                detail={"error": "no_vector_layers", "message": "No vector layers found in GeoPackage."},
            )

        import_out = self.runner.import_suitable_areas_layers(
            location=location,
            mapset=mapset,
            fs_owner=fs_owner,
            container_path=container_path,
            base=base,
            data_format=data_format,
            gpkg_layers=gpkg_layers,
            preferred_layer=preferred_layer,
            override_projection=override_projection,
        )
        imports_summary = import_out["imports_summary"]
        imported_vectors = import_out["imported_vectors"]
        polygon_candidates = import_out["polygon_candidates"]
        if not polygon_candidates:
            self._insert_file_row(
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=rel_path_final,
                file_type=("zip" if is_zip else str(data_format or file_ext)),
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error="Imported suitable_areas layer(s) are not polygon geometries.",
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "not_polygon",
                    "message": "Imported suitable_areas layer(s) are not polygon geometries.",
                    "imported_vectors": imported_vectors,
                },
            )

        chosen_vector = str(import_out.get("chosen_vector") or sorted(polygon_candidates)[0])
        epsg_detected = info.get("epsg")
        self._insert_file_row(
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=rel_path_final,
            file_type=("zip" if is_zip else str(data_format or file_ext)),
            validation_status="validated",
            projection_epsg=int(epsg_detected) if epsg_detected is not None else None,
        )

        job = self.repository.insert_job(
            user_id=user_id,
            job_type="import_suitable_areas",
            status="finished",
            error_message=None,
            parameters={
                "location": location,
                "mapset": mapset,
                "saved_name": saved_name,
                "format": data_format,
                "warnings": warnings,
                "imports_summary": imports_summary,
                "imported_vectors": imported_vectors,
                "polygon_candidates": polygon_candidates,
                "chosen_vector": chosen_vector,
                "suitable_area_id_column": suitable_area_id_column,
                "override_projection": override_projection,
                "preferred_layer": preferred_layer,
                "result_manifest": _RESULT_MANIFEST.unique_manifest(
                    [
                        _RESULT_MANIFEST.result_entry(
                            result_type="vector",
                            result_format="grass_vector",
                            path=_RESULT_MANIFEST.grass_vector_uri(location=location, mapset=mapset, name=str(v)),
                            metadata={"name": str(v)},
                        )
                        for v in imported_vectors
                    ]
                ),
            },
        )

        if is_zip:
            tmp_target_dir = str(saved.get("target_dir") or "").strip()
            if tmp_target_dir:
                try:
                    os_removed_dir = os.path.dirname(host_path)
                    if os.path.commonpath(
                        [os.path.abspath(os_removed_dir), os.path.abspath(tmp_target_dir)]
                    ) == os.path.abspath(tmp_target_dir):
                        import shutil

                        shutil.rmtree(os_removed_dir, ignore_errors=True)
                except Exception:
                    pass
                cleanup_empty_dir(tmp_target_dir, stop_at=tmp_root)

        return {
            "job_id": int(job.id),
            "location": location,
            "mapset": mapset,
            "warnings": warnings,
            "imports_summary": imports_summary,
            "imported_vectors": imported_vectors,
            "chosen_suitable_areas_vector": chosen_vector,
            "result_manifest": (job.parameters or {}).get("result_manifest", []),
        }

    def _run_build_suitable_areas(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str],
        uploaded_suitable_vector: Optional[str],
        footprints_vector: Optional[str],
        roof_mask_raster: Optional[str],
        slope_min_deg: float,
        slope_max_deg: float,
        aspect_min_deg: float,
        aspect_max_deg: float,
        flat_slope_max_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        location, mapset, input_dsm_raster, smoothed_dsm, slope_raster, aspect_raster = (
            self._resolve_slope_aspect_context_for_session(
                user_id=user_id,
                session_id=session_id,
            )
        )

        return self.runner.run_suitable_areas_vector_workflow(
            location=location,
            mapset=mapset,
            input_dsm_raster=input_dsm_raster,
            slope_raster=slope_raster,
            aspect_raster=aspect_raster,
            actinia_owner=actinia_owner,
            uploaded_suitable_vector=uploaded_suitable_vector,
            footprints_vector=footprints_vector,
            roof_mask_raster=roof_mask_raster,
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            aspect_min_deg=aspect_min_deg,
            aspect_max_deg=aspect_max_deg,
            compute_cell_area_from_region=self._compute_cell_area_from_region,
            flat_slope_max_deg=flat_slope_max_deg,
        )

    def _compute_cell_area_from_region(
        self,
        proj_out: str,
        region_out: str,
    ) -> Tuple[float, bool, Optional[float], float, float]:
        vals = parse_grass_key_value_text(region_out or "")
        is_degree_detected = detect_angular_crs_from_proj_and_region(
            proj_out=proj_out,
            region_out=region_out,
            region_values=vals,
        )
        if not is_degree_detected:
            # Keep local fallback tokens that are not fully covered by shared detection.
            txt = ((proj_out or "") + "\n" + (region_out or "")).lower()
            if ("units=degree" in txt) or ("unit=degrees" in txt):
                is_degree_detected = True

        north_str = vals.get("north") or vals.get("n")
        south_str = vals.get("south") or vals.get("s")
        nsres_str = vals.get("nsres") or vals.get("ns_res") or vals.get("nsresolution")
        ewres_str = vals.get("ewres") or vals.get("ew_res") or vals.get("ewresolution")

        if nsres_str is None or ewres_str is None:
            raise RuntimeError(
                f"cell_area: missing nsres/ewres in region output (keys: {list(vals.keys())})"
            )

        try:
            nsres_val = float(nsres_str)
            ewres_val = float(ewres_str)
        except ValueError as ex:
            raise RuntimeError(
                f"cell_area: cannot parse nsres/ewres values "
                f"nsres={nsres_str!r}, ewres={ewres_str!r}"
            ) from ex

        mean_lat: Optional[float] = None
        if north_str is not None and south_str is not None:
            try:
                mean_lat = compute_mean_latitude(float(north_str), float(south_str))
            except ValueError:
                logger.warning(
                    "cell_area_from_region: could not parse north/south values: %r / %r",
                    north_str,
                    south_str,
                )

        meters_per_deg = 111_195.0
        if is_degree_detected:
            if mean_lat is None:
                logger.warning(
                    "cell_area_from_region: degree-based CRS but missing mean_lat; "
                    "falling back to cos(phi)=1.0."
                )
                cos_phi = 1.0
            else:
                cos_phi = max(1e-6, math.cos(math.radians(mean_lat)))

            cell_height_m = nsres_val * meters_per_deg
            cell_width_m = ewres_val * meters_per_deg * cos_phi
            cell_area_m2 = cell_height_m * cell_width_m
            return cell_area_m2, True, mean_lat, cell_height_m, cell_width_m

        cell_height_m = nsres_val
        cell_width_m = ewres_val
        cell_area_m2 = cell_height_m * cell_width_m
        return cell_area_m2, False, mean_lat, cell_height_m, cell_width_m

    @staticmethod
    def _unique_dest_path(path: str) -> str:
        p = os.path.abspath(path)
        if not os.path.exists(p):
            return p
        base = os.path.basename(p)
        stem, ext = os.path.splitext(base)
        parent = os.path.dirname(p)
        i = 1
        while True:
            cand = os.path.join(parent, f"{stem}_{i}{ext}")
            if not os.path.exists(cand):
                return cand
            i += 1
