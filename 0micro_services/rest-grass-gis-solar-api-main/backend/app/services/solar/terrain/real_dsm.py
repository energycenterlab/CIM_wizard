from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import logging
import shutil

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.real_dsm import RealDSMRepository, RealDSMRepositoryError
from backend.app.services.solar.terrain.real_dsm_support import RealDSMResolver, RealDSMValidator
from backend.app.utils.geodata import (
    cleanup_empty_dir,
    to_container_path,
)
from backend.app.utils.geodata_storage import GeodataStorageService
from backend.app.utils.geodata_vector import GeodataVectorService
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()
_RESULT_MANIFEST = ResultManifest()
_GEODATA_STORAGE = GeodataStorageService()
_GEODATA_VECTOR = GeodataVectorService()


def _raise_repo_http_error(*, operation: str, error: RealDSMRepositoryError) -> None:
    logger.error("Failed to %s: %s", operation, error)
    raise HTTPException(
        status_code=500,
        detail={
            "error": "db_error",
            "message": f"Failed to {operation}: {error}",
        },
    )


class RealDSMRunner:
    """Execution layer for real DSM GRASS operations."""

    def import_buildings_vector(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        vector_container_path: str,
        vector_map_name: str,
        force_projection_override: bool,
    ) -> None:
        args = [
            "v.import",
            f"input={vector_container_path}",
            f"output={vector_map_name}",
            "extent=input",
        ]
        if force_projection_override:
            args.append("-o")

        self._run_command(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=args,
            overwrite=True,
        )

    def import_dsm_raster(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        dsm_container_path: str,
        dsm_raster_name: str,
    ) -> None:
        self._run_command(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=["r.in.gdal", f"input={dsm_container_path}", f"output={dsm_raster_name}"],
            overwrite=True,
        )

    def read_raster_resolution(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        dsm_raster_name: str,
    ) -> str:
        cp = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=["r.info", "-g", f"map={dsm_raster_name}"],
            check=True,
        )
        # Keep prior behavior: only use `.stdout` when present.
        return getattr(cp, "stdout", "") or ""

    def read_vector_extent(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        vector_name: str,
    ) -> str:
        cp = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=["v.info", "-g", f"map={vector_name}"],
            check=True,
        )
        return getattr(cp, "stdout", "") or ""

    def count_footprint_cells_on_dsm(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
        dsm_raster_name: str,
        vector_name: str,
    ) -> Optional[int]:
        """Number of DSM cells covered by the footprints (rasterized on the DSM grid)."""
        check_rast = "footprints_on_dsm_check"
        self._run_command(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=["g.region", f"raster={dsm_raster_name}"],
            overwrite=False,
        )
        self._run_command(
            location=location,
            mapset=mapset,
            owner=owner_user,
            args=["v.to.rast", f"input={vector_name}", f"output={check_rast}", "use=val", "value=1"],
            overwrite=True,
        )
        try:
            cp = _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner_user,
                args=["r.univar", "-g", f"map={check_rast}"],
                check=True,
            )
            for line in (getattr(cp, "stdout", "") or "").splitlines():
                key, sep, raw = line.partition("=")
                if sep and key.strip() == "n":
                    return int(float(raw.strip()))
            # r.univar prints nothing useful for an all-NULL raster
            return 0
        finally:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner_user,
                args=["g.remove", "-f", "type=raster", f"name={check_rast}"],
                check=False,
            )

    def _run_command(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        args: List[str],
        overwrite: bool,
    ) -> None:
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=args,
            check=True,
            overwrite=overwrite,
        )


