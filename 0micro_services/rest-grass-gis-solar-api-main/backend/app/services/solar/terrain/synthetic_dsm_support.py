from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from backend.app.calculations.spatial import (
    compute_buffer_distance_for_angular_crs,
    compute_effective_resolution,
    compute_max_distance_m,
    compute_mean_latitude,
    compute_progressive_buffer_steps,
    is_angular_crs_projection,
)
from backend.app.config import settings
from backend.app.core.actinia_workspace import ActiniaWorkspace
from backend.app.utils.geodata import sanitize_grass_name

_WORKSPACE = ActiniaWorkspace()


@dataclass(frozen=True)
class BuildingAttrsRunnerPlan:
    """
    Execution plan for enriching a building footprint vector with height/slope attributes
    and rasterizing the resulting height column.

    Attributes:
        src_map: Sanitized input vector name.
        out_map: Output vector name used downstream.
        out_raster: Height raster name derived from out_map (out_map + "_rast").
        steps: Ordered GRASS runner commands; each item is suitable for grass_exec(args=item, ...).
    """

    src_map: str
    out_map: str
    out_raster: str
    steps: List[List[str]]


@dataclass(frozen=True)
class HeightFromDsmRunnerPlan:
    """
    Execution plan for deriving building heights from DSM/DTM (nDSM-based).

    Attributes:
        buildings_vec: Sanitized building vector name (output is written in-place).
        height_raster: Height raster name derived from buildings_vec (buildings_vec + "_rast").
        steps: Ordered GRASS runner commands; each item is suitable for grass_exec(args=item, ...).
    """

    buildings_vec: str
    height_raster: str
    steps: List[List[str]]


@dataclass(frozen=True)
class BufferIterationRunnerPlan:
    """
    Execution plan for one buffer ring iteration.

    The caller is responsible for executing steps in order and applying guards:
      - After creating buf_k, run v.info -t on buf_k and src_map.
      - Only if both have areas > 0, execute guarded_steps.

    Attributes:
        ring_label: Distance label used in map naming (string with '.' replaced by '_').
        buf_k: Name of the current buffer ring vector map.
        out_layer: Name of the final ring layer (vector).
        out_raster: Name of the rasterized ring height layer.
        base_steps: Steps to run unconditionally (up to topology checks).
        guarded_steps: Steps to run only if both buffer and source have areas.
    """

    ring_label: str
    buf_k: str
    out_layer: str
    out_raster: str
    base_steps: List[List[str]]
    guarded_steps: List[List[str]]


@dataclass(frozen=True)
class SyntheticDSMSessionContext:
    user_id: int
    session_id: int
    mapset_name: str
    actinia_owner: Optional[str]
    location_user_tag: Optional[str]
    owner_user: Optional[str]
    fs_owner: Optional[str]
    runner_owner: Optional[str]


@dataclass(frozen=True)
class SyntheticDSMImportContext:
    location: str
    mapset: str
    imports: List[Dict[str, Any]]
    vector_name: str
    dsm_rast_name: Optional[str]
    dtm_rast_name: Optional[str]
    epsg: Optional[int]
    warnings: List[str]


@dataclass(frozen=True)
class SyntheticDSMPreflightContext:
    north: float
    south: float
    east: float
    west: float
    mean_lat: float
    is_degree: bool
    region_nsres: float
    region_ewres: float
    step_m_const_degree: float
    max_distance_m: float
    max_loops: int


