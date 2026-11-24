from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException

from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.dsm_smooth_slope_aspect import DSMSmoothSlopeAspectRepository
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()


class DSMSmoothSlopeAspectResolver:
    """Resolve DSM context for the DSM smooth/slope/aspect workflow."""

    def __init__(self, repository: DSMSmoothSlopeAspectRepository):
        self.repository = repository

    def resolve_dsm_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str]:
        """
        Resolve the DSM context for a session.

        Priority rule:
          1) If a real DSM exists for this session (System 2), use it.
          2) Otherwise, fall back to the synthetic DSM (System 1).

        Returns:
          location, mapset, dsm_raster_name, dsm_type
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_dsm_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            loc_cached = (cached.get("location") or "").strip()
            mapset_cached = (cached.get("mapset") or "").strip()
            dsm_cached = (cached.get("dsm_raster") or "").strip()
            dsm_type_cached = (cached.get("dsm_type") or "unknown").strip()
            if loc_cached and dsm_cached and mapset_cached == target_mapset:
                logger.info(
                    "resolved DSM context from Valkey (user_id=%s session_id=%s mapset=%s location=%s dsm=%s dsm_type=%s)",
                    user_id,
                    session_id,
                    target_mapset,
                    loc_cached,
                    dsm_cached,
                    dsm_type_cached,
                )
                return loc_cached, target_mapset, dsm_cached, dsm_type_cached

        picked = self._pick_latest(
            user_id=user_id,
            session_id=session_id,
            target_mapset=target_mapset,
            job_type="upload_import_real_dsm",
        )
        if picked is not None:
            return picked

        picked = self._pick_latest(
            user_id=user_id,
            session_id=session_id,
            target_mapset=target_mapset,
            job_type="synthetic_dsm",
        )
        if picked is not None:
            return picked

        raise HTTPException(
            status_code=400,
            detail={
                "error": "dsm_context_not_found",
                "message": (
                    "No DSM context found for this session. "
                    "Please run System 2 (real DSM) or System 1 (synthetic DSM) first."
                ),
            },
        )

    def _pick_latest(
        self,
        *,
        user_id: int,
        session_id: int,
        target_mapset: str,
        job_type: str,
    ) -> Optional[Tuple[str, str, str, str]]:
        picked = self.repository.get_latest_job_for_session_and_type(
            user_id=user_id,
            session_id=session_id,
            job_type=job_type,
        )
        if picked is None:
            return None

        _VALKEY_CACHE.set_dsm_context_for_session(
            user_id=user_id,
            session_id=session_id,
            location=picked["location"],
            mapset=target_mapset,
            dsm_raster=picked["dsm_raster"],
            dsm_type=picked["dsm_type"],
        )

        logger.info(
            "resolved DSM context from job_id=%s job_type=%s mapset=%s location=%s dsm_raster=%s dsm_type=%s",
            picked["job_id"],
            job_type,
            target_mapset,
            picked["location"],
            picked["dsm_raster"],
            picked["dsm_type"],
        )
        return (
            picked["location"],
            target_mapset,
            picked["dsm_raster"],
            picked["dsm_type"],
        )


class DSMSmoothSlopeAspectRunner:
    """Run GRASS commands for DSM smoothing and slope/aspect generation."""

    def run_smoothing_and_slope_aspect(
        self,
        *,
        location: str,
        mapset: str,
        dsm_name: str,
        runner_owner: str,
        final_smoothed_name: str = "smoothed_DSM",
        slope_name: str = "slope",
        aspect_name: str = "aspect",
        smoothing_pipeline: Optional[List[Tuple[str, int]]] = None,
    ) -> Dict[str, str]:
        """
        Execute the System 3 GRASS workflow:
          1) g.region raster=<dsm_name>
          2) r.neighbors smoothing chain => final_smoothed_name
          3) r.slope.aspect elevation=<final_smoothed_name> => slope, aspect
          4) g.remove intermediate rasters
        """
        if not runner_owner or not str(runner_owner).strip():
            raise RuntimeError("runner_owner is required and must come from logged-in user")

        if smoothing_pipeline is None:
            smoothing_pipeline = [("average", 7), ("median", 3)]

        self.assert_raster_has_non_null_cells(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            raster_name=dsm_name,
            raster_role="input DSM",
        )

        self._run_command(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            args=["g.region", f"raster={dsm_name}", "-a", "-p"],
        )

        intermediate_names = self._run_smoothing_pipeline(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            dsm_name=dsm_name,
            final_smoothed_name=final_smoothed_name,
            smoothing_pipeline=smoothing_pipeline,
        )

        self.assert_raster_has_non_null_cells(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            raster_name=final_smoothed_name,
            raster_role="smoothed DSM",
        )

        self._run_command(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            args=[
                "r.slope.aspect",
                "-e",
                f"elevation={final_smoothed_name}",
                f"slope={slope_name}",
                f"aspect={aspect_name}",
                "format=degrees",
                "min_slope=0.0",
                "--overwrite",
            ],
        )

        self.assert_raster_has_non_null_cells(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            raster_name=slope_name,
            raster_role="slope raster",
        )
        self.assert_raster_has_non_null_cells(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            raster_name=aspect_name,
            raster_role="aspect raster",
        )

        self._cleanup_intermediate_rasters(
            location=location,
            mapset=mapset,
            owner=runner_owner,
            intermediate_names=intermediate_names,
        )

        return {
            "smoothed_dsm": final_smoothed_name,
            "slope_raster": slope_name,
            "aspect_raster": aspect_name,
        }

    def _run_smoothing_pipeline(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        dsm_name: str,
        final_smoothed_name: str,
        smoothing_pipeline: List[Tuple[str, int]],
    ) -> List[str]:
        prev = dsm_name
        intermediate_names: List[str] = []

        if not smoothing_pipeline:
            # No smoothing: later steps still read the DSM under final_smoothed_name.
            self._run_command(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["g.copy", f"raster={dsm_name},{final_smoothed_name}", "--overwrite"],
            )
            return intermediate_names

        for idx, (method, size) in enumerate(smoothing_pipeline, start=1):
            is_last = idx == len(smoothing_pipeline)
            out_name = final_smoothed_name if is_last else f"{final_smoothed_name}_s{idx}"

            self._run_command(
                location=location,
                mapset=mapset,
                owner=owner,
                args=[
                    "r.neighbors",
                    f"input={prev}",
                    f"output={out_name}",
                    f"method={method}",
                    f"size={int(size)}",
                    "--overwrite",
                ],
            )

            if not is_last:
                intermediate_names.append(out_name)
            prev = out_name

        return intermediate_names

    def _cleanup_intermediate_rasters(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        intermediate_names: List[str],
    ) -> None:
        for tmp_name in intermediate_names:
            self._run_command(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["g.remove", "-f", "type=raster", f"name={tmp_name}"],
            )

    @staticmethod
    def _run_command(*, location: str, mapset: str, owner: str, args: List[str]) -> None:
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=args,
            check=True,
        )

    @staticmethod
    def _run_command_stdout(*, location: str, mapset: str, owner: str, args: List[str]) -> str:
        proc = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=args,
            check=True,
        )
        return str(getattr(proc, "stdout", "") or "")

    def assert_raster_has_non_null_cells(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        raster_name: str,
        raster_role: str,
    ) -> None:
        stats_out = self._run_command_stdout(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["r.univar", "-gr", f"map={raster_name}"],
        )
        non_null_cells = self._parse_raster_non_null_cell_count(stats_out)
        if non_null_cells > 0:
            return

        raise RuntimeError(
            "DSM smoothing pipeline produced an empty raster.\n"
            f"role={raster_role}\n"
            f"location={location}\n"
            f"mapset={mapset}\n"
            f"raster={raster_name}\n"
            f"r.univar output:\n{stats_out}"
        )

    @staticmethod
    def _parse_raster_non_null_cell_count(stdout: str) -> int:
        for line in (stdout or "").splitlines():
            line = (line or "").strip()
            if not line.startswith("n="):
                continue
            try:
                return int(float((line.split("=", 1)[1] or "0").strip() or "0"))
            except (TypeError, ValueError):
                return 0
        return 0