class RealDSMService:
    """Main orchestrator for the real DSM workflow."""

    def __init__(
        self,
        *,
        repository: Optional[RealDSMRepository] = None,
        resolver: Optional[RealDSMResolver] = None,
        validator: Optional[RealDSMValidator] = None,
        runner: Optional[RealDSMRunner] = None,
    ) -> None:
        self.repository = repository or RealDSMRepository()
        self.resolver = resolver or RealDSMResolver()
        self.validator = validator or RealDSMValidator()
        self.runner = runner or RealDSMRunner()

    def run(
        self,
        *,
        db: Session,
        user_id: int,
        mapset_name: str,
        dsm_file_input: UploadFile,
        buildings_file_input: UploadFile | None,
        epsg: int | None,
        actinia_owner: str | None,
        location_user_tag: str | None = None,
    ) -> Dict[str, Any]:
        self.repository.bind(db)

        # 1) resolve context
        context = self._resolve_context(
            mapset_name=mapset_name,
            actinia_owner=actinia_owner,
            location_user_tag=location_user_tag,
        )

        # 2) validate inputs
        self._validate_inputs(
            dsm_file_input=dsm_file_input,
            buildings_file_input=buildings_file_input,
        )

        # 3) stage inputs if needed
        dsm_staging = self._stage_dsm_input(
            context=context,
            dsm_file_input=dsm_file_input,
        )

        # 4) detect or resolve EPSG
        epsg_ctx = self._resolve_epsg(
            user_id=user_id,
            epsg=epsg,
            dsm_staging=dsm_staging,
        )
        location_ctx = self._resolve_location_context(
            context=context,
            use_epsg=epsg_ctx["use_epsg"],
        )
        dsm_ready = self._finalize_dsm_staging(
            context=context,
            location_ctx=location_ctx,
            dsm_staging=dsm_staging,
        )

        # 5) import buildings vector
        buildings_ctx = self._import_buildings_vector(
            user_id=user_id,
            context=context,
            location_ctx=location_ctx,
            buildings_file_input=buildings_file_input,
            use_epsg=epsg_ctx["use_epsg"],
            warnings=epsg_ctx["warnings"],
        )

        # 6) import DSM raster
        dsm_raster_name = self._import_dsm_raster(
            context=context,
            location_ctx=location_ctx,
            dsm_ready=dsm_ready,
        )

        # 7) read raster resolution
        nsres, ewres = self._read_raster_resolution(
            context=context,
            location_ctx=location_ctx,
            dsm_raster_name=dsm_raster_name,
        )

        # 8) validate resolution
        self._validate_resolution(
            user_id=user_id,
            dsm_ready=dsm_ready,
            use_epsg=epsg_ctx["use_epsg"],
            nsres=nsres,
            ewres=ewres,
        )

        # 8b) footprints must lie on the DSM (catches footprints in another CRS
        # that carry no CRS metadata)
        self._validate_footprints_overlap_dsm(
            context=context,
            location_ctx=location_ctx,
            dsm_raster_name=dsm_raster_name,
            buildings_vector_name=buildings_ctx["buildings_map_name"],
            use_epsg=epsg_ctx["use_epsg"],
        )

        # 9) persist outputs
        parameters = self._persist_outputs(
            user_id=user_id,
            location_ctx=location_ctx,
            dsm_ready=dsm_ready,
            dsm_raster_name=dsm_raster_name,
            buildings_vector_name=buildings_ctx["buildings_map_name"],
            use_epsg=epsg_ctx["use_epsg"],
            warnings=epsg_ctx["warnings"],
            nsres=nsres,
            ewres=ewres,
        )

        # 10) build response
        return self._build_response(
            location_ctx=location_ctx,
            dsm_raster_name=dsm_raster_name,
            buildings_vector_name=buildings_ctx["buildings_map_name"],
            use_epsg=epsg_ctx["use_epsg"],
            warnings=epsg_ctx["warnings"],
            nsres=nsres,
            ewres=ewres,
            parameters=parameters,
        )

    def _resolve_context(
        self,
        *,
        mapset_name: str,
        actinia_owner: str | None,
        location_user_tag: str | None,
    ) -> Dict[str, Any]:
        storage_root = settings.FILE_STORAGE_ROOT
        tmp_root = self.validator.validate_workspace_tmp(tmp_root=settings.WORKSPACE_TMP_HOST_ROOT)
        actinia_owner_value = self.validator.validate_actinia_owner(actinia_owner=actinia_owner)
        owner_user, fs_owner = self.resolver.resolve_owner_and_fs_owner(actinia_owner=actinia_owner_value)

        return {
            "storage_root": storage_root,
            "tmp_root": tmp_root,
            "actinia_owner": actinia_owner_value,
            "owner_user": owner_user,
            "fs_owner": fs_owner,
            "location_user_tag": location_user_tag,
            "mapset_name": mapset_name,
        }

    def _validate_inputs(
        self,
        *,
        dsm_file_input: UploadFile | None,
        buildings_file_input: UploadFile | None,
    ) -> None:
        self.validator.validate_required_inputs(
            dsm_file_input=dsm_file_input,
            buildings_file_input=buildings_file_input,
        )

    def _stage_dsm_input(
        self,
        *,
        context: Dict[str, Any],
        dsm_file_input: UploadFile,
    ) -> Dict[str, Any]:
        saved = _GEODATA_STORAGE.save_upload_under_storage_raster(
            file=dsm_file_input,
            storage_root=context["tmp_root"],
            username=context["fs_owner"],
            session_id=context["mapset_name"],
        )
        host_path = saved["host_path"]
        saved_name = saved["saved_name"]

        stored_filename = self.resolver.resolve_stored_filename(upload=dsm_file_input, saved_name=saved_name)
        rel_path_initial = self.resolver.resolve_relative_path(
            host_path=host_path,
            storage_root=context["storage_root"],
            tmp_root=context["tmp_root"],
        )
        file_ext = self.resolver.resolve_file_extension(stored_filename=stored_filename)

        return {
            "saved": saved,
            "host_path": host_path,
            "stored_filename": stored_filename,
            "rel_path_initial": rel_path_initial,
            "file_ext": file_ext,
        }

    def _resolve_epsg(
        self,
        *,
        user_id: int,
        epsg: int | None,
        dsm_staging: Dict[str, Any],
    ) -> Dict[str, Any]:
        warnings: List[str] = []
        epsg_detected = None if epsg is not None else self.resolver.detect_epsg_from_raster(dsm_staging["host_path"])

        if epsg is None and epsg_detected is None:
            self._insert_file_row_or_raise(
                user_id=user_id,
                stored_filename=dsm_staging["stored_filename"],
                rel_path=dsm_staging["rel_path_initial"],
                file_type=dsm_staging["file_ext"],
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error="Projection/CRS not found in the DSM raster. Please provide EPSG manually.",
            )

        use_epsg = self.validator.resolve_epsg(
            epsg_override=epsg,
            detected_epsg=epsg_detected,
        )
        self.validator.append_epsg_override_warning_if_needed(
            warnings=warnings,
            epsg_override=epsg,
            detected_epsg=epsg_detected,
        )

        return {
            "use_epsg": use_epsg,
            "warnings": warnings,
        }

    def _resolve_location_context(
        self,
        *,
        context: Dict[str, Any],
        use_epsg: int,
    ) -> Dict[str, Any]:
        location, mapset = self.resolver.resolve_location_and_mapset(
            owner_user=context["owner_user"],
            location_user_tag=context.get("location_user_tag"),
            use_epsg=use_epsg,
            mapset_name=context["mapset_name"],
        )
        self.resolver.ensure_location_and_mapset(
            owner_user=context["owner_user"],
            location=location,
            mapset=mapset,
            use_epsg=use_epsg,
        )
        uploads_root = self.resolver.resolve_uploads_root(
            storage_root=context["storage_root"],
            location=location,
            mapset=mapset,
        )

        return {
            "location": location,
            "mapset": mapset,
            "uploads_root": uploads_root,
        }

    def _finalize_dsm_staging(
        self,
        *,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        dsm_staging: Dict[str, Any],
    ) -> Dict[str, Any]:
        dsm_host_path, dsm_rel_path = self._move_staged_upload_to_uploads_root(
            staged_host_path=dsm_staging["host_path"],
            uploads_root=location_ctx["uploads_root"],
            target_dir=dsm_staging["saved"].get("target_dir", ""),
            tmp_root=context["tmp_root"],
            storage_root=context["storage_root"],
        )

        return {
            "host_path": dsm_host_path,
            "rel_path": dsm_rel_path,
            "stored_filename": dsm_staging["stored_filename"],
            "file_ext": dsm_staging["file_ext"],
        }

    def _move_staged_upload_to_uploads_root(
        self,
        *,
        staged_host_path: str,
        uploads_root: Path,
        target_dir: str,
        tmp_root: str,
        storage_root: str,
    ) -> tuple[str, str]:
        final_upload_path = self.resolver.resolve_unique_dest_path(uploads_root / Path(staged_host_path).name)
        if str(final_upload_path) != str(staged_host_path):
            shutil.move(staged_host_path, final_upload_path)

        host_path = str(final_upload_path)
        cleanup_empty_dir(target_dir, stop_at=tmp_root)
        rel_path = self.resolver.resolve_storage_relative_path(
            host_path=host_path,
            storage_root=storage_root,
        )
        return host_path, rel_path

    def _import_buildings_vector(
        self,
        *,
        user_id: int,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        buildings_file_input: UploadFile,
        use_epsg: int,
        warnings: List[str],
    ) -> Dict[str, Any]:
        buildings_staging = self._stage_buildings_input(
            context=context,
            location_ctx=location_ctx,
            buildings_file_input=buildings_file_input,
        )

        import_host_path = self._resolve_buildings_import_source(
            user_id=user_id,
            buildings_staging=buildings_staging,
        )
        vector_info = self._detect_buildings_vector_info(
            user_id=user_id,
            import_host_path=import_host_path,
            buildings_staging=buildings_staging,
        )
        self._validate_buildings_vector_kind(
            user_id=user_id,
            vector_info=vector_info,
            buildings_staging=buildings_staging,
        )

        # v.import reprojects footprints whose CRS is known into the DSM location.
        # `-o` (no reprojection, coordinates taken as-is) is only for footprints that
        # carry no CRS: with a different CRS it would leave e.g. lon/lat degrees in a
        # UTM location, far away from the DSM.
        buildings_epsg_detected = vector_info.get("epsg")
        force_projection_override = buildings_epsg_detected is None
        if force_projection_override:
            warnings.append(
                "Buildings footprint has no detectable CRS; its coordinates are assumed to be "
                f"in the DSM EPSG {int(use_epsg)} (v.import -o)."
            )
        elif int(buildings_epsg_detected) != int(use_epsg):
            warnings.append(
                "Buildings footprint EPSG "
                f"{int(buildings_epsg_detected)} differs from DSM EPSG {int(use_epsg)}; "
                "footprints are reprojected on import."
            )

        self._insert_file_row_or_raise(
            user_id=user_id,
            stored_filename=buildings_staging["stored_filename"],
            rel_path=buildings_staging["rel_path"],
            file_type=self._resolve_uploaded_file_type(
                is_zip=buildings_staging["is_zip"],
                file_ext=buildings_staging["file_ext"],
            ),
            validation_status="validated",
            projection_epsg=use_epsg,
        )

        vector_source_path = import_host_path if buildings_staging["is_zip"] else buildings_staging["host_path"]
        vector_container_path = to_container_path(
            vector_source_path,
            context["storage_root"],
            settings.USERDATA_CONTAINER_ROOT,
        )
        buildings_map_name = self.resolver.resolve_buildings_vector_name(
            stored_filename=buildings_staging["stored_filename"]
        )

        self.runner.import_buildings_vector(
            location=location_ctx["location"],
            mapset=location_ctx["mapset"],
            owner_user=context["owner_user"],
            vector_container_path=vector_container_path,
            vector_map_name=buildings_map_name,
            force_projection_override=force_projection_override,
        )

        return {"buildings_map_name": buildings_map_name}

    def _stage_buildings_input(
        self,
        *,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        buildings_file_input: UploadFile,
    ) -> Dict[str, Any]:
        saved_b = _GEODATA_STORAGE.save_upload_under_storage_vector(
            file=buildings_file_input,
            storage_root=context["tmp_root"],
            username=context["fs_owner"],
            session_id=context["mapset_name"],
        )
        stored_filename = self.resolver.resolve_stored_filename(
            upload=buildings_file_input,
            saved_name=saved_b["saved_name"],
        )
        file_ext = self.resolver.resolve_file_extension(stored_filename=stored_filename)
        host_path, rel_path = self._move_staged_upload_to_uploads_root(
            staged_host_path=saved_b["host_path"],
            uploads_root=location_ctx["uploads_root"],
            target_dir=saved_b.get("target_dir", ""),
            tmp_root=context["tmp_root"],
            storage_root=context["storage_root"],
        )
        return {
            "host_path": host_path,
            "rel_path": rel_path,
            "stored_filename": stored_filename,
            "file_ext": file_ext,
            "is_zip": saved_b["is_zip"],
        }

    def _resolve_buildings_import_source(
        self,
        *,
        user_id: int,
        buildings_staging: Dict[str, Any],
    ) -> str:
        import_host_path = buildings_staging["host_path"]
        if not buildings_staging["is_zip"]:
            return import_host_path

        try:
            return _GEODATA_STORAGE.unzip_shapefile_zip(import_host_path)
        except HTTPException as e:
            self._insert_file_row_or_raise(
                user_id=user_id,
                stored_filename=buildings_staging["stored_filename"],
                rel_path=buildings_staging["rel_path"],
                file_type="zip",
                validation_status="invalid_content",
                projection_epsg=None,
                validation_error=str(e.detail),
            )
            raise

    def _detect_buildings_vector_info(
        self,
        *,
        user_id: int,
        import_host_path: str,
        buildings_staging: Dict[str, Any],
    ) -> Dict[str, Any]:
        try:
            return _GEODATA_VECTOR.detect_vector_info(import_host_path)
        except HTTPException as e:
            if e.status_code == 415:
                self._insert_file_row_or_raise(
                    user_id=user_id,
                    stored_filename=buildings_staging["stored_filename"],
                    rel_path=buildings_staging["rel_path"],
                    file_type=self._resolve_uploaded_file_type(
                        is_zip=buildings_staging["is_zip"],
                        file_ext=buildings_staging["file_ext"],
                    ),
                    validation_status="invalid_format",
                    projection_epsg=None,
                    validation_error=str(e.detail),
                )
            raise

    def _validate_buildings_vector_kind(
        self,
        *,
        user_id: int,
        vector_info: Dict[str, Any],
        buildings_staging: Dict[str, Any],
    ) -> None:
        if vector_info.get("data_kind") == "vector":
            return

        validation_error = f"Expected buildings footprint vector; got {vector_info.get('data_kind')}"
        self._insert_file_row_or_raise(
            user_id=user_id,
            stored_filename=buildings_staging["stored_filename"],
            rel_path=buildings_staging["rel_path"],
            file_type=self._resolve_uploaded_file_type(
                is_zip=buildings_staging["is_zip"],
                file_ext=buildings_staging["file_ext"],
            ),
            validation_status="invalid_format",
            projection_epsg=None,
            validation_error=validation_error,
        )
        raise HTTPException(
            status_code=415,
            detail={
                "error": "unsupported_format",
                "message": validation_error,
            },
        )

    @staticmethod
    def _resolve_uploaded_file_type(*, is_zip: bool, file_ext: str) -> str:
        return "zip" if is_zip else file_ext

    def _import_dsm_raster(
        self,
        *,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        dsm_ready: Dict[str, Any],
    ) -> str:
        dsm_container_path = to_container_path(
            dsm_ready["host_path"],
            context["storage_root"],
            settings.USERDATA_CONTAINER_ROOT,
        )
        dsm_rast_name = self.resolver.resolve_dsm_raster_name()

        self.runner.import_dsm_raster(
            location=location_ctx["location"],
            mapset=location_ctx["mapset"],
            owner_user=context["owner_user"],
            dsm_container_path=dsm_container_path,
            dsm_raster_name=dsm_rast_name,
        )
        return dsm_rast_name

    def _read_raster_resolution(
        self,
        *,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        dsm_raster_name: str,
    ) -> tuple[float, float]:
        info_out = self.runner.read_raster_resolution(
            location=location_ctx["location"],
            mapset=location_ctx["mapset"],
            owner_user=context["owner_user"],
            dsm_raster_name=dsm_raster_name,
        )
        nsres, ewres = self.validator.parse_res_from_rinfo_g_stdout(info_out)
        logger.info("DSM resolution nsres=%s ewres=%s (expected <=1.0)", nsres, ewres)
        return nsres, ewres

    def _validate_resolution(
        self,
        *,
        user_id: int,
        dsm_ready: Dict[str, Any],
        use_epsg: int,
        nsres: float,
        ewres: float,
    ) -> None:
        if not self.validator.is_resolution_within_threshold(nsres=nsres, ewres=ewres, max_resolution=1.0):
            self._insert_file_row_or_raise(
                user_id=user_id,
                stored_filename=dsm_ready["stored_filename"],
                rel_path=dsm_ready["rel_path"],
                file_type=dsm_ready["file_ext"],
                validation_status="invalid_content",
                projection_epsg=use_epsg,
                validation_error=(
                    f"DSM resolution too coarse (nsres={nsres}, ewres={ewres}). "
                    "DSM with 1.0 m resolution or finer is expected."
                ),
            )
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "resolution_too_coarse",
                    "message": (
                        f"DSM resolution too coarse (nsres={nsres}, ewres={ewres}). "
                        "DSM with 1.0 m resolution or finer is expected."
                    ),
                },
            )

    @staticmethod
    def _parse_extent(info_stdout: str) -> Optional[Dict[str, float]]:
        """Read north/south/east/west from `r.info -g` or `v.info -g` output."""
        values: Dict[str, float] = {}
        for line in (info_stdout or "").splitlines():
            key, sep, raw = line.partition("=")
            if sep and key.strip() in ("north", "south", "east", "west"):
                try:
                    values[key.strip()] = float(raw.strip())
                except ValueError:
                    return None
        return values if len(values) == 4 else None

    def _validate_footprints_overlap_dsm(
        self,
        *,
        context: Dict[str, Any],
        location_ctx: Dict[str, Any],
        dsm_raster_name: str,
        buildings_vector_name: str,
        use_epsg: int,
    ) -> None:
        dsm_ext = self._parse_extent(
            self.runner.read_raster_resolution(
                location=location_ctx["location"],
                mapset=location_ctx["mapset"],
                owner_user=context["owner_user"],
                dsm_raster_name=dsm_raster_name,
            )
        )
        vec_ext = self._parse_extent(
            self.runner.read_vector_extent(
                location=location_ctx["location"],
                mapset=location_ctx["mapset"],
                owner_user=context["owner_user"],
                vector_name=buildings_vector_name,
            )
        )
        bbox_overlaps = (
            dsm_ext is not None
            and vec_ext is not None
            and vec_ext["west"] < dsm_ext["east"]
            and vec_ext["east"] > dsm_ext["west"]
            and vec_ext["south"] < dsm_ext["north"]
            and vec_ext["north"] > dsm_ext["south"]
        )
        # A bounding-box overlap is not enough: scattered footprints can surround the
        # DSM without touching it. Count the DSM cells the footprints actually cover.
        covered_cells: Optional[int] = 0
        if bbox_overlaps:
            try:
                covered_cells = self.runner.count_footprint_cells_on_dsm(
                    location=location_ctx["location"],
                    mapset=location_ctx["mapset"],
                    owner_user=context["owner_user"],
                    dsm_raster_name=dsm_raster_name,
                    vector_name=buildings_vector_name,
                )
            except RuntimeError as ex:
                logger.warning("Footprint/DSM coverage check failed; skipping it: %s", ex)
                return
        elif dsm_ext is None or vec_ext is None:
            logger.warning("Could not read DSM/footprint extents; skipping overlap check.")
            return

        if covered_cells:
            logger.info("Footprints cover %s DSM cells.", covered_cells)
            return

        def _fmt(ext: Dict[str, float]) -> str:
            return f"W {ext['west']:.2f} S {ext['south']:.2f} E {ext['east']:.2f} N {ext['north']:.2f}"

        raise HTTPException(
            status_code=422,
            detail={
                "error": "footprints_outside_dsm",
                "message": (
                    f"No building footprint covers the DSM in EPSG {int(use_epsg)} "
                    f"(footprints {_fmt(vec_ext)}, DSM {_fmt(dsm_ext)}). Check that the footprint "
                    "file carries its CRS, or export it in the DSM's CRS, and that both cover "
                    "the same district."
                ),
            },
        )

    def _persist_outputs(
        self,
        *,
        user_id: int,
        location_ctx: Dict[str, Any],
        dsm_ready: Dict[str, Any],
        dsm_raster_name: str,
        buildings_vector_name: str,
        use_epsg: int,
        warnings: List[str],
        nsres: float,
        ewres: float,
    ) -> Dict[str, Any]:
        self._persist_validated_dsm_file_row(
            user_id=user_id,
            dsm_ready=dsm_ready,
            use_epsg=use_epsg,
        )

        parameters = self._build_job_parameters(
            location_ctx=location_ctx,
            dsm_raster_name=dsm_raster_name,
            buildings_vector_name=buildings_vector_name,
            use_epsg=use_epsg,
            warnings=warnings,
            nsres=nsres,
            ewres=ewres,
        )

        self._insert_job_row_or_raise(
            user_id=user_id,
            job_type="upload_import_real_dsm",
            status="finished",
            parameters=parameters,
        )

        self._cache_session_real_dsm_context(
            user_id=user_id,
            location=location_ctx["location"],
            mapset=location_ctx["mapset"],
            dsm_raster_name=dsm_raster_name,
            buildings_vector_name=buildings_vector_name,
        )

        return parameters

    def _persist_validated_dsm_file_row(
        self,
        *,
        user_id: int,
        dsm_ready: Dict[str, Any],
        use_epsg: int,
    ) -> None:
        self._insert_file_row_or_raise(
            user_id=user_id,
            stored_filename=dsm_ready["stored_filename"],
            rel_path=dsm_ready["rel_path"],
            file_type=dsm_ready["file_ext"],
            validation_status="validated",
            projection_epsg=use_epsg,
        )

    def _build_job_parameters(
        self,
        *,
        location_ctx: Dict[str, Any],
        dsm_raster_name: str,
        buildings_vector_name: str,
        use_epsg: int,
        warnings: List[str],
        nsres: float,
        ewres: float,
    ) -> Dict[str, Any]:
        return {
            "location": location_ctx["location"],
            "mapset": location_ctx["mapset"],
            "epsg": use_epsg,
            "dsm_raster": dsm_raster_name,
            "buildings_vector": buildings_vector_name,
            "warnings": warnings,
            "nsres": nsres,
            "ewres": ewres,
            "result_manifest": self._build_result_manifest(
                location=location_ctx["location"],
                mapset=location_ctx["mapset"],
                dsm_raster_name=dsm_raster_name,
                buildings_vector_name=buildings_vector_name,
            ),
        }

    def _build_result_manifest(
        self,
        *,
        location: str,
        mapset: str,
        dsm_raster_name: str,
        buildings_vector_name: str,
    ) -> List[Dict[str, Any]]:
        return [
            _RESULT_MANIFEST.result_entry(
                result_type="raster",
                result_format="grass_raster",
                path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=dsm_raster_name),
                metadata={"name": dsm_raster_name},
            ),
            _RESULT_MANIFEST.result_entry(
                result_type="vector",
                result_format="grass_vector",
                path=_RESULT_MANIFEST.grass_vector_uri(location=location, mapset=mapset, name=buildings_vector_name),
                metadata={"name": buildings_vector_name},
            ),
        ]

    def _cache_session_real_dsm_context(
        self,
        *,
        user_id: int,
        location: str,
        mapset: str,
        dsm_raster_name: str,
        buildings_vector_name: str,
    ) -> None:
        try:
            if str(mapset).startswith("session_"):
                session_id = int(str(mapset).split("session_", 1)[1])
                _VALKEY_CACHE.set_dsm_context_for_session(
                    user_id=user_id,
                    session_id=session_id,
                    location=location,
                    mapset=mapset,
                    dsm_raster=dsm_raster_name,
                    dsm_type="real",
                    buildings_vector=buildings_vector_name,
                )
        except Exception as ex:
            logger.warning("Failed to cache real DSM context in Valkey: %s", ex)

    def _build_response(
        self,
        *,
        location_ctx: Dict[str, Any],
        dsm_raster_name: str,
        buildings_vector_name: str,
        use_epsg: int,
        warnings: List[str],
        nsres: float,
        ewres: float,
        parameters: Dict[str, Any],
    ) -> Dict[str, Any]:
        session_id = int(str(location_ctx["mapset"]).split("session_", 1)[1])
        return {
            "status": "finished",
            "message": "Upload and import of user-provided DSM completed successfully.",
            "location": location_ctx["location"],
            "mapset": location_ctx["mapset"],
            "session_id": session_id,
            "dsm_raster": dsm_raster_name,
            "buildings_vector": buildings_vector_name,
            "dsm_type": "real",
            "resolution": {"nsres": nsres, "ewres": ewres},
            "upload_import": {
                "epsg": use_epsg,
                "warnings": warnings,
            },
            "result_manifest": parameters.get("result_manifest", []),
        }

    def _insert_file_row_or_raise(self, **kwargs: Any) -> None:
        try:
            self.repository.insert_file_row(**kwargs)
        except RealDSMRepositoryError as ex:
            _raise_repo_http_error(operation="insert file row", error=ex)

    def _insert_job_row_or_raise(self, **kwargs: Any) -> None:
        try:
            self.repository.insert_job_row(**kwargs)
        except RealDSMRepositoryError as ex:
            _raise_repo_http_error(operation="insert job row", error=ex)
