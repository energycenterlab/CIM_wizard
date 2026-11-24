from __future__ import annotations

import logging
import os
import shlex
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.config import settings
from backend.app.db.repositories.parquet_suitable_areas import SuitableAreasParquetRepository
from backend.app.utils.geodata import sanitize_grass_name
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()

# Roof types of computed suitable areas. Pitched cells keep their value v (the footprint's
# building_id, or 1 without footprints); flat cells get -v - 1. The sign keeps the two types
# apart in r.to.vect (adjacent pitched and flat cells of one building form separate areas)
# and both building_id and roof type can be read back from the area's value.
ROOF_TYPE_PITCHED = "pitched"
ROOF_TYPE_FLAT = "flat"
# Flat roofs carry panels on tilted racks facing south, so their measured (undefined) aspect
# is replaced by south in GRASS convention (counterclockwise from east).
FLAT_ROOF_ASPECT_GRASS = 270.0
BUILDING_ID_FROM_VALUE_SQL = "CASE WHEN value < 0 THEN -value - 1 ELSE value END"


class SuitableAreasParquetResolver:
    """Resolver for upstream/session context in suitable-areas parquet workflow."""

    def __init__(
        self,
        *,
        repository: Optional[SuitableAreasParquetRepository] = None,
    ) -> None:
        self.repository = repository

    def resolve_slope_aspect_context_for_session(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str, str]:
        """
        Returns:
            (location, mapset, input_dsm_raster, smoothed_dsm, slope_raster_name, aspect_raster_name)
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            smoothed_c = (cached.get("smoothed_dsm") or "").strip()
            slope_c = (cached.get("slope_raster") or "").strip()
            aspect_c = (cached.get("aspect_raster") or "").strip()
            if location_c and mapset_c == target_mapset and smoothed_c and slope_c and aspect_c:
                input_dsm_c = ""
                dsm_cached = _VALKEY_CACHE.get_dsm_context_for_session(user_id=user_id, session_id=session_id)
                if isinstance(dsm_cached, dict) and (dsm_cached.get("mapset") or "").strip() == target_mapset:
                    input_dsm_c = (dsm_cached.get("dsm_raster") or "").strip()
                if not input_dsm_c:
                    input_dsm_c = smoothed_c
                logger.info(
                    "resolved slope/aspect context from Valkey (user_id=%s session_id=%s mapset=%s location=%s input_dsm=%s smoothed=%s slope=%s aspect=%s)",
                    user_id,
                    session_id,
                    target_mapset,
                    location_c,
                    input_dsm_c,
                    smoothed_c,
                    slope_c,
                    aspect_c,
                )
                return location_c, target_mapset, input_dsm_c, smoothed_c, slope_c, aspect_c

        repository = self._repository_for_db(db)
        jobs = repository.get_jobs_for_user_and_type(
            user_id=user_id,
            job_type="dsm_smooth_slope_aspect",
            descending=True,
        )

        for job in jobs:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            location = params.get("location")
            slope_raster = params.get("slope_raster")
            aspect_raster = params.get("aspect_raster")

            smoothed = (
                params.get("smoothed_dsm")
                or params.get("smoothed_DSM")
                or params.get("final_smoothed_name")
                or "smoothed_DSM"
            )
            input_dsm = (
                params.get("input_dsm_raster")
                or params.get("dsm_raster")
                or smoothed
            )

            if not location or not slope_raster or not aspect_raster:
                logger.warning(
                    "job_id=%s has incomplete slope/aspect context "
                    "(location=%r, slope=%r, aspect=%r, input_dsm=%r, smoothed=%r) -> skipping",
                    job.id,
                    location,
                    slope_raster,
                    aspect_raster,
                    input_dsm,
                    smoothed,
                )
                continue

            logger.info(
                "resolved slope/aspect context from job_id=%s "
                "(location=%s, mapset=%s, input_dsm=%s, smoothed=%s, slope=%s, aspect=%s)",
                job.id,
                location,
                target_mapset,
                input_dsm,
                smoothed,
                slope_raster,
                aspect_raster,
            )

            _VALKEY_CACHE.set_slope_aspect_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=location,
                mapset=target_mapset,
                smoothed_dsm=smoothed,
                slope_raster=slope_raster,
                aspect_raster=aspect_raster,
            )
            return location, target_mapset, str(input_dsm), smoothed, slope_raster, aspect_raster

        raise HTTPException(
            status_code=400,
            detail={
                "error": "slope_aspect_context_not_found",
                "message": (
                    "No slope/aspect context found for this session. "
                    "Run DSM smoothing + slope/aspect first."
                ),
            },
        )

    def resolve_buildings_vector_for_session(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        location: str,
        fs_owner: str,
    ) -> str:
        """
        Resolve building footprints vector name for this session.

        Robust rule (per project decision):
          - Consider ALL upload/import jobs (job_type='upload_import_vector') in this session mapset.
          - From those, extract v.import outputs that exist in the mapset AND are polygons (areas > 0).
          - Choose the OLDEST polygon import (smallest job_id) as footprints.

        Why:
          - In System 2.2 the user may upload suitable polygons (also via v.import) which would be NEWER.
          - User may consider all polygons as "suitable", so we avoid semantic heuristics.
        """
        target_mapset = f"session_{session_id}"
        repository = self._repository_for_db(db)

        existing = self._list_vectors_in_mapset(location=location, mapset=target_mapset, owner=fs_owner)
        polygon_cache: Dict[str, bool] = {}

        def _is_polygon_cached(name: str) -> bool:
            if name not in polygon_cache:
                polygon_cache[name] = self._vector_is_polygon(
                    location=location,
                    mapset=target_mapset,
                    owner=fs_owner,
                    vector_name=name,
                )
            return polygon_cache[name]

        jobs2 = repository.get_jobs_for_user_and_type(
            user_id=user_id,
            job_type="upload_import_real_dsm",
            descending=True,
        )
        for job in jobs2:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            base = (params.get("buildings_vector") or "").strip()
            if not base:
                continue

            candidates: List[str] = []
            if base.endswith("_input"):
                candidates.append(base.replace("_input", "_input_attrs"))
            candidates.append(f"{base}_attrs")
            candidates.append(base)

            seen_local: set[str] = set()
            for name in candidates:
                if not name or name in seen_local:
                    continue
                seen_local.add(name)
                if name not in existing:
                    continue
                if _is_polygon_cached(name):
                    logger.info(
                        "Resolved BUILDINGS footprints vector=%s from upload_import_real_dsm job_id=%s "
                        "(location=%s mapset=%s)",
                        name,
                        job.id,
                        location,
                        target_mapset,
                    )
                    return name

        jobs = repository.get_jobs_for_user_and_types(
            user_id=user_id,
            job_types=["upload_import_vector", "upload_import_vector_dsm_dtm"],
            descending=False,
        )

        seen: set[str] = set()

        for job in jobs:
            if not self._is_successful_job_status(job.status):
                continue
            params: Dict[str, Any] = job.parameters or {}
            if params.get("mapset") != target_mapset:
                continue

            imports = params.get("imports_summary") or params.get("imports") or []
            if not isinstance(imports, list):
                logger.warning("job_id=%s imports is not a list", job.id)
                continue

            for imp in imports:
                if not isinstance(imp, dict):
                    continue
                if (imp.get("module") or "").strip() != "v.import":
                    continue

                base = (imp.get("output") or "").strip()
                if not base:
                    continue

                candidates: List[str] = []
                if base.endswith("_input"):
                    candidates.append(base.replace("_input", "_input_attrs"))
                candidates.append(f"{base}_attrs")
                candidates.append(base)

                for name in candidates:
                    if name in seen:
                        continue
                    seen.add(name)

                    if name not in existing:
                        continue

                    if _is_polygon_cached(name):
                        logger.info(
                            "Resolved BUILDINGS footprints vector=%s from oldest polygon import job_id=%s "
                            "(location=%s mapset=%s)",
                            name,
                            job.id,
                            location,
                            target_mapset,
                        )
                        return name

        sample = sorted(list(existing))[:30]
        raise HTTPException(
            status_code=400,
            detail={
                "error": "buildings_vector_not_found",
                "message": "No polygon vector found from upload/import history for this session. Ensure System 1 or System 2 ran and imported building footprints.",
                "location": location,
                "mapset": target_mapset,
                "vectors_sample": sample,
            },
        )

    def _repository_for_db(self, db: Session) -> SuitableAreasParquetRepository:
        if self.repository is None:
            self.repository = SuitableAreasParquetRepository(db)
        else:
            self.repository.bind(db)
        return self.repository

    @staticmethod
    def _is_successful_job_status(status: Any) -> bool:
        s = str(status or "").strip().lower()
        return s in {"success", "finished"}

    @staticmethod
    def _stdout_to_text(out: Any) -> str:
        if out is None:
            return ""
        if hasattr(out, "stdout"):
            out = getattr(out, "stdout", "")
        if out is None:
            return ""
        if isinstance(out, bytes):
            return out.decode("utf-8", errors="replace")
        return str(out)

    def _list_vectors_in_mapset(self, *, location: str, mapset: str, owner: str) -> Set[str]:
        cp = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["g.list", "type=vector"],
            check=True,
        )
        out = self._stdout_to_text(cp)

        names: Set[str] = set()
        for line in out.splitlines():
            s = line.strip()
            if not s:
                continue
            for part in s.split():
                if part:
                    names.add(part)
                    names.add(part.split("@", 1)[0])

        logger.info(
            "Listed %s vector(s) in mapset (location=%s mapset=%s owner=%s): sample=%s",
            len(names),
            location,
            mapset,
            owner,
            sorted(list(names))[:5],
        )
        return names

    def _vector_is_polygon(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        vector_name: str,
    ) -> bool:
        try:
            cp = _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["v.info", "-t", f"map={vector_name}"],
                check=True,
            )
        except Exception as ex:
            logger.warning(
                "v.info -t failed for vector=%s (location=%s mapset=%s owner=%s): %s",
                vector_name,
                location,
                mapset,
                owner,
                ex,
            )
            return False

        out = self._stdout_to_text(cp)

        areas = 0
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("areas="):
                try:
                    areas = int(line.split("=", 1)[1].strip())
                except Exception:
                    areas = 0
                break

        return areas > 0


class SuitableAreasParquetRunner:
    """GRASS/container execution for suitable-areas parquet workflow."""

    def run_suitable_areas_vector_workflow(
        self,
        *,
        location: str,
        mapset: str,
        input_dsm_raster: str,
        slope_raster: str,
        aspect_raster: str,
        actinia_owner: Optional[str],
        uploaded_suitable_vector: Optional[str],
        roof_mask_raster: Optional[str],
        slope_min_deg: float,
        slope_max_deg: float,
        aspect_min_deg: float,
        aspect_max_deg: float,
        compute_cell_area_from_region: Callable[[str, str], Tuple[float, bool, Optional[float], float, float]],
        footprints_vector: Optional[str] = None,
        flat_slope_max_deg: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Build the suitable-areas vector and its slope/aspect/area attributes.

        Computed areas: a roof cell (``roof_mask_raster``) is suitable when it is
        pitched (slope and aspect within the given ranges) or, when
        ``flat_slope_max_deg`` is set, flat (slope below it, any aspect: panels on
        racks). Pitched wins where both apply. Each area gets ``roof_type``
        (``pitched``/``flat``); flat areas get aspect_mean = south.

        When ``footprints_vector`` is given (with an integer ``building_id`` column,
        see ``prepare_footprint_building_ids``), each suitable cell takes its
        footprint's building_id as raster value (flat cells: -building_id - 1), so
        ``r.to.vect`` cannot merge cells of neighbouring buildings, or the pitched
        and flat parts of one building, into one area. The returned
        ``building_id_assignment`` is then ``split_by_footprint`` and the area's
        building_id is decoded from its ``value``. Uploaded areas, or no footprints,
        fall back to ``centroid_lookup`` (building at each area's centroid).
        """
        if not actinia_owner:
            raise HTTPException(
                status_code=401,
                detail={"error": "owner_missing", "message": "actinia_owner is required"},
            )

        fs_owner = sanitize_grass_name(actinia_owner.replace("-", "_"))

        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["g.region", f"raster={input_dsm_raster}", f"align={input_dsm_raster}", "-a", "-p"],
            check=True,
        )

        building_id_assignment = "centroid_lookup"
        roof_type_from_value = False

        if uploaded_suitable_vector:
            suitable_vect = uploaded_suitable_vector

            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.rast.stats",
                    f"map={suitable_vect}",
                    f"raster={slope_raster}",
                    "column_prefix=slp",
                    "method=average,number",
                ],
                check=True,
            )
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.rast.stats",
                    f"map={suitable_vect}",
                    f"raster={aspect_raster}",
                    "column_prefix=asp",
                    "method=average",
                ],
                check=True,
            )
        else:
            suitable_vect = "suitable_areas"

            suitable_rast = f"{slope_raster}_{aspect_raster}_suitable"

            # Value written to suitable cells: the footprint's building_id when
            # footprints are known (same rasterization as roof_mask), else 1.
            suitable_value = "1"
            if footprints_vector:
                footprint_ids_rast = "suitable_footprint_building_ids"
                _ACTINIA_RUNNER.grass_exec(
                    location=location,
                    mapset=mapset,
                    owner=fs_owner,
                    args=[
                        "v.to.rast",
                        f"input={footprints_vector}",
                        f"output={footprint_ids_rast}",
                        "use=attr",
                        "attribute_column=building_id",
                    ],
                    overwrite=True,
                )
                suitable_value = footprint_ids_rast
                building_id_assignment = "split_by_footprint"
                if flat_slope_max_deg is not None:
                    self._require_non_negative_building_ids(
                        location=location, mapset=mapset, fs_owner=fs_owner, footprints_vector=footprints_vector
                    )

            # &&& / ||| treat null as false where the other operand decides (aspect can be
            # null on flat cells, which must not hide them from the flat rule).
            pitched = (
                f"({slope_raster} >= {float(slope_min_deg)} &&& {slope_raster} <= {float(slope_max_deg)} &&& "
                f"{aspect_raster} >= {float(aspect_min_deg)} &&& {aspect_raster} <= {float(aspect_max_deg)})"
            )
            if flat_slope_max_deg is not None:
                cell_rule = (
                    f"if({pitched}, {suitable_value}, "
                    f"if({slope_raster} < {float(flat_slope_max_deg)}, -({suitable_value}) - 1, null()))"
                )
            else:
                cell_rule = f"if({pitched}, {suitable_value}, null())"
            if roof_mask_raster:
                expr_suitable = f"{suitable_rast} = if({roof_mask_raster} == 1, {cell_rule}, null())"
            else:
                expr_suitable = f"{suitable_rast} = {cell_rule}"

            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=["r.mapcalc", f"expression={expr_suitable}"],
                overwrite=True,
            )
            roof_type_from_value = True

            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=["r.to.vect", f"input={suitable_rast}", f"output={suitable_vect}", "type=area"],
                overwrite=True,
            )

            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.rast.stats",
                    f"map={suitable_vect}",
                    f"raster={slope_raster}",
                    "column_prefix=slp",
                    "method=average,number",
                ],
            )
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.rast.stats",
                    f"map={suitable_vect}",
                    f"raster={aspect_raster}",
                    "column_prefix=asp",
                    "method=average",
                ],
            )

        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["g.region", f"raster={input_dsm_raster}", f"align={input_dsm_raster}", "-a"],
            check=True,
        )

        proj_out = self._stdout_to_text(
            _ACTINIA_RUNNER.grass_exec(location=location, mapset=mapset, owner=fs_owner, args=["g.proj", "-g"], check=True)
        )
        region_out = self._stdout_to_text(
            _ACTINIA_RUNNER.grass_exec(location=location, mapset=mapset, owner=fs_owner, args=["g.region", "-g"], check=True)
        )

        cell_area_m2, is_degree, mean_lat, cell_h_m, cell_w_m = compute_cell_area_from_region(proj_out, region_out)

        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=[
                "v.db.dropcolumn",
                f"map={suitable_vect}",
                "columns=cell_area_m2,effective_area_m2,slope_mean,aspect_mean",
            ],
            check=False,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=[
                "v.db.addcolumn",
                f"map={suitable_vect}",
                "columns=cell_area_m2 double precision,effective_area_m2 double precision,slope_mean double precision,aspect_mean double precision",
            ],
            check=True,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.update", f"map={suitable_vect}", "column=cell_area_m2", f"value={cell_area_m2:.12f}"],
            check=True,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=[
                "v.db.update",
                f"map={suitable_vect}",
                "column=effective_area_m2",
                f"value=slp_number * {cell_area_m2:.12f}",
            ],
            check=True,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.update", f"map={suitable_vect}", "column=slope_mean", "value=slp_average"],
            check=True,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.update", f"map={suitable_vect}", "column=aspect_mean", "value=asp_average"],
            check=True,
        )
        self._set_roof_type(
            location=location,
            mapset=mapset,
            fs_owner=fs_owner,
            suitable_vect=suitable_vect,
            from_value=roof_type_from_value,
        )

        return {
            "location": location,
            "mapset": mapset,
            "slope_raster": slope_raster,
            "aspect_raster": aspect_raster,
            "suitable_vector": suitable_vect,
            "building_id_assignment": building_id_assignment,
            "roof_type_assignment": "from_rule" if roof_type_from_value else "none",
            "flat_slope_max_deg": flat_slope_max_deg,
            "cell_area_m2": cell_area_m2,
            "cell_height_m": cell_h_m,
            "cell_width_m": cell_w_m,
            "is_degree_crs": is_degree,
            "mean_latitude_deg": mean_lat,
        }

    def _require_non_negative_building_ids(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        footprints_vector: str,
    ) -> None:
        """Flat cells are coded as -building_id - 1, which needs building_id >= 0."""
        out = self._stdout_to_text(
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=["v.db.univar", "-g", f"map={footprints_vector}", "column=building_id"],
                check=True,
            )
        )
        stats = {}
        for line in out.splitlines():
            key, sep, val = line.partition("=")
            if sep:
                stats[key.strip()] = val.strip()
        try:
            min_id = float(stats.get("min", "0"))
        except ValueError:
            min_id = 0.0
        if min_id < 0:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "negative_building_ids",
                    "message": (
                        "Flat-roof areas need non-negative building ids; the footprints have "
                        f"building_id down to {min_id:g}. Use another id column or include_flat_roofs=false."
                    ),
                },
            )

    def _set_roof_type(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        suitable_vect: str,
        from_value: bool,
    ) -> None:
        """roof_type column: pitched/flat for computed areas (sign of value), NULL for uploads."""
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.dropcolumn", f"map={suitable_vect}", "columns=roof_type"],
            check=False,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.addcolumn", f"map={suitable_vect}", "columns=roof_type varchar(8)"],
            check=True,
        )
        if not from_value:
            return
        for roof_type, where in ((ROOF_TYPE_PITCHED, "value >= 0"), (ROOF_TYPE_FLAT, "value < 0")):
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=["v.db.update", f"map={suitable_vect}", "column=roof_type", f"value={roof_type}", f"where={where}"],
                check=True,
            )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=[
                "v.db.update",
                f"map={suitable_vect}",
                "column=aspect_mean",
                f"value={FLAT_ROOF_ASPECT_GRASS}",
                f"where=roof_type = '{ROOF_TYPE_FLAT}'",
            ],
            check=True,
        )

    def import_suitable_areas_layers(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        container_path: str,
        base: str,
        data_format: Optional[str],
        gpkg_layers: List[str],
        preferred_layer: Optional[str],
        override_projection: bool,
    ) -> Dict[str, Any]:
        imports_summary: List[Dict[str, str]] = []
        imported_vectors: List[str] = []

        def _vimport(out_name: str, layer: Optional[str] = None) -> None:
            args = ["v.import", "--overwrite", f"input={container_path}", f"output={out_name}", "extent=input"]
            if layer:
                args.append(f"layer={layer}")
            if override_projection:
                args.append("-o")
            _ACTINIA_RUNNER.grass_exec(location=location, mapset=mapset, owner=fs_owner, args=args, check=True)

        if data_format == "gpkg":
            layers_to_import = gpkg_layers
            if preferred_layer and preferred_layer in gpkg_layers:
                layers_to_import = [preferred_layer]

            for lyr in layers_to_import:
                out_name = sanitize_grass_name(f"suitable__{base}__{lyr}_input")
                _vimport(out_name, layer=lyr)
                imported_vectors.append(out_name)
                imports_summary.append({"module": "v.import", "layer": lyr, "output": out_name})
        else:
            out_name = sanitize_grass_name(f"suitable__{base}_input")
            _vimport(out_name, layer=None)
            imported_vectors.append(out_name)
            imports_summary.append({"module": "v.import", "output": out_name})

        polygon_candidates = [
            v
            for v in imported_vectors
            if self._vector_is_polygon(location=location, mapset=mapset, owner=fs_owner, vector_name=v)
        ]

        chosen_vector = sorted(polygon_candidates)[0] if polygon_candidates else None
        return {
            "imports_summary": imports_summary,
            "imported_vectors": imported_vectors,
            "polygon_candidates": polygon_candidates,
            "chosen_vector": chosen_vector,
        }

    def prepare_footprint_building_ids(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        footprints_vector: str,
        building_id_column_in_footprints: Optional[str],
    ) -> None:
        """(Re)create the footprints' integer ``building_id`` column.

        Copied from ``building_id_column_in_footprints`` when given, else from ``cat``.
        """
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.dropcolumn", f"map={footprints_vector}", "columns=building_id"],
            check=False,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.addcolumn", f"map={footprints_vector}", "columns=building_id integer"],
            check=True,
        )

        if building_id_column_in_footprints:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.db.update",
                    f"map={footprints_vector}",
                    "column=building_id",
                    f"query_column={building_id_column_in_footprints}",
                ],
            )
        else:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.db.update",
                    f"map={footprints_vector}",
                    "column=building_id",
                    "value=cat",
                ],
            )

    def prepare_vectors_join_and_export_geojson(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        suitable_vector: str,
        footprints_vector: str,
        building_id_from_value: bool,
        slope_min: float,
        slope_max: float,
        aspect_min: float,
        aspect_max: float,
        geojson_container_path: str,
        geojson_host_path: str,
    ) -> None:
        """Set each suitable area's building_id and export the areas as GeoJSON.

        ``building_id_from_value``: areas were split by footprint, so building_id is
        decoded from the area's raster ``value`` (flat areas: -building_id - 1). Otherwise the footprint at the area's centroid is
        used (``v.what.vect``). Footprint building_ids must already exist
        (``prepare_footprint_building_ids``).
        """
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.dropcolumn", f"map={suitable_vector}", "columns=building_id"],
            check=False,
        )
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=["v.db.addcolumn", f"map={suitable_vector}", "columns=building_id integer"],
            check=True,
        )

        if not self._vector_is_polygon(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            vector_name=str(suitable_vector),
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "no_suitable_areas_after_filters",
                    "message": (
                        "No suitable area polygons were found for the selected constraints. "
                        "Relax slope/aspect filters or provide a suitable areas upload."
                    ),
                    "slope_min": float(slope_min),
                    "slope_max": float(slope_max),
                    "aspect_min": float(aspect_min),
                    "aspect_max": float(aspect_max),
                    "suitable_vector": str(suitable_vector),
                    "location": location,
                    "mapset": mapset,
                },
            )

        if building_id_from_value:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.db.update",
                    f"map={suitable_vector}",
                    "column=building_id",
                    f"query_column={BUILDING_ID_FROM_VALUE_SQL}",
                ],
            )
        else:
            self._assign_building_id_by_centroid(
                location=location,
                mapset=mapset,
                fs_owner=fs_owner,
                suitable_vector=suitable_vector,
                footprints_vector=footprints_vector,
                slope_min=slope_min,
                slope_max=slope_max,
                aspect_min=aspect_min,
                aspect_max=aspect_max,
            )

        geojson_dir = os.path.dirname(geojson_container_path)
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=fs_owner,
            args=[
                "v.out.ogr",
                f"input={suitable_vector}",
                f"output={geojson_container_path}",
                "format=GeoJSON",
                "--overwrite",
            ],
            ensure_container_dirs=[geojson_dir],
        )

        self._ensure_geojson_on_host(
            geojson_container_path=geojson_container_path,
            geojson_host_path=geojson_host_path,
        )

    def _assign_building_id_by_centroid(
        self,
        *,
        location: str,
        mapset: str,
        fs_owner: str,
        suitable_vector: str,
        footprints_vector: str,
        slope_min: float,
        slope_max: float,
        aspect_min: float,
        aspect_max: float,
    ) -> None:
        try:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=fs_owner,
                args=[
                    "v.what.vect",
                    f"map={suitable_vector}",
                    "column=building_id",
                    f"query_map={footprints_vector}",
                    "query_column=building_id",
                ],
            )
        except RuntimeError as ex:
            txt = str(ex)
            if "No features of selected type found in <" in txt:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "no_suitable_areas_after_filters",
                        "message": (
                            "No suitable area polygons were found for the selected constraints. "
                            "Relax slope/aspect filters or provide a suitable areas upload."
                        ),
                        "slope_min": float(slope_min),
                        "slope_max": float(slope_max),
                        "aspect_min": float(aspect_min),
                        "aspect_max": float(aspect_max),
                        "suitable_vector": str(suitable_vector),
                        "location": location,
                        "mapset": mapset,
                    },
                ) from ex
            raise

    @staticmethod
    def _stdout_to_text(out: Any) -> str:
        if out is None:
            return ""
        if hasattr(out, "stdout"):
            out = getattr(out, "stdout", "")
        if out is None:
            return ""
        if isinstance(out, bytes):
            return out.decode("utf-8", errors="replace")
        return str(out)

    def _vector_is_polygon(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        vector_name: str,
    ) -> bool:
        try:
            cp = _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["v.info", "-t", f"map={vector_name}"],
                check=True,
            )
        except Exception as ex:
            logger.warning(
                "v.info -t failed for vector=%s (location=%s mapset=%s owner=%s): %s",
                vector_name,
                location,
                mapset,
                owner,
                ex,
            )
            return False

        out = self._stdout_to_text(cp)
        areas = 0
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("areas="):
                try:
                    areas = int(line.split("=", 1)[1].strip())
                except Exception:
                    areas = 0
                break
        return areas > 0

    def _ensure_geojson_on_host(
        self,
        *,
        geojson_container_path: str,
        geojson_host_path: str,
    ) -> None:
        if os.path.exists(geojson_host_path):
            return

        container = getattr(settings, "ACTINIA_CONTAINER_NAME", None)
        if not container:
            raise RuntimeError("ACTINIA_CONTAINER_NAME is not set.")

        test_cmd = [
            "docker",
            "exec",
            container,
            "sh",
            "-lc",
            f"test -f {shlex.quote(geojson_container_path)}",
        ]
        test_proc = _ACTINIA_RUNNER.docker_exec_sh(
            shell_cmd=f"test -f {shlex.quote(geojson_container_path)}",
            check=False,
            error_context="GeoJSON existence check failed",
        )
        if test_proc.returncode != 0:
            raise RuntimeError(
                "GeoJSON not found after v.out.ogr\n"
                f"container_path={geojson_container_path}\n"
                f"CMD: {' '.join(test_cmd)}\n"
                f"STDOUT:\n{test_proc.stdout}\n"
                f"STDERR:\n{test_proc.stderr}\n"
            )

        os.makedirs(os.path.dirname(geojson_host_path), exist_ok=True)
        cp_cmd = ["docker", "cp", f"{container}:{geojson_container_path}", geojson_host_path]
        cp_proc = _ACTINIA_RUNNER.docker_cp_from_container(
            container_src_path=geojson_container_path,
            host_dst_path=geojson_host_path,
            check=False,
            error_context="Docker cp failed for GeoJSON",
        )
        if cp_proc.returncode != 0:
            raise RuntimeError(
                "Docker cp failed for GeoJSON\n"
                f"src={container}:{geojson_container_path}\n"
                f"dst={geojson_host_path}\n"
                f"CMD: {' '.join(cp_cmd)}\n"
                f"STDOUT:\n{cp_proc.stdout}\n"
                f"STDERR:\n{cp_proc.stderr}\n"
            )
