from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import logging

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.core.result_manifest import ResultManifest
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.synthetic_dsm import SyntheticDSMRepository
from backend.app.services.solar.terrain.synthetic_dsm_importer import SyntheticDSMImporter
from backend.app.services.solar.terrain.synthetic_dsm_support import (
    BufferIterationRunnerPlan,
    BuildingAttrsRunnerPlan,
    HeightFromDsmRunnerPlan,
    SyntheticDSMImportContext,
    SyntheticDSMPlanBuilder,
    SyntheticDSMPreflightContext,
    SyntheticDSMResolver,
    SyntheticDSMSessionContext,
)
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()
_RESULT_MANIFEST = ResultManifest()


@dataclass(frozen=True)
class SyntheticDSMExecutionPlan:
    attrs_map: str
    base_height_rast: str
    base_plan: BuildingAttrsRunnerPlan | HeightFromDsmRunnerPlan
    height_source_mode: str


class SyntheticDSMRunner:
    """Runner layer for executing GRASS/Actinia process-chain steps."""

    def run_building_attrs(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        plan: BuildingAttrsRunnerPlan,
    ) -> BuildingAttrsRunnerPlan:
        self._run_plan_steps(
            location=location,
            mapset=mapset,
            owner=owner,
            steps=plan.steps,
            overwrite=True,
        )
        return plan

    def run_height_from_dsm(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        plan: HeightFromDsmRunnerPlan,
    ) -> HeightFromDsmRunnerPlan:
        self._run_plan_steps(
            location=location,
            mapset=mapset,
            owner=owner,
            steps=plan.steps,
            overwrite=True,
        )
        return plan

    def run_buffer_iteration(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        plan: BufferIterationRunnerPlan,
    ) -> BufferIterationRunnerPlan:
        buf_topo_stdout = ""
        src_topo_stdout = ""

        for args in plan.base_steps:
            if args[:2] == ["v.info", "-t"] and args[2].startswith("map="):
                out = self.run_command_stdout(
                    location=location,
                    mapset=mapset,
                    owner=owner,
                    args=args,
                    check=True,
                ) or ""

                if not buf_topo_stdout:
                    buf_topo_stdout = out
                else:
                    src_topo_stdout = out
            else:
                self.run_command(
                    location=location,
                    mapset=mapset,
                    owner=owner,
                    args=args,
                    check=True,
                    overwrite=True,
                )

        buf_areas = self.parse_buf_areas_from_stdout(buf_topo_stdout or "")
        src_areas = self.parse_buf_areas_from_stdout(src_topo_stdout or "")

        if buf_areas > 0 and src_areas > 0:
            self._run_plan_steps(
                location=location,
                mapset=mapset,
                owner=owner,
                steps=plan.guarded_steps,
                overwrite=True,
            )

        return plan

    def _run_plan_steps(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        steps: List[List[str]],
        overwrite: bool = True,
    ) -> None:
        for args in steps:
            if not args:
                continue
            self.run_command(
                location=location,
                mapset=mapset,
                owner=owner,
                args=args,
                check=True,
                overwrite=overwrite,
            )

    def run_command(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        args: List[str],
        check: bool = True,
        overwrite: bool = False,
    ) -> None:
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=args,
            check=check,
            overwrite=overwrite,
        )

    def run_command_stdout(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        args: List[str],
        check: bool = True,
    ) -> str:
        res = _ACTINIA_RUNNER.grass_exec(location=location, mapset=mapset, owner=owner, args=args, check=check)

        if isinstance(res, str):
            return res

        if isinstance(res, dict):
            return str(res.get("stdout") or res.get("output") or "")

        out = getattr(res, "stdout", None)
        if isinstance(out, (str, bytes)):
            return out.decode() if isinstance(out, bytes) else out

        return ""

    def parse_buf_areas_from_stdout(self, stdout: str) -> int:
        """Parse `areas=<n>` from `v.info -t` output; return 0 when unavailable."""
        vt = (stdout or "").strip()
        if not vt:
            logger.warning("SyntheticDSM buffer: empty v.info -t stdout; treating areas=0.")
            return 0

        try:
            for ln in vt.splitlines():
                ln = (ln or "").strip()
                if ln.startswith("areas="):
                    return int((ln.split("=", 1)[1] or "0").strip() or "0")
        except Exception:
            logger.warning("SyntheticDSM buffer: failed to parse areas from v.info -t stdout: %r", vt)

        return 0

    def assert_raster_has_non_null_cells(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        raster_name: str,
        raster_role: str,
    ) -> None:
        stats_out = self.run_command_stdout(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["r.univar", "-g", f"map={raster_name}"],
            check=True,
        )
        non_null_cells = self._parse_raster_non_null_cell_count(stats_out)
        if non_null_cells > 0:
            return

        raise RuntimeError(
            "Synthetic DSM produced an empty raster.\n"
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


class SyntheticDSMService:
    """Main orchestrator for the synthetic DSM workflow."""

    def __init__(
        self,
        *,
        repository: Optional[SyntheticDSMRepository] = None,
        resolver: Optional[SyntheticDSMResolver] = None,
        plan_builder: Optional[SyntheticDSMPlanBuilder] = None,
        importer: Optional[SyntheticDSMImporter] = None,
        runner: Optional[SyntheticDSMRunner] = None,
    ) -> None:
        self.repository = repository or SyntheticDSMRepository()
        self.resolver = resolver or SyntheticDSMResolver()
        self.plan_builder = plan_builder or SyntheticDSMPlanBuilder()
        self.importer = importer or SyntheticDSMImporter(
            repository=self.repository,
            resolver=self.resolver,
        )
        self.runner = runner or SyntheticDSMRunner()

    def run(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        mapset_name: str,
        buildings_input: UploadFile,
        dsm_input: UploadFile | None = None,
        dtm_input: UploadFile | None = None,
        epsg: int | None,
        actinia_owner: str | None,
        location_user_tag: str | None = None,
        height_source_col: str,
        slope_min_deg: float,
        slope_max_deg: float,
        step_m: float,
        res_m: float,
    ) -> Dict[str, Any]:
        self.repository.bind(db)

        # 1) resolve context
        session_ctx = self._resolve_context(
            user_id=user_id,
            session_id=session_id,
            mapset_name=mapset_name,
            actinia_owner=actinia_owner,
            location_user_tag=location_user_tag,
        )
        output_names = self._resolve_output_names()

        # 2) validate inputs
        validated = self._validate_inputs(
            buildings_input=buildings_input,
            dsm_input=dsm_input,
            dtm_input=dtm_input,
            actinia_owner=actinia_owner,
            mapset_name=mapset_name,
            height_source_col=height_source_col,
        )

        # 3) import sources
        import_ctx = self._import_sources(
            db=db,
            session_ctx=session_ctx,
            buildings_input=buildings_input,
            dsm_input=dsm_input,
            dtm_input=dtm_input,
            epsg=epsg,
            validated=validated,
        )

        # 4) build preflight context
        preflight_ctx = self._build_preflight_context(
            import_ctx=import_ctx,
            runner_owner=session_ctx.runner_owner,
            step_m=step_m,
            res_m=res_m,
        )

        # 5) build execution plans
        execution_plan = self._build_execution_plans(
            import_ctx=import_ctx,
            validated=validated,
            preflight_ctx=preflight_ctx,
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            res_m=res_m,
            height_source_col_clean=validated["height_source_col_clean"],
        )

        # 6) execute plans
        ring_rasters = self._execute_plans(
            import_ctx=import_ctx,
            preflight_ctx=preflight_ctx,
            execution_plan=execution_plan,
            runner_owner=session_ctx.runner_owner,
            step_m=step_m,
            out_layer_prefix=output_names["out_layer_prefix"],
            synthetic_dsm_name=output_names["synthetic_dsm_name"],
        )

        # 7) persist outputs
        dsm_job_params = self._persist_outputs(
            db=db,
            session_ctx=session_ctx,
            import_ctx=import_ctx,
            execution_plan=execution_plan,
            ring_rasters=ring_rasters,
            validated=validated,
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            step_m=step_m,
            res_m=res_m,
            height_source_col_clean=validated["height_source_col_clean"],
            synthetic_dsm_name=output_names["synthetic_dsm_name"],
        )

        # 8) build response
        return self._build_response(
            session_ctx=session_ctx,
            import_ctx=import_ctx,
            execution_plan=execution_plan,
            ring_rasters=ring_rasters,
            dsm_job_params=dsm_job_params,
            validated=validated,
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            step_m=step_m,
            res_m=res_m,
            height_source_col_clean=validated["height_source_col_clean"],
            synthetic_dsm_name=output_names["synthetic_dsm_name"],
        )

    def _resolve_context(
        self,
        *,
        user_id: int,
        session_id: int,
        mapset_name: str,
        actinia_owner: Optional[str],
        location_user_tag: Optional[str],
    ) -> SyntheticDSMSessionContext:
        return self.resolver.resolve_session_context(
            user_id=user_id,
            session_id=session_id,
            mapset_name=mapset_name,
            actinia_owner=actinia_owner,
            location_user_tag=location_user_tag,
        )

    def _resolve_output_names(self) -> Dict[str, str]:
        return self.resolver.resolve_output_names()

    def _validate_inputs(
        self,
        *,
        buildings_input: UploadFile,
        dsm_input: UploadFile | None,
        dtm_input: UploadFile | None,
        actinia_owner: str | None,
        mapset_name: str,
        height_source_col: str,
    ) -> Dict[str, Any]:
        self._require_buildings_file(buildings_input=buildings_input)

        height_source_col_clean = (height_source_col or "").strip()
        has_height_col = bool(height_source_col_clean)
        has_dsm = dsm_input is not None
        has_dtm = dtm_input is not None

        self._validate_height_source_inputs(
            has_height_col=has_height_col,
            has_dsm=has_dsm,
            has_dtm=has_dtm,
        )
        self._validate_required_runtime_inputs(
            actinia_owner=actinia_owner,
            mapset_name=mapset_name,
        )

        return {
            "has_height_col": has_height_col,
            "has_dsm": has_dsm,
            "has_dtm": has_dtm,
            "height_source_col_clean": height_source_col_clean,
        }

    def _require_buildings_file(self, *, buildings_input: UploadFile | None) -> None:
        if buildings_input is None:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "vector_required",
                    "message": "Building footprint vector file is required.",
                },
            )

    def _validate_height_source_inputs(
        self,
        *,
        has_height_col: bool,
        has_dsm: bool,
        has_dtm: bool,
    ) -> None:
        if not has_height_col and not (has_dsm and has_dtm):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "height_or_dsm_dtm_required",
                    "message": (
                        "You must either provide a non-empty 'height_source_col' "
                        "or upload both DSM and DTM rasters to derive heights from raster data."
                    ),
                },
            )
        if not has_height_col and has_dsm and not has_dtm:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "dtm_required",
                    "message": "When 'height_source_col' is empty, both DSM and DTM must be provided.",
                },
            )
        if not has_height_col and has_dtm and not has_dsm:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "dsm_required",
                    "message": "When 'height_source_col' is empty, both DSM and DTM must be provided.",
                },
            )

    def _validate_required_runtime_inputs(
        self,
        *,
        actinia_owner: str | None,
        mapset_name: str,
    ) -> None:
        if not actinia_owner:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_actinia_owner", "message": "actinia_owner is required"},
            )
        if not mapset_name:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_mapset", "message": "mapset_name is required"},
            )

    def _import_sources(
        self,
        *,
        db: Session,
        session_ctx: SyntheticDSMSessionContext,
        buildings_input: UploadFile,
        dsm_input: UploadFile | None,
        dtm_input: UploadFile | None,
        epsg: int | None,
        validated: Dict[str, Any],
    ) -> SyntheticDSMImportContext:
        has_dsm = validated["has_dsm"]
        has_dtm = validated["has_dtm"]

        if has_dsm or has_dtm:
            vec_res = self.importer.upload_import_vector_and_rasters_combined(
                db=db,
                user_id=session_ctx.user_id,
                session_id=session_ctx.session_id,
                mapset_name=session_ctx.mapset_name,
                vector_file=buildings_input,
                dsm_file=dsm_input if has_dsm else None,
                dtm_file=dtm_input if has_dtm else None,
                epsg_override=epsg,
                actinia_owner=session_ctx.actinia_owner,
                location_user_tag=session_ctx.location_user_tag,
                fs_owner=str(session_ctx.fs_owner),
            )
        else:
            vec_res = self.importer.import_vector_from_upload(
                db=db,
                user_id=session_ctx.user_id,
                session_id=session_ctx.session_id,
                actinia_owner=session_ctx.actinia_owner,
                location_user_tag=session_ctx.location_user_tag,
                mapset_name=session_ctx.mapset_name,
                vector_file=buildings_input,
                epsg_override=epsg,
            )

        import_ctx = self.resolver.resolve_import_context(vec_res=vec_res)

        logger.info(
            "SyntheticDSM(runner): upload/import completed (user_id=%s session_id=%s location=%s mapset=%s vector=%s epsg=%s dsm=%s dtm=%s)",
            session_ctx.user_id,
            session_ctx.session_id,
            import_ctx.location,
            import_ctx.mapset,
            import_ctx.vector_name,
            import_ctx.epsg,
            import_ctx.dsm_rast_name,
            import_ctx.dtm_rast_name,
        )

        return import_ctx

    def _build_preflight_context(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        runner_owner: Optional[str],
        step_m: float,
        res_m: float,
    ) -> SyntheticDSMPreflightContext:
        if not runner_owner:
            raise RuntimeError("Runner owner is required")

        self.runner.run_command(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["g.mapset", f"mapset={import_ctx.mapset}"],
            check=True,
            overwrite=False,
        )

        proj_out = self.runner.run_command_stdout(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["g.proj", "-g"],
            check=True,
        )
        info_g_out = self.runner.run_command_stdout(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["v.info", "-g", f"map={import_ctx.vector_name}"],
            check=True,
        )
        reg_g_out = self.runner.run_command_stdout(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["g.region", "-g", f"vector={import_ctx.vector_name}"],
            check=True,
        )

        preflight_ctx = self.resolver.resolve_preflight_context(
            proj_out=proj_out,
            info_g_out=info_g_out,
            reg_g_out=reg_g_out,
            step_m=step_m,
            res_m=res_m,
        )

        logger.info(
            "SyntheticDSM(runner) preflight bbox: north=%s south=%s east=%s west=%s mean_lat=%s is_degree=%s",
            preflight_ctx.north,
            preflight_ctx.south,
            preflight_ctx.east,
            preflight_ctx.west,
            preflight_ctx.mean_lat,
            preflight_ctx.is_degree,
        )
        logger.info(
            "SyntheticDSM(runner) derived: nsres=%s ewres=%s step_m_const_degree=%s max_distance_m=%s max_loops=%s",
            preflight_ctx.region_nsres,
            preflight_ctx.region_ewres,
            preflight_ctx.step_m_const_degree,
            preflight_ctx.max_distance_m,
            preflight_ctx.max_loops,
        )

        return preflight_ctx

    def _build_execution_plans(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        validated: Dict[str, Any],
        preflight_ctx: SyntheticDSMPreflightContext,
        slope_min_deg: float,
        slope_max_deg: float,
        res_m: float,
        height_source_col_clean: str,
    ) -> SyntheticDSMExecutionPlan:
        has_height_col = validated["has_height_col"]

        if has_height_col:
            execution_plan = self._build_execution_plan_from_height_column(
                import_ctx=import_ctx,
                preflight_ctx=preflight_ctx,
                slope_min_deg=slope_min_deg,
                slope_max_deg=slope_max_deg,
                res_m=res_m,
                height_source_col_clean=height_source_col_clean,
            )
        else:
            execution_plan = self._build_execution_plan_from_dsm_dtm(
                import_ctx=import_ctx,
                preflight_ctx=preflight_ctx,
                slope_min_deg=slope_min_deg,
                slope_max_deg=slope_max_deg,
                res_m=res_m,
            )

        logger.info(
            "SyntheticDSM(runner) base_height_rast=%s attrs_map=%s",
            execution_plan.base_height_rast,
            execution_plan.attrs_map,
        )
        return execution_plan

    def _build_execution_plan_from_height_column(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        preflight_ctx: SyntheticDSMPreflightContext,
        slope_min_deg: float,
        slope_max_deg: float,
        res_m: float,
        height_source_col_clean: str,
    ) -> SyntheticDSMExecutionPlan:
        attrs_map = f"{import_ctx.vector_name}_attrs"
        logger.info(
            "SyntheticDSM(runner) attrs: attribute-based (height_col=%s)",
            height_source_col_clean,
        )

        base_plan = self.plan_builder.build_building_attrs_plan(
            mapset=import_ctx.mapset,
            map_name=import_ctx.vector_name,
            height_source_col=height_source_col_clean,
            out_map_name=attrs_map,
            dst_height_col="building_height",
            dst_slope_col="slope",
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            res_m=res_m,
            region_nsres=preflight_ctx.region_nsres,
            region_ewres=preflight_ctx.region_ewres,
        )

        return SyntheticDSMExecutionPlan(
            attrs_map=attrs_map,
            base_height_rast=f"{attrs_map}_rast",
            base_plan=base_plan,
            height_source_mode="attribute_column",
        )

    def _build_execution_plan_from_dsm_dtm(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        preflight_ctx: SyntheticDSMPreflightContext,
        slope_min_deg: float,
        slope_max_deg: float,
        res_m: float,
    ) -> SyntheticDSMExecutionPlan:
        if not (import_ctx.dsm_rast_name and import_ctx.dtm_rast_name):
            raise RuntimeError(
                "DSM/DTM rasters not available in GRASS for height derivation "
                "(expected both DSM and DTM after upload)."
            )

        attrs_map = import_ctx.vector_name
        logger.info(
            "SyntheticDSM(runner) attrs: DSM/DTM-based (dsm=%s dtm=%s)",
            import_ctx.dsm_rast_name,
            import_ctx.dtm_rast_name,
        )

        base_plan = self.plan_builder.build_height_from_dsm_plan(
            mapset=import_ctx.mapset,
            buildings_vec=attrs_map,
            dsm5m_map=import_ctx.dsm_rast_name,
            dtm5m_map=import_ctx.dtm_rast_name,
            dst_height_col="building_height",
            dst_slope_col="slope",
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            stat_method="average",
            res_m=res_m,
            region_nsres=preflight_ctx.region_nsres,
            region_ewres=preflight_ctx.region_ewres,
        )

        return SyntheticDSMExecutionPlan(
            attrs_map=attrs_map,
            base_height_rast=f"{attrs_map}_rast",
            base_plan=base_plan,
            height_source_mode="dsm_dtm",
        )

    def _execute_plans(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        preflight_ctx: SyntheticDSMPreflightContext,
        execution_plan: SyntheticDSMExecutionPlan,
        runner_owner: Optional[str],
        step_m: float,
        out_layer_prefix: str,
        synthetic_dsm_name: str,
    ) -> List[str]:
        if not runner_owner:
            raise RuntimeError("Runner owner is required")

        self._execute_base_height_plan(
            import_ctx=import_ctx,
            execution_plan=execution_plan,
            runner_owner=runner_owner,
        )
        ring_rasters = self._collect_ring_rasters(
            import_ctx=import_ctx,
            preflight_ctx=preflight_ctx,
            execution_plan=execution_plan,
            runner_owner=runner_owner,
            step_m=step_m,
            out_layer_prefix=out_layer_prefix,
        )
        self._build_synthetic_dsm(
            import_ctx=import_ctx,
            preflight_ctx=preflight_ctx,
            execution_plan=execution_plan,
            runner_owner=runner_owner,
            ring_rasters=ring_rasters,
            synthetic_dsm_name=synthetic_dsm_name,
        )
        return ring_rasters

    def _execute_base_height_plan(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        execution_plan: SyntheticDSMExecutionPlan,
        runner_owner: str,
    ) -> None:
        if isinstance(execution_plan.base_plan, BuildingAttrsRunnerPlan):
            self.runner.run_building_attrs(
                location=import_ctx.location,
                mapset=import_ctx.mapset,
                owner=runner_owner,
                plan=execution_plan.base_plan,
            )
        else:
            self.runner.run_height_from_dsm(
                location=import_ctx.location,
                mapset=import_ctx.mapset,
                owner=runner_owner,
                plan=execution_plan.base_plan,
            )

        self.runner.assert_raster_has_non_null_cells(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            raster_name=execution_plan.base_height_rast,
            raster_role="base height raster",
        )

    def _collect_ring_rasters(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        preflight_ctx: SyntheticDSMPreflightContext,
        execution_plan: SyntheticDSMExecutionPlan,
        runner_owner: str,
        step_m: float,
        out_layer_prefix: str,
    ) -> List[str]:
        ring_rasters: List[str] = []
        ring_step_distance = (
            float(preflight_ctx.step_m_const_degree)
            if abs(float(preflight_ctx.step_m_const_degree)) > 1e-12
            else float(step_m)
        )

        for ring_idx in range(1, preflight_ctx.max_loops + 1):
            ring_label = self._format_ring_label(ring_idx=ring_idx, step_m=step_m)
            pre_areas = self._run_pre_buffer_check(
                import_ctx=import_ctx,
                runner_owner=runner_owner,
                attrs_map=execution_plan.attrs_map,
                ring_label=ring_label,
                ring_idx=ring_idx,
                ring_step_distance=ring_step_distance,
            )
            logger.info(
                "SyntheticDSM(runner) buffer pre-check: ring_idx=%s -> areas=%s",
                ring_idx,
                pre_areas,
            )
            if pre_areas <= 0:
                logger.warning(
                    "SyntheticDSM(runner) buffer: pre-check areas<=0 at ring_idx=%s; stopping early.",
                    ring_idx,
                )
                break

            ring_plan = self.plan_builder.build_buffer_iteration_plan(
                mapset=import_ctx.mapset,
                src_map=execution_plan.attrs_map,
                tmp_prefix="buf",
                ring_idx=ring_idx,
                step_m_const=step_m,
                step_m_const_degree=preflight_ctx.step_m_const_degree,
                out_layer_prefix=out_layer_prefix,
                region_nsres=preflight_ctx.region_nsres,
                region_ewres=preflight_ctx.region_ewres,
            )
            self.runner.run_buffer_iteration(
                location=import_ctx.location,
                mapset=import_ctx.mapset,
                owner=runner_owner,
                plan=ring_plan,
            )

            ring_topo = self.runner.run_command_stdout(
                location=import_ctx.location,
                mapset=import_ctx.mapset,
                owner=runner_owner,
                args=["v.info", "-t", f"map=buf_{ring_label}"],
                check=True,
            )

            areas = self.runner.parse_buf_areas_from_stdout(ring_topo or "")
            logger.info("SyntheticDSM(runner) buffer: ring_idx=%s -> areas=%s", ring_idx, areas)
            if areas <= 0:
                logger.warning(
                    "SyntheticDSM(runner) buffer: ring_idx=%s produced areas<=0; stopping.",
                    ring_idx,
                )
                break

            ring_rasters.append(f"{out_layer_prefix}_{ring_label}_m_rast")

        logger.info(
            "SyntheticDSM(runner) buffer: produced %s ring rasters: %s",
            len(ring_rasters),
            ring_rasters,
        )
        return ring_rasters

    @staticmethod
    def _format_ring_label(*, ring_idx: int, step_m: float) -> str:
        return f"{ring_idx * float(step_m):g}".replace(".", "_")

    def _run_pre_buffer_check(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        runner_owner: str,
        attrs_map: str,
        ring_label: str,
        ring_idx: int,
        ring_step_distance: float,
    ) -> int:
        tmp_pre = f"pre_buf_{ring_label}"
        self.runner.run_command(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=[
                "v.buffer",
                "-t",
                f"input={attrs_map}",
                f"output={tmp_pre}",
                f"distance={-abs(ring_step_distance * ring_idx)}",
                "type=area",
            ],
            check=True,
            overwrite=True,
        )
        topo_out = self.runner.run_command_stdout(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["v.info", "-t", f"map={tmp_pre}"],
            check=True,
        )
        self.runner.run_command(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=["g.remove", "-f", "type=vector", f"name={tmp_pre}"],
            check=False,
            overwrite=False,
        )
        return self.runner.parse_buf_areas_from_stdout(topo_out or "")

    def _build_synthetic_dsm(
        self,
        *,
        import_ctx: SyntheticDSMImportContext,
        preflight_ctx: SyntheticDSMPreflightContext,
        execution_plan: SyntheticDSMExecutionPlan,
        runner_owner: str,
        ring_rasters: List[str],
        synthetic_dsm_name: str,
    ) -> None:
        self.runner.run_command(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=[
                "g.region",
                "-p",
                f"raster={execution_plan.base_height_rast}",
                f"nsres={preflight_ctx.region_nsres}",
                f"ewres={preflight_ctx.region_ewres}",
            ],
            check=True,
            overwrite=False,
        )

        input_rasters = [execution_plan.base_height_rast] + ring_rasters
        self.runner.run_command(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            args=[
                "r.series",
                f"input={','.join(input_rasters)}",
                "method=sum",
                f"output={synthetic_dsm_name}",
            ],
            check=True,
            overwrite=True,
        )

        self.runner.assert_raster_has_non_null_cells(
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            owner=runner_owner,
            raster_name=synthetic_dsm_name,
            raster_role="synthetic DSM",
        )

    def _persist_outputs(
        self,
        *,
        db: Session,
        session_ctx: SyntheticDSMSessionContext,
        import_ctx: SyntheticDSMImportContext,
        execution_plan: SyntheticDSMExecutionPlan,
        ring_rasters: List[str],
        validated: Dict[str, Any],
        slope_min_deg: float,
        slope_max_deg: float,
        step_m: float,
        res_m: float,
        height_source_col_clean: str,
        synthetic_dsm_name: str,
    ) -> Dict[str, Any]:
        if not session_ctx.owner_user:
            raise RuntimeError("Owner user is required")

        dsm_job_params = self._build_dsm_job_parameters(
            session_ctx=session_ctx,
            import_ctx=import_ctx,
            execution_plan=execution_plan,
            ring_rasters=ring_rasters,
            slope_min_deg=slope_min_deg,
            slope_max_deg=slope_max_deg,
            step_m=step_m,
            res_m=res_m,
            synthetic_dsm_name=synthetic_dsm_name,
        )
        if validated["has_height_col"]:
            dsm_job_params["height_source_col"] = height_source_col_clean

        self.repository.insert_job_row(
            db=db,
            user_id=session_ctx.user_id,
            job_type="synthetic_dsm",
            status="finished",
            parameters=dsm_job_params,
        )

        _VALKEY_CACHE.set_dsm_context_for_session(
            user_id=session_ctx.user_id,
            session_id=session_ctx.session_id,
            location=import_ctx.location,
            mapset=import_ctx.mapset,
            dsm_raster=synthetic_dsm_name,
            dsm_type="synthetic",
        )

        return dsm_job_params

    def _build_dsm_job_parameters(
        self,
        *,
        session_ctx: SyntheticDSMSessionContext,
        import_ctx: SyntheticDSMImportContext,
        execution_plan: SyntheticDSMExecutionPlan,
        ring_rasters: List[str],
        slope_min_deg: float,
        slope_max_deg: float,
        step_m: float,
        res_m: float,
        synthetic_dsm_name: str,
    ) -> Dict[str, Any]:
        return {
            "location": import_ctx.location,
            "mapset": import_ctx.mapset,
            "owner_user": session_ctx.owner_user,
            "session_id": session_ctx.session_id,
            "buildings_vector": import_ctx.vector_name,
            "attrs_vector": execution_plan.attrs_map,
            "height_source_mode": execution_plan.height_source_mode,
            "slope_min_deg": slope_min_deg,
            "slope_max_deg": slope_max_deg,
            "step_m": step_m,
            "res_m": res_m,
            "epsg": import_ctx.epsg,
            "dsm_raster": synthetic_dsm_name,
            "dsm_type": "synthetic",
            "source_dsm_raster": import_ctx.dsm_rast_name,
            "source_dtm_raster": import_ctx.dtm_rast_name,
            "buffer_rasters": ring_rasters,
            "result_manifest": _RESULT_MANIFEST.unique_manifest(
                [
                    _RESULT_MANIFEST.result_entry(
                        result_type="raster",
                        result_format="grass_raster",
                        path=_RESULT_MANIFEST.grass_raster_uri(
                            location=import_ctx.location,
                            mapset=import_ctx.mapset,
                            name=synthetic_dsm_name,
                        ),
                    )
                ]
            ),
        }

    def _build_response(
        self,
        *,
        session_ctx: SyntheticDSMSessionContext,
        import_ctx: SyntheticDSMImportContext,
        execution_plan: SyntheticDSMExecutionPlan,
        ring_rasters: List[str],
        dsm_job_params: Dict[str, Any],
        validated: Dict[str, Any],
        slope_min_deg: float,
        slope_max_deg: float,
        step_m: float,
        res_m: float,
        height_source_col_clean: str,
        synthetic_dsm_name: str,
    ) -> Dict[str, Any]:
        response: Dict[str, Any] = {
            "status": "finished",
            "message": "Upload, import and synthetic DSM completed successfully.",
            "location": import_ctx.location,
            "mapset": import_ctx.mapset,
            "session_id": session_ctx.session_id,
            "buildings_vector": import_ctx.vector_name,
            "attrs_vector": execution_plan.attrs_map,
            "height_source_mode": dsm_job_params.get("height_source_mode"),
            "slope_min_deg": slope_min_deg,
            "slope_max_deg": slope_max_deg,
            "step_m": step_m,
            "res_m": res_m,
            "buffer_rasters": ring_rasters,
            "dsm_raster": synthetic_dsm_name,
            "dsm_type": "synthetic",
            "source_dsm_raster": import_ctx.dsm_rast_name,
            "source_dtm_raster": import_ctx.dtm_rast_name,
            "upload_import": {
                "epsg": import_ctx.epsg,
                "warnings": import_ctx.warnings,
            },
            "result_manifest": dsm_job_params.get("result_manifest", []),
        }
        if validated["has_height_col"]:
            response["height_source_col"] = height_source_col_clean
        return response