class SyntheticDSMResolver:
    """Resolve runtime context for the synthetic DSM pipeline."""

    def resolve_session_context(
        self,
        *,
        user_id: int,
        session_id: int,
        mapset_name: str,
        actinia_owner: Optional[str],
        location_user_tag: Optional[str],
    ) -> SyntheticDSMSessionContext:
        owner_user: Optional[str] = None
        fs_owner: Optional[str] = None
        runner_owner: Optional[str] = None

        if actinia_owner:
            owner_user = sanitize_grass_name(actinia_owner.replace("-", "_"))
            fs_owner = _WORKSPACE.fs_owner_safe(owner_user)
            runner_owner = owner_user

        return SyntheticDSMSessionContext(
            user_id=user_id,
            session_id=session_id,
            mapset_name=mapset_name,
            actinia_owner=actinia_owner,
            location_user_tag=location_user_tag,
            owner_user=owner_user,
            fs_owner=fs_owner,
            runner_owner=runner_owner,
        )

    def resolve_storage_paths(self) -> Tuple[str, str]:
        storage_root = settings.FILE_STORAGE_ROOT
        tmp_root = settings.WORKSPACE_TMP_HOST_ROOT
        if not tmp_root:
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "missing_workspace_tmp",
                    "message": "WORKSPACE_TMP_HOST_ROOT is required",
                },
            )
        return storage_root, tmp_root

    def resolve_mapset_location(
        self,
        *,
        actinia_owner: str,
        location_user_tag: Optional[str],
        use_epsg: int,
        mapset_name: str,
    ) -> Tuple[str, str, str, str]:
        owner_user = sanitize_grass_name(actinia_owner.replace("-", "_"))
        user_tag = sanitize_grass_name((location_user_tag or owner_user).replace("-", "_"))
        location = f"{user_tag}_epsg{use_epsg}"
        mapset = mapset_name
        return owner_user, user_tag, location, mapset

    def resolve_import_context(self, *, vec_res: Dict[str, Any]) -> SyntheticDSMImportContext:
        location = vec_res["location"]
        mapset = vec_res["mapset"]
        imports = vec_res.get("imports") or []

        vector_name = self._resolve_vector_name_from_imports(imports=imports)
        dsm_rast_name, dtm_rast_name = self._resolve_raster_names_from_imports(imports=imports)

        return SyntheticDSMImportContext(
            location=location,
            mapset=mapset,
            imports=imports,
            vector_name=vector_name,
            dsm_rast_name=dsm_rast_name,
            dtm_rast_name=dtm_rast_name,
            epsg=vec_res.get("epsg"),
            warnings=list(vec_res.get("warnings", [])),
        )

    def resolve_preflight_context(
        self,
        *,
        proj_out: str,
        info_g_out: str,
        reg_g_out: str,
        step_m: float,
        res_m: float,
    ) -> SyntheticDSMPreflightContext:
        north, south, east, west = self._resolve_bbox_values(
            info_g_out=info_g_out,
            reg_g_out=reg_g_out,
        )

        mean_lat = compute_mean_latitude(north=north, south=south)
        is_degree = self._is_degree_projection(proj_out=proj_out)
        region_nsres, region_ewres = self._resolve_region_resolution(
            is_degree=is_degree,
            mean_lat=mean_lat,
            res_m=res_m,
        )
        step_m_const_degree = self._resolve_step_m_const_degree(
            is_degree=is_degree,
            mean_lat=mean_lat,
            step_m=step_m,
        )
        max_distance_m = self._resolve_max_distance_m(
            is_degree=is_degree,
            mean_lat=mean_lat,
            north=north,
            south=south,
            east=east,
            west=west,
        )
        max_loops = compute_progressive_buffer_steps(max_distance_m=max_distance_m, step_m=step_m)

        return SyntheticDSMPreflightContext(
            north=north,
            south=south,
            east=east,
            west=west,
            mean_lat=mean_lat,
            is_degree=is_degree,
            region_nsres=region_nsres,
            region_ewres=region_ewres,
            step_m_const_degree=step_m_const_degree,
            max_distance_m=max_distance_m,
            max_loops=max_loops,
        )

    def resolve_output_names(self) -> Dict[str, str]:
        return {
            "out_layer_prefix": "buffer",
            "synthetic_dsm_name": "synthetic_DSM",
        }

    def _resolve_vector_name_from_imports(self, *, imports: List[Dict[str, Any]]) -> str:
        vector_name = "building_input"
        for imp in imports:
            if isinstance(imp, dict) and imp.get("module") == "v.import":
                out_name = imp.get("output")
                if out_name:
                    vector_name = out_name
                    break
        return vector_name

    def _resolve_raster_names_from_imports(self, *, imports: List[Dict[str, Any]]) -> Tuple[Optional[str], Optional[str]]:
        dsm_rast_name: Optional[str] = None
        dtm_rast_name: Optional[str] = None
        for imp in imports:
            if isinstance(imp, dict) and imp.get("module") == "r.in.gdal":
                if dsm_rast_name is None:
                    dsm_rast_name = imp.get("output")
                elif dtm_rast_name is None:
                    dtm_rast_name = imp.get("output")
        return dsm_rast_name, dtm_rast_name

    def _resolve_bbox_values(self, *, info_g_out: str, reg_g_out: str) -> Tuple[float, float, float, float]:
        info_vals = self._parse_kv_lines(info_g_out or "")
        reg_vals = self._parse_kv_lines(reg_g_out or "")

        if all(k in info_vals for k in ("north", "south", "east", "west")):
            vals = info_vals
        elif all(k in reg_vals for k in ("north", "south", "east", "west")):
            vals = reg_vals
        else:
            raise RuntimeError(
                "Cannot parse bbox from v.info or g.region outputs. "
                f"info_g_out={info_g_out!r} reg_g_out={reg_g_out!r}"
            )

        try:
            north = float(vals["north"])
            south = float(vals["south"])
            east = float(vals["east"])
            west = float(vals["west"])
        except Exception as ex:
            raise RuntimeError(f"Cannot parse bbox numeric values from {vals!r}") from ex

        return north, south, east, west

    @staticmethod
    def _parse_kv_lines(txt: str) -> Dict[str, str]:
        """Parse `key=value` lines into a lowercase-key dictionary."""
        out: Dict[str, str] = {}
        for line in (txt or "").splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            out[(key or "").strip().lower()] = (value or "").strip()
        return out

    def _is_degree_projection(self, *, proj_out: str) -> bool:
        return is_angular_crs_projection(proj_out)

    def _resolve_region_resolution(self, *, is_degree: bool, mean_lat: float, res_m: float) -> Tuple[float, float]:
        return compute_effective_resolution(
            res_m=res_m,
            mean_lat=mean_lat,
            is_angular_crs=is_degree,
        )

    def _resolve_step_m_const_degree(self, *, is_degree: bool, mean_lat: float, step_m: float) -> float:
        return compute_buffer_distance_for_angular_crs(
            step_m=step_m,
            mean_lat=mean_lat,
            is_angular_crs=is_degree,
        )

    def _resolve_max_distance_m(
        self,
        *,
        is_degree: bool,
        mean_lat: float,
        north: float,
        south: float,
        east: float,
        west: float,
    ) -> float:
        return compute_max_distance_m(
            north=north,
            south=south,
            east=east,
            west=west,
            mean_lat=mean_lat,
            is_angular_crs=is_degree,
        )


