from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict

from fastapi import HTTPException

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService
from backend.app.utils.actinia_runner import ActiniaRunner
from backend.app.utils.geodata import to_container_path

logger = logging.getLogger(__name__)
_VALKEY_CACHE = ValkeyCacheService()
_ACTINIA_RUNNER = ActiniaRunner()

# g.proj -g output includes a line like "srid=EPSG:32632" or "srid=EPSG:4326".
_EPSG_RE = re.compile(r"srid=EPSG:(\d+)", re.IGNORECASE)


class BuildingsPreviewService:
    """Export the uploaded buildings-footprint vector (Step 0) as WGS84 GeoJSON for the map.

    The vector lives in whatever CRS the session's GRASS location uses (not necessarily
    WGS84 — it depends on the uploaded DSM's own projection), so this reprojects on export
    rather than assuming it's already WGS84.
    """

    def run(self, *, user_id: int, session_id: int, actinia_owner: str) -> Dict[str, Any]:
        if not actinia_owner or not str(actinia_owner).strip():
            raise HTTPException(
                status_code=401,
                detail={"error": "owner_missing", "message": "actinia_owner is required"},
            )

        ctx = _VALKEY_CACHE.get_dsm_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx or not ctx.get("buildings_vector"):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "buildings_context_not_found",
                    "message": "No buildings footprint found for this session. "
                    "Run Step 0 (Upload DSM & Buildings) first.",
                },
            )

        location = ctx["location"]
        mapset = ctx["mapset"]
        vector_name = ctx["buildings_vector"]

        native_epsg = self._resolve_native_epsg(location=location, mapset=mapset, owner=actinia_owner)

        tmp_dir_host = os.path.join(
            settings.WORKSPACE_TMP_HOST_ROOT, f"session_{session_id}", "buildings_preview"
        )
        os.makedirs(tmp_dir_host, exist_ok=True)

        native_host_path = os.path.join(tmp_dir_host, f"{vector_name}_native.geojson")
        wgs84_host_path = os.path.join(tmp_dir_host, f"{vector_name}_wgs84.geojson")
        native_container_path = to_container_path(
            native_host_path, settings.WORKSPACE_TMP_HOST_ROOT, settings.WORKSPACE_TMP_CONTAINER_ROOT
        )
        wgs84_container_path = to_container_path(
            wgs84_host_path, settings.WORKSPACE_TMP_HOST_ROOT, settings.WORKSPACE_TMP_CONTAINER_ROOT
        )

        try:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=actinia_owner,
                args=[
                    "v.out.ogr",
                    f"input={vector_name}",
                    f"output={native_container_path}",
                    "format=GeoJSON",
                    "--overwrite",
                ],
                check=True,
            )
            if not os.path.exists(native_host_path):
                raise RuntimeError(
                    "v.out.ogr did not produce the expected file on the shared workspace volume.\n"
                    f"expected_host_path={native_host_path}"
                )

            _ACTINIA_RUNNER.docker_exec_sh(
                shell_cmd=(
                    f"ogr2ogr -f GeoJSON {wgs84_container_path} {native_container_path} "
                    f"-s_srs EPSG:{native_epsg} -t_srs EPSG:4326"
                ),
                check=True,
                error_context="ogr2ogr reprojection to WGS84 failed",
            )
            if not os.path.exists(wgs84_host_path):
                raise RuntimeError(
                    "ogr2ogr did not produce the expected reprojected file.\n"
                    f"expected_host_path={wgs84_host_path}"
                )

            with open(wgs84_host_path, "r", encoding="utf-8") as f:
                geojson = json.load(f)
        finally:
            for p in (native_host_path, wgs84_host_path):
                try:
                    os.remove(p)
                except OSError:
                    pass

        feature_count = len(geojson.get("features") or [])
        logger.info(
            "buildings-preview exported (vector=%s location=%s mapset=%s features=%s native_epsg=%s)",
            vector_name, location, mapset, feature_count, native_epsg,
        )

        return {
            "status": "ok",
            "location": location,
            "mapset": mapset,
            "vector": vector_name,
            "feature_count": feature_count,
            "geojson": geojson,
        }

    @staticmethod
    def _resolve_native_epsg(*, location: str, mapset: str, owner: str) -> int:
        proc = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["g.proj", "-g"],
            check=True,
        )
        stdout = str(getattr(proc, "stdout", "") or "")
        match = _EPSG_RE.search(stdout)
        if not match:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "epsg_detection_failed",
                    "message": "Could not determine the session location's EPSG code from g.proj.",
                },
            )
        return int(match.group(1))
