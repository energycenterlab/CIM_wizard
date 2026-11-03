from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import os
import shutil

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.actinia_workspace import ActiniaWorkspace
from backend.app.core.result_manifest import ResultManifest
from backend.app.db.repositories.synthetic_dsm import SyntheticDSMRepository
from backend.app.services.solar.terrain.synthetic_dsm_support import SyntheticDSMResolver
from backend.app.utils.files import unique_dest_path, unzip_shapefile_zip_to_dir
from backend.app.utils.geodata import (
    cleanup_empty_dir,
    rel_path_for_db,
    sanitize_grass_name,
    to_container_path,
)
from backend.app.utils.geodata_storage import GeodataStorageService
from backend.app.utils.geodata_vector import GeodataVectorService
from backend.app.utils.actinia_runner import ActiniaRunner

_ACTINIA_RUNNER = ActiniaRunner()
_RESULT_MANIFEST = ResultManifest()
_GEODATA_STORAGE = GeodataStorageService()
_GEODATA_VECTOR = GeodataVectorService()


class SyntheticDSMImporter:
    """Upload/import layer for synthetic DSM workflows."""

    def __init__(
        self,
        *,
        repository: SyntheticDSMRepository,
        resolver: Optional[SyntheticDSMResolver] = None,
    ) -> None:
        self.repository = repository
        self.resolver = resolver or SyntheticDSMResolver()
        self.workspace = ActiniaWorkspace()

    def import_vector_from_upload(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str],
        location_user_tag: Optional[str],
        mapset_name: str,
        vector_file: UploadFile,
        epsg_override: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Save and import a vector dataset into GRASS (v.import), creating/using a
        location based on the detected EPSG code.

        Upload organization (final):
          userdata/uploads/<location>/<mapset>/...

        Notes:
          - If ZIP: ZIP stays in userdata uploads; extracted data stays in workspace/tmp.
          - If non-ZIP: file is moved from workspace/tmp into userdata uploads and imported from there.
        """
        self._validate_mapset_name(mapset_name=mapset_name)
        owner_user, fs_owner = self._validate_and_resolve_owner(actinia_owner=actinia_owner)
        storage_root, tmp_root = self.resolver.resolve_storage_paths()

        saved = self._save_vector_upload(
            vector_file=vector_file,
            tmp_root=tmp_root,
            fs_owner=fs_owner,
            mapset_name=mapset_name,
        )
        upload_host_path, saved_name, is_zip, stored_filename, rel_path_current = self._resolve_saved_vector_metadata(
            saved=saved,
            vector_file=vector_file,
            storage_root=storage_root,
            tmp_root=tmp_root,
        )

        import_host_path = self._prepare_vector_source_for_single_import(
            db=db,
            user_id=user_id,
            mapset_name=mapset_name,
            upload_host_path=upload_host_path,
            is_zip=is_zip,
            stored_filename=stored_filename,
            rel_path_current=rel_path_current,
        )

        data_format, use_epsg, skip_proj_check, gpkg_layers, warnings = self._analyze_vector_dataset(
            db=db,
            user_id=user_id,
            source_host_path=import_host_path,
            stored_filename=stored_filename,
            rel_path=rel_path_current,
            is_zip=is_zip,
            use_zip_file_type_for_validation=True,
            epsg_override=epsg_override,
            missing_epsg_message="Projection/CRS not found in the uploaded file. Please provide EPSG.",
        )

        location, mapset = self._ensure_location_and_mapset(
            actinia_owner=str(actinia_owner),
            location_user_tag=location_user_tag,
            use_epsg=use_epsg,
            mapset_name=mapset_name,
            owner_user=owner_user,
        )

        upload_host_path, rel_path_final = self._stage_upload_to_final_storage(
            upload_host_path=upload_host_path,
            storage_root=storage_root,
            tmp_root=tmp_root,
            location=location,
            mapset=mapset,
            cleanup_target_dir=saved.get("target_dir", ""),
            cleanup_staging=True,
        )

        container_path = self._resolve_vector_container_path(
            is_zip=is_zip,
            import_host_path=import_host_path,
            upload_host_path=upload_host_path,
            storage_root=storage_root,
        )

        self._insert_file_row(
            db=db,
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=rel_path_final,
            file_type=("zip" if is_zip else data_format),
            validation_status="validated",
            projection_epsg=use_epsg,
        )

        imports_summary = self._run_vector_imports(
            location=location,
            mapset=mapset,
            owner_user=owner_user,
            container_path=container_path,
            data_format=data_format,
            gpkg_layers=gpkg_layers,
            stored_filename=stored_filename,
            saved_name=saved_name,
            vector_file=vector_file,
            skip_proj_check=skip_proj_check,
        )

        parameters = self._build_import_parameters(
            location=location,
            mapset=mapset,
            owner_user=owner_user,
            session_id=session_id,
            data_format=data_format,
            use_epsg=use_epsg,
            imports_summary=imports_summary,
            warnings=warnings,
        )

        self._insert_job_row(
            db=db,
            user_id=user_id,
            job_type="upload_import_vector",
            status="finished",
            parameters=parameters,
        )

        return {
            "status": "finished",
            "location": location,
            "mapset": mapset,
            "epsg": use_epsg,
            "imports": imports_summary,
            "warnings": warnings,
            "result_manifest": parameters.get("result_manifest", []),
        }

    def upload_import_vector_and_rasters_combined(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        mapset_name: str,
        vector_file: UploadFile,
        dsm_file: UploadFile | None,
        dtm_file: UploadFile | None,
        epsg_override: int | None,
        actinia_owner: str | None,
        location_user_tag: Optional[str],
        fs_owner: str,
    ) -> Dict[str, Any]:
        """
        Save and import vector + optional DSM/DTM in one runner flow.

        Runner version: executes GRASS modules via docker exec (grass_exec) instead of Actinia process chains.
        """
        self._validate_mapset_name(mapset_name=mapset_name)

        fs_owner_safe = self.workspace.fs_owner_safe(fs_owner)
        storage_root, tmp_root = self.resolver.resolve_storage_paths()

        saved_vec = self._save_vector_upload(
            vector_file=vector_file,
            tmp_root=tmp_root,
            fs_owner=fs_owner_safe,
            mapset_name=mapset_name,
        )
        vec_upload_host_path, _vec_saved_name, vec_is_zip, vec_stored_filename, vec_rel_path = self._resolve_saved_vector_metadata(
            saved=saved_vec,
            vector_file=vector_file,
            storage_root=storage_root,
            tmp_root=tmp_root,
        )
        vec_host_path = vec_upload_host_path

        if vec_is_zip:
            try:
                vec_host_path = _GEODATA_STORAGE.unzip_shapefile_zip(vec_host_path)
            except HTTPException as e:
                self._insert_file_row(
                    db=db,
                    user_id=user_id,
                    stored_filename=vec_stored_filename,
                    rel_path=vec_rel_path,
                    file_type="zip",
                    validation_status="invalid_content",
                    projection_epsg=None,
                    validation_error=str(e.detail),
                )
                raise

        data_format, use_epsg, skip_proj_check, _gpkg_layers, warnings = self._analyze_vector_dataset(
            db=db,
            user_id=user_id,
            source_host_path=vec_host_path,
            stored_filename=vec_stored_filename,
            rel_path=vec_rel_path,
            is_zip=vec_is_zip,
            use_zip_file_type_for_validation=False,
            epsg_override=epsg_override,
            missing_epsg_message="Projection/CRS not found in vector. Please provide EPSG.",
        )

        owner_user = self._require_owner_user(actinia_owner=actinia_owner)

        vec_base_name = sanitize_grass_name(os.path.splitext(os.path.basename(vec_stored_filename))[0])
        vector_map_name = f"{vec_base_name}_input"

        location, mapset = self._ensure_location_and_mapset(
            actinia_owner=str(actinia_owner),
            location_user_tag=location_user_tag,
            use_epsg=use_epsg,
            mapset_name=mapset_name,
            owner_user=owner_user,
        )

        vec_upload_host_path, vec_rel_path = self._stage_upload_to_final_storage(
            upload_host_path=vec_upload_host_path,
            storage_root=storage_root,
            tmp_root=tmp_root,
            location=location,
            mapset=mapset,
            cleanup_target_dir=saved_vec.get("target_dir", ""),
            cleanup_staging=not vec_is_zip,
        )

        if not vec_is_zip:
            vec_host_path = vec_upload_host_path

        uploads_root = Path(storage_root) / "uploads" / location / mapset
        uploads_root.mkdir(parents=True, exist_ok=True)

        self._insert_file_row(
            db=db,
            user_id=user_id,
            stored_filename=vec_stored_filename,
            rel_path=vec_rel_path,
            file_type=data_format,
            validation_status="validated",
            projection_epsg=use_epsg,
        )

        dsm_container_path, dsm_rast_name = self._stage_optional_raster_upload(
            db=db,
            user_id=user_id,
            raster_file=dsm_file,
            mapset_name=mapset_name,
            fs_owner=fs_owner_safe,
            tmp_root=tmp_root,
            storage_root=storage_root,
            uploads_root=uploads_root,
            use_epsg=use_epsg,
        )
        dtm_container_path, dtm_rast_name = self._stage_optional_raster_upload(
            db=db,
            user_id=user_id,
            raster_file=dtm_file,
            mapset_name=mapset_name,
            fs_owner=fs_owner_safe,
            tmp_root=tmp_root,
            storage_root=storage_root,
            uploads_root=uploads_root,
            use_epsg=use_epsg,
        )

        vec_container_path = self._resolve_vector_container_path(
            is_zip=vec_is_zip,
            import_host_path=vec_host_path,
            upload_host_path=vec_host_path,
            storage_root=storage_root,
        )

        imports_summary = self._run_combined_imports(
            location=location,
            mapset=mapset,
            owner_user=owner_user,
            vec_container_path=vec_container_path,
            vector_map_name=vector_map_name,
            skip_proj_check=skip_proj_check,
            dsm_container_path=dsm_container_path,
            dsm_rast_name=dsm_rast_name,
            dtm_container_path=dtm_container_path,
            dtm_rast_name=dtm_rast_name,
        )

        parameters = self._build_combined_import_parameters(
            location=location,
            mapset=mapset,
            owner_user=owner_user,
            session_id=session_id,
            data_format=data_format,
            use_epsg=use_epsg,
            imports_summary=imports_summary,
            warnings=warnings,
        )

        self._insert_job_row(
            db=db,
            user_id=user_id,
            job_type="upload_import_vector",
            status="finished",
            parameters=parameters,
        )

        if vec_is_zip:
            self._cleanup_zip_vector_staging(
                tmp_target_dir=str(saved_vec.get("target_dir") or "").strip(),
                vec_host_path=vec_host_path,
                tmp_root=tmp_root,
            )

        return {
            "status": "finished",
            "message": "Vector + rasters imported via docker runner.",
            "location": location,
            "mapset": mapset,
            "epsg": use_epsg,
            "imports": imports_summary,
            "warnings": warnings,
            "result_manifest": parameters.get("result_manifest", []),
        }

    def _validate_mapset_name(self, *, mapset_name: str) -> None:
        if not mapset_name:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_mapset", "message": "mapset_name is required"},
            )

    def _validate_and_resolve_owner(self, *, actinia_owner: Optional[str]) -> Tuple[str, str]:
        if not actinia_owner:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_actinia_owner", "message": "actinia_owner is required"},
            )

        owner_user = sanitize_grass_name(actinia_owner.replace("-", "_"))
        fs_owner = self.workspace.fs_owner_safe(owner_user)
        return owner_user, fs_owner

    @staticmethod
    def _require_owner_user(*, actinia_owner: Optional[str]) -> str:
        if not actinia_owner:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_actinia_owner", "message": "actinia_owner is required"},
            )
        return sanitize_grass_name(actinia_owner.replace("-", "_"))

    def _ensure_location_and_mapset(
        self,
        *,
        actinia_owner: str,
        location_user_tag: Optional[str],
        use_epsg: int,
        mapset_name: str,
        owner_user: str,
    ) -> Tuple[str, str]:
        _resolved_owner_user, _user_tag, location, mapset = self.resolver.resolve_mapset_location(
            actinia_owner=actinia_owner,
            location_user_tag=location_user_tag,
            use_epsg=use_epsg,
            mapset_name=mapset_name,
        )
        self.workspace.ensure_location(location=location, epsg=use_epsg, owner_user=owner_user)
        self.workspace.ensure_mapset(location=location, mapset=mapset, owner_user=owner_user)
        return location, mapset

    def _save_vector_upload(
        self,
        *,
        vector_file: UploadFile,
        tmp_root: str,
        fs_owner: str,
        mapset_name: str,
    ) -> Dict[str, Any]:
        return _GEODATA_STORAGE.save_upload_under_storage_vector(
            file=vector_file,
            storage_root=tmp_root,
            username=fs_owner,
            session_id=mapset_name,
        )

    @staticmethod
    def _resolve_saved_vector_metadata(
        *,
        saved: Dict[str, Any],
        vector_file: UploadFile,
        storage_root: str,
        tmp_root: str,
    ) -> Tuple[str, str, bool, str, str]:
        upload_host_path = saved["host_path"]
        saved_name = saved["saved_name"]
        is_zip = saved["is_zip"]
        stored_filename = os.path.basename(vector_file.filename or saved_name)
        rel_path_current = rel_path_for_db(
            upload_host_path,
            primary_root=storage_root,
            secondary_root=tmp_root,
        )
        return upload_host_path, saved_name, is_zip, stored_filename, rel_path_current

    @staticmethod
    def _extract_vector_info_fields(
        info: Dict[str, Any],
    ) -> Tuple[str, str, Optional[int], List[str], List[str]]:
        data_kind = info["data_kind"]
        data_format = info["format"]
        epsg_detected = info.get("epsg")
        gpkg_layers = list(info.get("gpkg_layers", []))
        warnings = list(info.get("warnings", []))
        return data_kind, data_format, epsg_detected, gpkg_layers, warnings

    def _analyze_vector_dataset(
        self,
        *,
        db: Session,
        user_id: int,
        source_host_path: str,
        stored_filename: str,
        rel_path: str,
        is_zip: bool,
        use_zip_file_type_for_validation: bool,
        epsg_override: Optional[int],
        missing_epsg_message: str,
    ) -> Tuple[str, int, bool, List[str], List[str]]:
        info = self._detect_vector_info_or_record_failure(
            db=db,
            user_id=user_id,
            source_host_path=source_host_path,
            stored_filename=stored_filename,
            rel_path=rel_path,
        )
        data_kind, data_format, epsg_detected, gpkg_layers, warnings = self._extract_vector_info_fields(info)
        file_type = "zip" if (use_zip_file_type_for_validation and is_zip) else data_format

        self._validate_vector_kind_or_record_failure(
            db=db,
            user_id=user_id,
            data_kind=data_kind,
            stored_filename=stored_filename,
            rel_path=rel_path,
            file_type=file_type,
        )
        use_epsg, skip_proj_check, warnings = self._resolve_epsg_or_record_failure(
            db=db,
            user_id=user_id,
            epsg_detected=epsg_detected,
            epsg_override=epsg_override,
            warnings=warnings,
            stored_filename=stored_filename,
            rel_path=rel_path,
            file_type=file_type,
            missing_epsg_message=missing_epsg_message,
        )
        return data_format, use_epsg, skip_proj_check, gpkg_layers, warnings

    def _prepare_vector_source_for_single_import(
        self,
        *,
        db: Session,
        user_id: int,
        mapset_name: str,
        upload_host_path: str,
        is_zip: bool,
        stored_filename: str,
        rel_path_current: str,
    ) -> str:
        if not is_zip:
            return upload_host_path

        unzip_dir = os.path.join(
            settings.WORKSPACE_TMP_HOST_ROOT,
            mapset_name,
            "unzipped_buildings",
        )
        try:
            return unzip_shapefile_zip_to_dir(upload_host_path, unzip_dir)
        except FileNotFoundError:
            detail = {"error": "zip_not_found", "message": f"Zip not found: {upload_host_path}"}
        except ValueError as ex:
            msg = str(ex)
            if "No .shp found in zip archive" in msg:
                detail = {"error": "missing_shp", "message": "No .shp found in zip archive"}
            else:
                detail = {"error": "invalid_zip", "message": msg}

        self._insert_file_row(
            db=db,
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=rel_path_current,
            file_type="zip",
            validation_status="invalid_content",
            projection_epsg=None,
            validation_error=str(detail),
        )
        raise HTTPException(status_code=422, detail=detail)

    def _detect_vector_info_or_record_failure(
        self,
        *,
        db: Session,
        user_id: int,
        source_host_path: str,
        stored_filename: str,
        rel_path: str,
    ) -> Dict[str, Any]:
        try:
            return _GEODATA_VECTOR.detect_vector_info(source_host_path)
        except HTTPException as e:
            if e.status_code == 415:
                ext = os.path.splitext(stored_filename)[1].lower().lstrip(".") or "unknown"
                self._insert_file_row(
                    db=db,
                    user_id=user_id,
                    stored_filename=stored_filename,
                    rel_path=rel_path,
                    file_type=ext,
                    validation_status="invalid_format",
                    projection_epsg=None,
                    validation_error=str(e.detail),
                )
            raise

    def _validate_vector_kind_or_record_failure(
        self,
        *,
        db: Session,
        user_id: int,
        data_kind: str,
        stored_filename: str,
        rel_path: str,
        file_type: str,
    ) -> None:
        if data_kind == "vector":
            return

        self._insert_file_row(
            db=db,
            user_id=user_id,
            stored_filename=stored_filename,
            rel_path=rel_path,
            file_type=file_type,
            validation_status="invalid_format",
            projection_epsg=None,
            validation_error=f"Expected vector dataset; got {data_kind}",
        )
        raise HTTPException(
            status_code=415,
            detail={"error": "unsupported_format", "message": f"Expected vector dataset; got {data_kind}"},
        )

    def _resolve_epsg_or_record_failure(
        self,
        *,
        db: Session,
        user_id: int,
        epsg_detected: Optional[int],
        epsg_override: Optional[int],
        warnings: List[str],
        stored_filename: str,
        rel_path: str,
        file_type: str,
        missing_epsg_message: str,
    ) -> Tuple[int, bool, List[str]]:
        if epsg_detected is None and epsg_override is None:
            self._insert_file_row(
                db=db,
                user_id=user_id,
                stored_filename=stored_filename,
                rel_path=rel_path,
                file_type=file_type,
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error=missing_epsg_message,
            )
            raise HTTPException(
                status_code=422,
                detail={"error": "epsg_required", "message": missing_epsg_message},
            )

        skip_proj_check = False
        if epsg_detected is None and epsg_override is not None:
            use_epsg = int(epsg_override)
            skip_proj_check = True
        else:
            use_epsg = int(epsg_detected)
            if epsg_override is not None and int(epsg_override) != use_epsg:
                warnings.append(
                    f"Ignored provided EPSG {int(epsg_override)}; dataset EPSG {use_epsg} detected."
                )

        return use_epsg, skip_proj_check, warnings

    def _stage_upload_to_final_storage(
        self,
        *,
        upload_host_path: str,
        storage_root: str,
        tmp_root: str,
        location: str,
        mapset: str,
        cleanup_target_dir: str,
        cleanup_staging: bool,
    ) -> Tuple[str, str]:
        uploads_root = Path(storage_root) / "uploads" / location / mapset
        uploads_root.mkdir(parents=True, exist_ok=True)

        new_upload_host_path = unique_dest_path(uploads_root / Path(upload_host_path).name)
        if str(new_upload_host_path) != str(upload_host_path):
            shutil.move(upload_host_path, new_upload_host_path)
        upload_host_path = str(new_upload_host_path)

        if cleanup_staging:
            cleanup_empty_dir(cleanup_target_dir, stop_at=tmp_root)

        rel_path_final = os.path.relpath(upload_host_path, storage_root).replace("\\", "/")
        return upload_host_path, rel_path_final

    def _resolve_vector_container_path(
        self,
        *,
        is_zip: bool,
        import_host_path: str,
        upload_host_path: str,
        storage_root: str,
    ) -> str:
        if is_zip:
            return to_container_path(
                import_host_path,
                settings.WORKSPACE_TMP_HOST_ROOT,
                settings.WORKSPACE_TMP_CONTAINER_ROOT,
            )

        return to_container_path(
            upload_host_path,
            storage_root,
            settings.USERDATA_CONTAINER_ROOT,
        )

    def _run_vector_imports(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        container_path: str,
        data_format: str,
        gpkg_layers: List[str],
        stored_filename: str,
        saved_name: str,
        vector_file: UploadFile,
        skip_proj_check: bool,
    ) -> List[Dict[str, str]]:
        imports_summary: List[Dict[str, str]] = []

        if data_format == "gpkg":
            if not gpkg_layers:
                raise HTTPException(
                    status_code=422,
                    detail={"error": "no_vector_layers", "message": "No vector layers found in GeoPackage."},
                )

            base = os.path.splitext(os.path.basename(vector_file.filename or saved_name))[0]
            for lyr in gpkg_layers:
                out_name = sanitize_grass_name(f"{base}__{lyr}_input")
                self._run_v_import(
                    location=location,
                    mapset=mapset,
                    owner=owner_user,
                    container_path=container_path,
                    out_name=out_name,
                    skip_proj_check=skip_proj_check,
                    layer=lyr,
                )
                imports_summary.append({"module": "v.import", "layer": lyr, "output": out_name})
        else:
            base_name = sanitize_grass_name(os.path.splitext(os.path.basename(stored_filename))[0])
            out_name = f"{base_name}_input"

            self._run_v_import(
                location=location,
                mapset=mapset,
                owner=owner_user,
                container_path=container_path,
                out_name=out_name,
                skip_proj_check=skip_proj_check,
            )
            imports_summary.append({"module": "v.import", "output": out_name})

        return imports_summary

    def _build_import_parameters(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        session_id: int,
        data_format: str,
        use_epsg: int,
        imports_summary: List[Dict[str, str]],
        warnings: List[str],
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "owner_user": owner_user,
            "session_id": session_id,
            "format": data_format,
            "epsg": use_epsg,
            "imports": imports_summary,
            "warnings": warnings,
            "result_manifest": _RESULT_MANIFEST.unique_manifest(
                [
                    _RESULT_MANIFEST.result_entry(
                        result_type="vector",
                        result_format="grass_vector",
                        path=_RESULT_MANIFEST.grass_vector_uri(
                            location=location,
                            mapset=mapset,
                            name=str(imp.get("output") or ""),
                        ),
                    )
                    for imp in imports_summary
                    if str(imp.get("module") or "").strip() == "v.import"
                    and str(imp.get("output") or "").strip()
                ]
            ),
        }

    def _stage_optional_raster_upload(
        self,
        *,
        db: Session,
        user_id: int,
        raster_file: UploadFile | None,
        mapset_name: str,
        fs_owner: str,
        tmp_root: str,
        storage_root: str,
        uploads_root: Path,
        use_epsg: int,
    ) -> Tuple[Optional[str], Optional[str]]:
        if raster_file is None:
            return None, None

        saved_raster = _GEODATA_STORAGE.save_upload_under_storage_raster(
            file=raster_file,
            storage_root=tmp_root,
            username=fs_owner,
            session_id=mapset_name,
        )
        raster_host_path = saved_raster["host_path"]
        raster_saved_name = saved_raster["saved_name"]
        raster_stored_filename = os.path.basename(raster_file.filename or raster_saved_name)
        raster_ext = os.path.splitext(raster_stored_filename)[1].lower().lstrip(".") or "unknown"

        final_raster_upload_path = unique_dest_path(uploads_root / Path(raster_host_path).name)
        if str(final_raster_upload_path) != str(raster_host_path):
            shutil.move(raster_host_path, final_raster_upload_path)
        raster_host_path = str(final_raster_upload_path)
        cleanup_empty_dir(saved_raster.get("target_dir", ""), stop_at=tmp_root)
        raster_rel_path = os.path.relpath(raster_host_path, storage_root).replace("\\", "/")

        self._insert_file_row(
            db=db,
            user_id=user_id,
            stored_filename=raster_stored_filename,
            rel_path=raster_rel_path,
            file_type=raster_ext,
            validation_status="validated",
            projection_epsg=use_epsg,
        )

        raster_container_path = to_container_path(
            raster_host_path,
            storage_root,
            settings.USERDATA_CONTAINER_ROOT,
        )
        raster_base_name = sanitize_grass_name(os.path.splitext(os.path.basename(raster_stored_filename))[0])
        raster_map_name = f"{raster_base_name}_input"
        return raster_container_path, raster_map_name

    def _run_combined_imports(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        vec_container_path: str,
        vector_map_name: str,
        skip_proj_check: bool,
        dsm_container_path: Optional[str],
        dsm_rast_name: Optional[str],
        dtm_container_path: Optional[str],
        dtm_rast_name: Optional[str],
    ) -> List[Dict[str, str]]:
        imports_summary: List[Dict[str, str]] = [{"module": "v.import", "output": vector_map_name}]

        self._run_mapset_activation(
            location=location,
            mapset=mapset,
            owner=owner_user,
        )

        self._run_v_import(
            location=location,
            mapset=mapset,
            owner=owner_user,
            container_path=vec_container_path,
            out_name=vector_map_name,
            skip_proj_check=skip_proj_check,
        )

        self._run_optional_raster_import(
            location=location,
            mapset=mapset,
            owner=owner_user,
            container_path=dsm_container_path,
            raster_name=dsm_rast_name,
            imports_summary=imports_summary,
        )
        self._run_optional_raster_import(
            location=location,
            mapset=mapset,
            owner=owner_user,
            container_path=dtm_container_path,
            raster_name=dtm_rast_name,
            imports_summary=imports_summary,
        )

        return imports_summary

    def _run_v_import(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        container_path: str,
        out_name: str,
        skip_proj_check: bool,
        layer: Optional[str] = None,
    ) -> None:
        args = [
            "v.import",
            f"input={container_path}",
            f"output={out_name}",
            "extent=input",
        ]
        if layer is not None:
            args.append(f"layer={layer}")
        if skip_proj_check:
            args.append("-o")

        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=args,
            check=True,
            overwrite=True,
        )

    def _run_mapset_activation(self, *, location: str, mapset: str, owner: str) -> None:
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["g.mapset", f"mapset={mapset}"],
            check=True,
            overwrite=False,
        )

    def _run_optional_raster_import(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        container_path: Optional[str],
        raster_name: Optional[str],
        imports_summary: List[Dict[str, str]],
    ) -> None:
        if container_path is None or raster_name is None:
            return

        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["r.in.gdal", f"input={container_path}", f"output={raster_name}"],
            check=True,
            overwrite=True,
        )
        imports_summary.append({"module": "r.in.gdal", "output": raster_name})

    def _build_combined_import_parameters(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        session_id: int,
        data_format: str,
        use_epsg: int,
        imports_summary: List[Dict[str, str]],
        warnings: List[str],
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "owner_user": owner_user,
            "session_id": session_id,
            "format": data_format,
            "epsg": use_epsg,
            "imports": imports_summary,
            "warnings": warnings,
            "result_manifest": _RESULT_MANIFEST.unique_manifest(
                [
                    _RESULT_MANIFEST.result_entry(
                        result_type="vector",
                        result_format="grass_vector",
                        path=_RESULT_MANIFEST.grass_vector_uri(
                            location=location,
                            mapset=mapset,
                            name=str(imp.get("output") or ""),
                        ),
                    )
                    for imp in imports_summary
                    if str(imp.get("module") or "").strip() == "v.import"
                    and str(imp.get("output") or "").strip()
                ]
                + [
                    _RESULT_MANIFEST.result_entry(
                        result_type="raster",
                        result_format="grass_raster",
                        path=_RESULT_MANIFEST.grass_raster_uri(
                            location=location,
                            mapset=mapset,
                            name=str(imp.get("output") or ""),
                        ),
                    )
                    for imp in imports_summary
                    if str(imp.get("module") or "").strip() == "r.in.gdal"
                    and str(imp.get("output") or "").strip()
                ]
            ),
        }

    def _cleanup_zip_vector_staging(self, *, tmp_target_dir: str, vec_host_path: str, tmp_root: str) -> None:
        if not tmp_target_dir:
            return

        try:
            staging_dir = Path(tmp_target_dir).resolve()
            extracted_parent = Path(vec_host_path).resolve().parent
            if extracted_parent == staging_dir or staging_dir in extracted_parent.parents:
                shutil.rmtree(extracted_parent, ignore_errors=True)
        except Exception:
            pass

        cleanup_empty_dir(tmp_target_dir, stop_at=tmp_root)

    def _insert_file_row(self, *, db: Session, **kwargs: Any) -> None:
        self.repository.insert_file_row(db=db, **kwargs)

    def _insert_job_row(self, *, db: Session, **kwargs: Any) -> None:
        self.repository.insert_job_row(db=db, **kwargs)