class SyntheticDSMPlanBuilder:
    """Build process-chain runner plans for synthetic DSM steps."""

    def build_building_attrs_plan(
        self,
        *,
        mapset: str,
        map_name: str,
        height_source_col: str,
        dst_height_col: str = "building_height",
        dst_slope_col: str = "slope",
        slope_min_deg: float = 0.0,
        slope_max_deg: float = 10.0,
        preserve_src: bool = False,
        out_map_name: Optional[str] = None,
        res_m: float = 0.5,
        region_nsres: Optional[float] = None,
        region_ewres: Optional[float] = None,
    ) -> BuildingAttrsRunnerPlan:
        _ = res_m
        self._validate_slope_bounds(slope_min_deg=slope_min_deg, slope_max_deg=slope_max_deg)

        src = sanitize_grass_name(map_name)
        out_map = (
            sanitize_grass_name(out_map_name)
            if out_map_name is not None
            else f"{src}_attrs"
        )
        out_raster = f"{out_map}_rast"
        tmp_keep = f"{out_map}_nn"

        steps: List[List[str]] = []

        steps.append(["g.mapset", f"mapset={mapset}"])

        steps.append(["g.list", "-f", "type=vector", f"pattern={src}"])
        steps.append(["g.list", "-f", "type=vector", f"pattern={out_map}"])

        if preserve_src:
            steps.append(["g.copy", f"vector={src},{out_map}"])
        else:
            steps.append(["g.rename", f"vector={src},{out_map}"])

        steps.append(["v.info", "-c", f"map={out_map}"])

        steps.append(
            ["v.db.addcolumn", f"map={out_map}", f"columns={dst_height_col} DOUBLE PRECISION"]
        )
        steps.append(
            ["v.db.addcolumn", f"map={out_map}", f"columns={dst_slope_col} DOUBLE PRECISION"]
        )

        where_src_height = (
            f'"{height_source_col}" IS NOT NULL AND '
            f'length(trim(CAST("{height_source_col}" AS TEXT))) > 0'
        )
        steps.append(
            [
                "v.db.update",
                f"map={out_map}",
                f"column={dst_height_col}",
                f'qcolumn=CAST("{height_source_col}" AS DOUBLE)',
                f"where={where_src_height}",
            ]
        )

        steps.append(
            [
                "v.extract",
                f"input={out_map}",
                f"output={tmp_keep}",
                f"where={dst_height_col} IS NOT NULL",
            ]
        )

        steps.append(["g.remove", "-f", "type=vector", f"name={out_map}"])
        steps.append(["g.rename", f"vector={tmp_keep},{out_map}"])

        slope_expr = self._build_random_slope_expr(min_deg=slope_min_deg, max_deg=slope_max_deg)
        steps.append(
            [
                "v.db.update",
                f"map={out_map}",
                f"column={dst_slope_col}",
                f"qcolumn={slope_expr}",
            ]
        )

        steps.append(
            self._build_vector_region_step(
                vector_map=out_map,
                region_nsres=region_nsres,
                region_ewres=region_ewres,
            )
        )

        steps.append(
            [
                "v.to.rast",
                f"input={out_map}",
                f"output={out_raster}",
                "use=attr",
                f"attribute_column={dst_height_col}",
            ]
        )

        return BuildingAttrsRunnerPlan(
            src_map=src,
            out_map=out_map,
            out_raster=out_raster,
            steps=steps,
        )

    def build_height_from_dsm_plan(
        self,
        *,
        mapset: str,
        buildings_vec: str,
        dsm5m_map: str,
        dtm5m_map: str,
        dst_height_col: str = "building_height",
        dst_slope_col: str = "slope",
        slope_min_deg: float = 0.0,
        slope_max_deg: float = 10.0,
        stat_method: str = "average",
        res_m: float = 5.0,
        region_nsres: Optional[float] = None,
        region_ewres: Optional[float] = None,
    ) -> HeightFromDsmRunnerPlan:
        _ = res_m
        self._validate_slope_bounds(slope_min_deg=slope_min_deg, slope_max_deg=slope_max_deg)

        bvec = sanitize_grass_name(buildings_vec)
        prefix = "ndsm"
        tmp_valid = f"{bvec}_valid"
        height_raster = f"{bvec}_rast"

        ndsm_name = "nDSM"
        dtm_on_dsm = "DTM_on_DSM"

        steps: List[List[str]] = []

        steps.append(["g.mapset", f"mapset={mapset}"])
        steps.append(["r.info", "-g", f"map={dsm5m_map}"])

        steps.append(["v.info", "-c", f"map={bvec}"])
        steps.append(
            ["v.db.addcolumn", f"map={bvec}", f"columns={dst_height_col} DOUBLE PRECISION"]
        )
        steps.append(
            ["v.db.addcolumn", f"map={bvec}", f"columns={dst_slope_col} DOUBLE PRECISION"]
        )

        steps.append(
            self._build_region_alignment_step(
                dsm5m_map=dsm5m_map,
                dtm5m_map=dtm5m_map,
                region_nsres=region_nsres,
                region_ewres=region_ewres,
            )
        )

        steps.append(
            [
                "r.resamp.interp",
                f"input={dtm5m_map}",
                f"output={dtm_on_dsm}",
                "method=bilinear",
            ]
        )

        expr = (
            f"{ndsm_name} = if(({dsm5m_map} - {dtm_on_dsm}) > 0, "
            f"({dsm5m_map} - {dtm_on_dsm}), null())"
        )
        steps.append(["r.mapcalc", f"expression={expr}"])

        steps.append(
            [
                "v.rast.stats",
                "-c",
                f"map={bvec}",
                f"raster={ndsm_name}",
                f"column_prefix={prefix}",
                f"method={stat_method}",
            ]
        )

        steps.append(
            ["v.db.update", f"map={bvec}", f"column={dst_height_col}", f"qcolumn={prefix}_average"]
        )

        steps.append(
            [
                "v.extract",
                f"input={bvec}",
                f"output={tmp_valid}",
                f"where={dst_height_col} IS NOT NULL AND {dst_height_col} > 0",
            ]
        )
        steps.append(["g.remove", "-f", "type=vector", f"name={bvec}"])
        steps.append(["g.rename", f"vector={tmp_valid},{bvec}"])

        slope_expr = self._build_random_slope_expr(min_deg=slope_min_deg, max_deg=slope_max_deg)
        steps.append(["v.db.update", f"map={bvec}", f"column={dst_slope_col}", f"qcolumn={slope_expr}"])

        steps.append(
            self._build_vector_region_step(
                vector_map=bvec,
                region_nsres=region_nsres,
                region_ewres=region_ewres,
            )
        )

        steps.append(
            [
                "v.to.rast",
                f"input={bvec}",
                f"output={height_raster}",
                "use=attr",
                f"attribute_column={dst_height_col}",
            ]
        )

        return HeightFromDsmRunnerPlan(
            buildings_vec=bvec,
            height_raster=height_raster,
            steps=steps,
        )

    def build_buffer_iteration_plan(
        self,
        *,
        mapset: str,
        src_map: str,
        tmp_prefix: str,
        ring_idx: int,
        step_m_const: float,
        step_m_const_degree: float,
        out_layer_prefix: str,
        region_nsres: Optional[float] = None,
        region_ewres: Optional[float] = None,
    ) -> BufferIterationRunnerPlan:
        src_map_clean = sanitize_grass_name(src_map)
        out_prefix_clean = sanitize_grass_name(out_layer_prefix)

        is_degree = abs(float(step_m_const_degree)) > 1e-12
        d_each = float(step_m_const_degree) if is_degree else float(step_m_const)

        lab = self._format_ring_label(ring_idx=ring_idx, step_m_const=step_m_const)
        prev_lab = (
            self._format_ring_label(ring_idx=ring_idx - 1, step_m_const=step_m_const)
            if ring_idx > 1
            else None
        )

        buf_k = f"buf_{lab}"
        buf_km1 = f"buf_{prev_lab}" if prev_lab else None
        ring_attr = f"{tmp_prefix}_{lab}_attr_tmp"
        out_layer = f"{out_prefix_clean}_{lab}_m"
        out_rast = f"{out_layer}_rast"

        base_steps: List[List[str]] = []
        guarded_steps: List[List[str]] = []

        base_steps.append(["g.mapset", f"mapset={mapset}"])

        if ring_idx == 1:
            base_steps.append(
                [
                    "v.buffer",
                    "-t",
                    f"input={src_map_clean}",
                    f"output={buf_k}",
                    f"distance={-abs(d_each)}",
                    "type=area",
                ]
            )
        else:
            if not buf_km1:
                raise ValueError("Invalid ring iteration: missing previous buffer label")
            base_steps.append(
                [
                    "v.buffer",
                    "-t",
                    f"input={buf_km1}",
                    f"output={buf_k}",
                    f"distance={-abs(d_each)}",
                    "type=area",
                ]
            )

        base_steps.append(["v.info", "-t", f"map={buf_k}"])
        base_steps.append(["v.info", "-t", f"map={src_map_clean}"])

        guarded_steps.append(
            [
                "v.overlay",
                f"ainput={buf_k}",
                f"binput={src_map_clean}",
                "operator=and",
                "atype=area",
                "btype=area",
                f"output={ring_attr}",
            ]
        )

        guarded_steps.append(["v.info", "-c", f"map={ring_attr}"])

        guarded_steps.append(["v.db.addcolumn", f"map={ring_attr}", "columns=slope DOUBLE PRECISION"])
        guarded_steps.append(["v.db.addcolumn", f"map={ring_attr}", "columns=building_height DOUBLE PRECISION"])

        guarded_steps.append(["v.db.update", f"map={ring_attr}", "column=slope", "qcolumn=b_slope"])
        guarded_steps.append(
            ["v.db.update", f"map={ring_attr}", "column=building_height", "qcolumn=b_building_height"]
        )

        guarded_steps.append(["v.db.dropcolumn", f"map={ring_attr}", "columns=b_slope"])
        guarded_steps.append(["v.db.dropcolumn", f"map={ring_attr}", "columns=b_building_height"])

        guarded_steps.append(
            [
                "v.db.addcolumn",
                f"map={ring_attr}",
                (
                    "columns=ring_index INTEGER, "
                    "buffer_distance_m DOUBLE PRECISION, "
                    "buffer_distance_degree DOUBLE PRECISION, "
                    "buffer_height DOUBLE PRECISION"
                ),
            ]
        )

        guarded_steps.append(["v.db.update", f"map={ring_attr}", "column=ring_index", f"value={int(ring_idx)}"])
        guarded_steps.append(
            [
                "v.db.update",
                f"map={ring_attr}",
                "column=buffer_distance_m",
                f"value={float(step_m_const)}",
            ]
        )

        if is_degree:
            guarded_steps.append(
                [
                    "v.db.update",
                    f"map={ring_attr}",
                    "column=buffer_distance_degree",
                    f"value={float(step_m_const_degree)}",
                ]
            )
        else:
            guarded_steps.append(
                [
                    "v.db.update",
                    f"map={ring_attr}",
                    "column=buffer_distance_degree",
                    "value=NULL",
                ]
            )

        tan_approx = self._build_tan_approx_expr(column_name="slope")
        guarded_steps.append(
            [
                "v.db.update",
                f"map={ring_attr}",
                "column=buffer_height",
                f"value=(buffer_distance_m * {tan_approx})",
            ]
        )

        guarded_steps.append(
            self._build_vector_region_step(
                vector_map=ring_attr,
                region_nsres=region_nsres,
                region_ewres=region_ewres,
            )
        )

        guarded_steps.append(
            [
                "v.to.rast",
                f"input={ring_attr}",
                f"output={out_rast}",
                "use=attr",
                "attribute_column=buffer_height",
            ]
        )

        guarded_steps.append(["g.remove", "-f", "type=vector", f"name={buf_k}"])
        guarded_steps.append(["g.rename", f"vector={ring_attr},{buf_k}"])

        return BufferIterationRunnerPlan(
            ring_label=lab,
            buf_k=buf_k,
            out_layer=out_layer,
            out_raster=out_rast,
            base_steps=base_steps,
            guarded_steps=guarded_steps,
        )

    def _validate_slope_bounds(self, *, slope_min_deg: float, slope_max_deg: float) -> None:
        if not (0.0 <= slope_min_deg < slope_max_deg <= 90.0):
            raise ValueError("Invalid slope bounds")

    @staticmethod
    def _build_region_alignment_step(
        *,
        dsm5m_map: str,
        dtm5m_map: str,
        region_nsres: Optional[float],
        region_ewres: Optional[float],
    ) -> List[str]:
        if (region_nsres is not None) and (region_ewres is not None):
            return [
                "g.region",
                f"raster={dsm5m_map},{dtm5m_map}",
                f"align={dsm5m_map}",
                f"nsres={region_nsres}",
                f"ewres={region_ewres}",
            ]
        return [
            "g.region",
            f"raster={dsm5m_map},{dtm5m_map}",
            f"align={dsm5m_map}",
        ]

    @staticmethod
    def _build_vector_region_step(
        *,
        vector_map: str,
        region_nsres: Optional[float],
        region_ewres: Optional[float],
    ) -> List[str]:
        if (region_nsres is not None) and (region_ewres is not None):
            return [
                "g.region",
                "-a",
                f"vector={vector_map}",
                f"nsres={region_nsres}",
                f"ewres={region_ewres}",
            ]
        return [
            "g.region",
            "-a",
            f"vector={vector_map}",
        ]

    @staticmethod
    def _format_ring_label(*, ring_idx: int, step_m_const: float) -> str:
        return f"{ring_idx * float(step_m_const):g}".replace(".", "_")

    @staticmethod
    def _build_tan_approx_expr(*, column_name: str) -> str:
        deg2rad = "0.017453292519943295"
        return (
            f"( ({column_name}*{deg2rad}) * (1 + (({column_name}*{deg2rad})*({column_name}*{deg2rad})) * "
            f"(1.0/3.0 + (({column_name}*{deg2rad})*({column_name}*{deg2rad})) * "
            f"(2.0/15.0 + (({column_name}*{deg2rad})*({column_name}*{deg2rad})) * (17.0/315.0)))) )"
        )

    def _build_random_slope_expr(self, *, min_deg: float, max_deg: float) -> str:
        """Build SQL expression for random slope values in [min_deg, max_deg]."""
        self._validate_slope_bounds(slope_min_deg=min_deg, slope_max_deg=max_deg)

        expr = (
            f"{min_deg} + "
            f"((ABS(RANDOM()) % 1000000) / 1000000.0) * ({max_deg - min_deg})"
        )

        return f"ROUND(({expr}), 3)"
