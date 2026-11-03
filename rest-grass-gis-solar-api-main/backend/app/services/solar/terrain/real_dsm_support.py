from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from fastapi import HTTPException, UploadFile

from backend.app.core.actinia_workspace import ActiniaWorkspace
from backend.app.utils.files import unique_dest_path
from backend.app.utils.geodata import rel_path_for_db, sanitize_grass_name

_WORKSPACE = ActiniaWorkspace()


class RealDSMResolver:
    """Resolver support for the real DSM system."""

    @staticmethod
    def resolve_owner_and_fs_owner(*, actinia_owner: str) -> Tuple[str, str]:
        owner_user = sanitize_grass_name(actinia_owner.replace("-", "_"))
        fs_owner = _WORKSPACE.fs_owner_safe(owner_user)
        return owner_user, fs_owner

    @staticmethod
    def resolve_location_and_mapset(
        *,
        owner_user: str,
        location_user_tag: Optional[str],
        use_epsg: int,
        mapset_name: str,
    ) -> Tuple[str, str]:
        user_tag = sanitize_grass_name((location_user_tag or owner_user).replace("-", "_"))
        location = f"{user_tag}_epsg{use_epsg}"
        return location, mapset_name

    @staticmethod
    def ensure_location_and_mapset(*, owner_user: str, location: str, mapset: str, use_epsg: int) -> None:
        _WORKSPACE.ensure_location(location=location, epsg=use_epsg, owner_user=owner_user)
        _WORKSPACE.ensure_mapset(location=location, mapset=mapset, owner_user=owner_user)

    @staticmethod
    def resolve_unique_dest_path(path: Path) -> Path:
        return unique_dest_path(path)

    @staticmethod
    def resolve_uploads_root(*, storage_root: str, location: str, mapset: str) -> Path:
        uploads_root = Path(storage_root) / "uploads" / location / mapset
        uploads_root.mkdir(parents=True, exist_ok=True)
        return uploads_root

    @staticmethod
    def resolve_stored_filename(*, upload: UploadFile, saved_name: str) -> str:
        return os.path.basename(upload.filename or saved_name)

    @staticmethod
    def resolve_file_extension(*, stored_filename: str) -> str:
        return os.path.splitext(stored_filename)[1].lower().lstrip(".") or "unknown"

    @staticmethod
    def resolve_relative_path(*, host_path: str, storage_root: str, tmp_root: str) -> str:
        return rel_path_for_db(
            host_path,
            primary_root=storage_root,
            secondary_root=tmp_root,
        )

    @staticmethod
    def resolve_storage_relative_path(*, host_path: str, storage_root: str) -> str:
        return os.path.relpath(host_path, storage_root).replace("\\", "/")

    @staticmethod
    def resolve_buildings_vector_name(*, stored_filename: str) -> str:
        base_name = sanitize_grass_name(os.path.splitext(os.path.basename(stored_filename))[0])
        return f"{base_name}_input"

    @staticmethod
    def resolve_dsm_raster_name() -> str:
        return "real_DSM"

    @staticmethod
    def detect_epsg_from_raster(host_path: str) -> Optional[int]:
        """Try to detect EPSG code from a raster file using GDAL."""
        try:
            from osgeo import gdal, osr  # type: ignore
        except ImportError:
            return None

        ds = gdal.Open(host_path)
        if ds is None:
            return None

        wkt = ds.GetProjection()
        if not wkt:
            return None

        srs = osr.SpatialReference()
        try:
            srs.ImportFromWkt(wkt)
        except Exception:
            return None

        try:
            if srs.IsProjected():
                auth_name = srs.GetAuthorityName(None)
                auth_code = srs.GetAuthorityCode(None)
            else:
                auth_name = srs.GetAuthorityName("GEOGCS")
                auth_code = srs.GetAuthorityCode("GEOGCS")

            if auth_name and auth_code:
                return int(auth_code)
        except Exception:
            return None

        return None


class RealDSMValidator:
    """Validation support for the real DSM system."""

    @staticmethod
    def validate_required_inputs(
        *,
        dsm_file_input: UploadFile | None,
        buildings_file_input: UploadFile | None,
    ) -> None:
        if dsm_file_input is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "dsm_required",
                    "message": "DSM raster file is required ",
                },
            )

        if buildings_file_input is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "buildings_required",
                    "message": "Buildings footprint file is required.",
                },
            )

    @staticmethod
    def validate_workspace_tmp(*, tmp_root: str | None) -> str:
        if not tmp_root:
            raise HTTPException(
                status_code=500,
                detail={"error": "missing_workspace_tmp", "message": "WORKSPACE_TMP_HOST_ROOT is required."},
            )
        return tmp_root

    @staticmethod
    def validate_actinia_owner(*, actinia_owner: str | None) -> str:
        if not actinia_owner:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "missing_actinia_owner",
                    "message": "actinia_owner must be provided.",
                },
            )
        return actinia_owner

    @staticmethod
    def resolve_epsg(*, epsg_override: int | None, detected_epsg: int | None) -> int:
        if epsg_override is not None:
            return int(epsg_override)

        if detected_epsg is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "epsg_required",
                    "message": "Projection/CRS not found in the DSM raster. Please provide EPSG manually.",
                },
            )

        return int(detected_epsg)

    @staticmethod
    def append_epsg_override_warning_if_needed(
        *,
        warnings: list[str],
        epsg_override: int | None,
        detected_epsg: int | None,
    ) -> None:
        if epsg_override is not None and detected_epsg is not None and int(epsg_override) != int(detected_epsg):
            warnings.append(
                f"Ignored detected EPSG {int(detected_epsg)}; override EPSG {int(epsg_override)} used."
            )

    @staticmethod
    def parse_res_from_rinfo_g_stdout(stdout: object) -> Tuple[float, float]:
        if stdout is None:
            txt = ""
        elif hasattr(stdout, "stdout"):
            txt = getattr(stdout, "stdout", "") or ""
        else:
            txt = str(stdout)

        nsres = None
        ewres = None

        for ln in (txt or "").splitlines():
            ln = ln.strip()
            if ln.startswith("nsres="):
                try:
                    nsres = float(ln.split("=", 1)[1])
                except ValueError:
                    pass
            elif ln.startswith("ewres="):
                try:
                    ewres = float(ln.split("=", 1)[1])
                except ValueError:
                    pass

        if nsres is None or ewres is None:
            raise RuntimeError(f"Cannot parse nsres/ewres from r.info -g output: {txt!r}")

        return nsres, ewres

    @staticmethod
    def is_resolution_within_threshold(*, nsres: float, ewres: float, max_resolution: float = 1.0) -> bool:
        return max(nsres, ewres) <= max_resolution
