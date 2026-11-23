from typing import Any, Dict, List, Optional, Tuple
import logging
import re

from fastapi import HTTPException
from sqlalchemy.orm import Session
from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.horizon import HorizonRepository, HorizonRepositoryError
from backend.app.services.solar.radiation.horizon_support import HorizonResolver
import math
import textwrap
import json
from backend.app.utils.actinia_runner import ActiniaRunner
from backend.app.utils.geodata import sanitize_grass_name
from backend.app.core.result_manifest import ResultManifest


logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()
_RESULT_MANIFEST = ResultManifest()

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

def _kv(text: str) -> Dict[str, str]:
    """
    Parse key=value lines (e.g. g.region -g output) into a dict.
    """
    result: Dict[str, str] = {}
    if not text:
        return result

    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result

def _compute_cell_area_from_region(
    proj_out: str,
    region_out: str,
) -> Tuple[float, bool, Optional[float], float, float]:
    """
    Compute approximate cell area in m² from the output of:
      - g.proj   (proj_out)
      - g.region -g (region_out)

    Handles two main cases:
      1) Metric CRS (e.g. UTM):
         - nsres / ewres are in meters
         - cell area = nsres * ewres

      2) Degree-based CRS (lat/long):
         - nsres / ewres are in degrees
         - height = nsres * 111195
         - width  = ewres * 111195 * cos(mean_lat)
         - cell area = height * width

    Returns:
        (cell_area_m2, is_degree, mean_lat_deg, cell_height_m, cell_width_m)
    """
    vals = _kv(region_out or "")

    units_val = (vals.get("units") or vals.get("unit") or "").strip().lower()
    proj_code = (vals.get("projection") or "").strip()
    is_degree_detected = False

    # 1) First-pass detection from units / projection code
    if units_val in ("degree", "degrees"):
        is_degree_detected = True
    if proj_code == "3":
        # GRASS projection code 3 = latitude-longitude
        is_degree_detected = True

    proj_out_l = (proj_out or "").lower()
    region_out_l = (region_out or "").lower()

    # 2) Second-pass detection from g.proj / g.region text
    if not is_degree_detected:
        txt = proj_out_l + "\n" + region_out_l
        degree_tokens = [
            "proj=longlat",
            "+proj=longlat",
            "proj=ll",
            "latitude-longitude",
            "latlong",
            "longlat",
            "lat/long",
            "lat-long",
            "units=degree",
            "units=degrees",
            "unit=degree",
            "unit=degrees",
            "units: degree",
            "units: degrees",
        ]
        for tok in degree_tokens:
            if tok in txt:
                is_degree_detected = True
                break

    # 3) Read north/south and nsres/ewres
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

    # 4) Mean latitude (if available)
    mean_lat: Optional[float] = None
    if north_str is not None and south_str is not None:
        try:
            north = float(north_str)
            south = float(south_str)
            mean_lat = 0.5 * (north + south)
        except ValueError:
            logger.warning(
                "cell_area_from_region: could not parse north/south values: %r / %r",
                north_str,
                south_str,
            )

    M_PER_DEG = 111_195.0

    # 5) Degree-based CRS (lat/long)
    if is_degree_detected:
        if mean_lat is None:
            logger.warning(
                "cell_area_from_region: degree-based CRS but missing mean_lat; "
                "falling back to cos(phi)=1.0."
            )
            cos_phi = 1.0
        else:
            cos_phi = max(1e-6, math.cos(math.radians(mean_lat)))

        # nsres/ewres are in degrees → convert to meters
        cell_height_m = nsres_val * M_PER_DEG
        cell_width_m = ewres_val * M_PER_DEG * cos_phi
        cell_area_m2 = cell_height_m * cell_width_m

        return cell_area_m2, True, mean_lat, cell_height_m, cell_width_m

    # 6) Metric CRS (e.g. UTM): nsres/ewres are already in meters
    cell_height_m = nsres_val
    cell_width_m = ewres_val
    cell_area_m2 = cell_height_m * cell_width_m

    return cell_area_m2, False, mean_lat, cell_height_m, cell_width_m



def _compute_horizon_maxdistance_value(
    *,
    proj_out: str,
    region_out: str,
    maxdistance_m: float,
) -> float:
    """
    Validate and convert maxdistance_m for r.horizon.

    - If maxdistance_m is invalid -> fallback = 10000 m.
    - If CRS is metric (e.g. UTM), return meters as-is.
    - If CRS is degree-based (lat/long), convert meters to degrees
      using mean latitude: deg = m / (111195 * cos(mean_lat)).
    """

    DEFAULT_MAXDISTANCE_M = 10000.0
    maxdist_val = DEFAULT_MAXDISTANCE_M

    # 1) Sanity-check numeric value
    if maxdistance_m is not None:
        try:
            v = float(maxdistance_m)
            if v > 0 and math.isfinite(v):
                maxdist_val = v
            else:
                logger.warning(
                    "horizon: invalid maxdistance_m=%r, using default %s m",
                    maxdistance_m,
                    DEFAULT_MAXDISTANCE_M,
                )
        except (TypeError, ValueError):
            logger.warning(
                "horizon: cannot parse maxdistance_m=%r, using default %s m",
                maxdistance_m,
                DEFAULT_MAXDISTANCE_M,
            )

    # 2) Try to detect CRS and mean latitude from proj_out / region_out
    try:
        _, is_degree, mean_lat, _, _ = _compute_cell_area_from_region(
            proj_out,
            region_out,
        )
    except Exception as ex:
        logger.warning(
            "horizon: could not detect CRS from region/proj; "
            "using maxdistance_m as map units. Error: %s",
            ex,
        )
        return maxdist_val

    # 3) Metric CRS -> return meters directly
    if not is_degree:
        return maxdist_val

    # 4) Degree-based CRS -> convert meters to degrees
    if mean_lat is None:
        logger.warning(
            "horizon: degree-based CRS but missing mean_lat; "
            "assuming cos(phi)=1.0 for maxdistance conversion."
        )
        cos_phi = 1.0
    else:
        cos_phi = max(1e-6, math.cos(math.radians(mean_lat)))

    M_PER_DEG = 111_195.0
    maxdist_deg = maxdist_val / (M_PER_DEG * cos_phi)

    return maxdist_deg

def _horizon_preflight(
    *,
    location: str,
    mapset: str,
    dsm_name: str,
    owner_user: str,
) -> Tuple[str, str]:
    """
    Preflight for r.horizon (runner):
      1) g.proj -g
      2) g.region raster=<dsm> align=<dsm>
      3) g.region -g -> n/s/e/w + nsres/ewres
    """
    if not owner_user or not str(owner_user).strip():
        raise RuntimeError("owner_user is required and must come from logged-in user")

    runner_owner = sanitize_grass_name(str(owner_user).replace("-", "_"))


    # 1) g.proj -g
    cp_proj = _ACTINIA_RUNNER.grass_exec(
        location=location,
        mapset=mapset,
        owner=runner_owner,
        args=["g.proj", "-g"],
        check=True,
    )
    proj_out = _stdout_to_text(cp_proj)

    # 2) g.region raster=<dsm> align=<dsm>
    _ACTINIA_RUNNER.grass_exec(
        location=location,
        mapset=mapset,
        owner=runner_owner,
        args=[
            "g.region",
            f"raster={dsm_name}",
            f"align={dsm_name}",
        ],
        check=True,
    )

    # 3) g.region -g
    cp_region = _ACTINIA_RUNNER.grass_exec(
        location=location,
        mapset=mapset,
        owner=runner_owner,
        args=["g.region", "-g"],
        check=True,
    )
    region_out = _stdout_to_text(cp_region)

    if not proj_out or not region_out:
        logger.error(
            "horizon_preflight: missing stdout: proj_ok=%s region_ok=%s for raster=%s mapset=%s",
            bool(proj_out),
            bool(region_out),
            dsm_name,
            mapset,
        )
        raise RuntimeError(
            "horizon_preflight: g.proj/g.region -g stdout is empty; "
            "cannot determine CRS/region for r.horizon."
        )

    logger.info(
        "horizon_preflight: got proj_out and region_out for raster=%s mapset=%s",
        dsm_name,
        mapset,
    )
    return proj_out, region_out


def _run_grass_parallel_horizon_in_container(
    *,
    location: str,
    mapset: str,
    elevation: str,
    output_base: str,
    step: float,
    distance: float,
    maxdistance: float,
    nprocs: int,
    owner_user: str,
) -> List[str]:
    """
    parallelization:
    Run multiprocessing r.horizon INSIDE the Actinia container (single mapset),
    executed through runner `grass_exec(...)` to reuse shared mapset resolution logic.

    Returns: list of output raster names (e.g., horizon_DSM_000, horizon_DSM_020, ...)
    """
    if not owner_user or not str(owner_user).strip():
        raise RuntimeError("owner_user is required and must come from logged-in user")

    owner = sanitize_grass_name(str(owner_user).replace("-", "_"))
    userdata_root = str(settings.USERDATA_CONTAINER_ROOT or "").strip().rstrip("/")
    fallback_gisdbase = f"{userdata_root}/{owner}" if userdata_root else ""

    # sanitize nprocs
    try:
        nprocs_i = int(nprocs)
    except Exception:
        nprocs_i = 8
    nprocs_i = max(1, nprocs_i)

    payload = {
        "gisdbase": str(fallback_gisdbase),
        "location": str(location),
        "mapset": str(mapset),
        "elevation": str(elevation),
        "output_base": str(output_base),
        "step": float(step),
        "distance": float(distance),
        "maxdistance": float(maxdistance),
        "nprocs": nprocs_i,
    }

    runner_code = textwrap.dedent("""
        import json
        import os
        import multiprocessing as mp
        import grass.script as gs
        from grass.script import setup as gsetup

        def _angles(step):
            step = float(step)
            if step <= 0 or step >= 360:
                step = 20.0
            out = []
            seen = set()
            a = 0.0
            while a < 360.0 - 1e-9:
                ang = int(round(a)) % 360
                if ang not in seen:
                    seen.add(ang)
                    out.append(ang)
                a += step
            if not out:
                out = list(range(0, 360, 20))
            return out

        def _worker(args):
            gisdbase, location, mapset, elevation, output_base, ang, distance, maxdistance = args
            gsetup.init(gisdbase, location, mapset)

            gs.run_command(
                "r.horizon",
                elevation=elevation,
                direction=float(ang),
                step=0,
                distance=float(distance),
                maxdistance=float(maxdistance),
                output=output_base,
                overwrite=True,
                quiet=True,
            )
            return f"{output_base}_{int(ang):03d}"

        def run(p):
            env_info = {}
            try:
                env_info = gs.gisenv() or {}
            except Exception:
                env_info = {}

            gisdbase = (
                env_info.get("GISDBASE")
                or os.environ.get("GISDBASE")
                or p.get("gisdbase")
                or ""
            )
            location = (
                env_info.get("LOCATION_NAME")
                or os.environ.get("LOCATION_NAME")
                or p["location"]
            )
            mapset = (
                env_info.get("MAPSET")
                or os.environ.get("MAPSET")
                or p["mapset"]
            )
            elevation = p["elevation"]
            output_base = p["output_base"]
            step = p["step"]
            distance = p["distance"]
            maxdistance = p["maxdistance"]
            nprocs = max(1, int(p["nprocs"]))

            gisdbase = str(gisdbase).strip()
            location = str(location).strip()
            mapset = str(mapset).strip()
            if not gisdbase or not location or not mapset:
                raise RuntimeError(
                    f"Invalid GRASS runtime env: GISDBASE={gisdbase!r} LOCATION_NAME={location!r} MAPSET={mapset!r}"
                )

            gsetup.init(gisdbase, location, mapset)
            gs.run_command("g.region", raster=elevation, align=elevation, flags="a", quiet=True)


            gs.run_command("r.mask", raster=elevation, overwrite=True, quiet=True)

            angs = _angles(step)
            args = [(gisdbase, location, mapset, elevation, output_base, a, distance, maxdistance) for a in angs]

            try:
                with mp.Pool(processes=nprocs) as pool:
                    results = pool.map(_worker, args)
            finally:
                gs.run_command("r.mask", flags="r", quiet=True)

            print("\\n".join(sorted(set(results))))

        p = json.loads(r'''__PAYLOAD__''')
        run(p)
        """).lstrip().replace("__PAYLOAD__", json.dumps(payload))


    logger.info(
        "horizon(grass_parallel): running via grass_exec owner=%s gisdbase=%s location=%s mapset=%s nprocs=%s step=%s",
        owner,
        fallback_gisdbase or "<from-env>",
        location,
        mapset,
        nprocs_i,
        step,
    )

    proc = _ACTINIA_RUNNER.grass_exec(
        location=location,
        mapset=mapset,
        owner=owner,
        args=["python3", "-c", runner_code],
        check=False,
    )

    if proc.returncode != 0:
        raise RuntimeError(
            "GRASS-parallel horizon runner failed.\n"
            f"STDOUT:\n{proc.stdout}\n"
            f"STDERR:\n{proc.stderr}"
        )

    out_re = re.compile(rf"^{re.escape(output_base)}_\d{{3}}$")
    outputs = [
        line.strip()
        for line in (proc.stdout or "").splitlines()
        if line.strip() and out_re.match(line.strip())
    ]
    if not outputs:
        logger.warning("horizon(grass_parallel): runner returned no outputs. stdout=%r stderr=%r", proc.stdout, proc.stderr)

    return outputs


class HorizonService:
    """Orchestrate System 4 horizon analysis workflow."""

    def __init__(
        self,
        *,
        db: Session,
        repository: Optional[HorizonRepository] = None,
        resolver: Optional[HorizonResolver] = None,
    ) -> None:
        self.db = db
        self.repository = repository.bind(db) if repository is not None else HorizonRepository(db)
        self.resolver = resolver or HorizonResolver(repository=self.repository)

    def run(
        self,
        *,
        user_id: int,
        session_id: int,
        actinia_owner: Optional[str],
        step: float = 20.0,
        distance: float = 1.0,
        maxdistance_m: float = 10_000.0,
        nprocs: int = 8,
    ) -> Dict[str, Any]:
        location, mapset, dsm_raster = self._resolve_input_raster(
            user_id=user_id,
            session_id=session_id,
        )
        step, distance, nprocs, owner_user = self._normalize_inputs(
            step=step,
            distance=distance,
            nprocs=nprocs,
            actinia_owner=actinia_owner,
        )

        output_base = "horizon_DSM"
        proj_out, region_out = self._run_preflight(
            location=location,
            mapset=mapset,
            dsm_raster=dsm_raster,
            owner_user=owner_user,
        )
        maxdistance_value = self._compute_maxdistance_value(
            proj_out=proj_out,
            region_out=region_out,
            maxdistance_m=maxdistance_m,
        )

        outputs = self._run_horizon(
            location=location,
            mapset=mapset,
            dsm_raster=dsm_raster,
            output_base=output_base,
            step=step,
            distance=distance,
            maxdistance_value=maxdistance_value,
            nprocs=nprocs,
            owner_user=owner_user,
        )
        self._cache_downstream_context(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            output_base=output_base,
            step=step,
            outputs=outputs,
        )

        parameters = self._build_parameters(
            location=location,
            mapset=mapset,
            session_id=session_id,
            dsm_raster=dsm_raster,
            step=step,
            distance=distance,
            maxdistance_m=maxdistance_m,
            maxdistance_value=maxdistance_value,
            output_base=output_base,
            owner_user=owner_user,
            nprocs=nprocs,
            outputs=outputs,
        )
        self._insert_job(
            user_id=user_id,
            parameters=parameters,
        )

        return self._build_response(
            session_id=session_id,
            location=location,
            mapset=mapset,
            dsm_raster=dsm_raster,
            output_base=output_base,
            step=step,
            distance=distance,
            maxdistance_m=maxdistance_m,
            maxdistance_value=maxdistance_value,
            nprocs=nprocs,
            outputs=outputs,
            parameters=parameters,
        )

    def _resolve_input_raster(self, *, user_id: int, session_id: int) -> Tuple[str, str, str]:
        return self.resolver.resolve_smoothed_dsm_for_session(
            user_id=user_id,
            session_id=session_id,
        )

    def _normalize_inputs(
        self,
        *,
        step: float,
        distance: float,
        nprocs: int,
        actinia_owner: Optional[str],
    ) -> Tuple[float, float, int, str]:
        if step <= 0 or step >= 360:
            logger.warning("Invalid step=%s, resetting to 20.0", step)
            step = 20.0

        if distance < 0.5 or distance > 1.5:
            logger.warning("Distance=%s outside [0.5,1.5], resetting to 0.5", distance)
            distance = 0.5

        try:
            nprocs = int(nprocs)
        except Exception:
            nprocs = 8
        nprocs = max(1, nprocs)

        if not actinia_owner or not str(actinia_owner).strip():
            raise RuntimeError("actinia_owner is required and must come from logged-in user")

        return step, distance, nprocs, actinia_owner

    @staticmethod
    def _run_preflight(
        *,
        location: str,
        mapset: str,
        dsm_raster: str,
        owner_user: str,
    ) -> Tuple[str, str]:
        return _horizon_preflight(
            location=location,
            mapset=mapset,
            dsm_name=dsm_raster,
            owner_user=owner_user,
        )

    @staticmethod
    def _compute_maxdistance_value(*, proj_out: str, region_out: str, maxdistance_m: float) -> float:
        return _compute_horizon_maxdistance_value(
            proj_out=proj_out,
            region_out=region_out,
            maxdistance_m=maxdistance_m,
        )

    @staticmethod
    def _run_horizon(
        *,
        location: str,
        mapset: str,
        dsm_raster: str,
        output_base: str,
        step: float,
        distance: float,
        maxdistance_value: float,
        nprocs: int,
        owner_user: str,
    ) -> List[str]:
        logger.info(
            "Running horizon with GRASS multiprocessing inside container (nprocs=%s, step=%s)",
            nprocs,
            step,
        )
        return _run_grass_parallel_horizon_in_container(
            location=location,
            mapset=mapset,
            elevation=dsm_raster,
            output_base=output_base,
            step=step,
            distance=distance,
            maxdistance=maxdistance_value,
            nprocs=nprocs,
            owner_user=owner_user,
        )

    @staticmethod
    def _cache_downstream_context(
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        output_base: str,
        step: float,
        outputs: List[str],
    ) -> None:
        _VALKEY_CACHE.set_horizon_context_for_session(
            user_id=user_id,
            session_id=session_id,
            location=location,
            mapset=mapset,
            horizon_output_base=output_base,
            step=step,
            outputs=[str(x) for x in (outputs or [])],
        )

    def _build_parameters(
        self,
        *,
        location: str,
        mapset: str,
        session_id: int,
        dsm_raster: str,
        step: float,
        distance: float,
        maxdistance_m: float,
        maxdistance_value: float,
        output_base: str,
        owner_user: str,
        nprocs: int,
        outputs: List[str],
    ) -> Dict[str, Any]:
        return {
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "dsm_raster": dsm_raster,
            "step": step,
            "distance": distance,
            "maxdistance_m": maxdistance_m,
            "maxdistance_value": maxdistance_value,
            "horizon_output_base": output_base,
            "owner_user": owner_user,
            "nprocs": nprocs,
            "outputs": outputs,
            "result_manifest": self._build_result_manifest(
                location=location,
                mapset=mapset,
                outputs=outputs,
            ),
        }

    @staticmethod
    def _build_result_manifest(*, location: str, mapset: str, outputs: List[str]) -> List[Dict[str, Any]]:
        return _RESULT_MANIFEST.unique_manifest(
            [
                _RESULT_MANIFEST.result_entry(
                    result_type="raster",
                    result_format="grass_raster",
                    path=_RESULT_MANIFEST.grass_raster_uri(location=location, mapset=mapset, name=str(r)),
                    metadata={"name": str(r), "role": "horizon"},
                )
                for r in (outputs or [])
            ]
        )

    def _insert_job(self, *, user_id: int, parameters: Dict[str, Any]) -> None:
        try:
            self.repository.insert_job(
                user_id=user_id,
                job_type="horizon_analysis",
                status="finished",
                parameters=parameters,
            )
        except HorizonRepositoryError as ex:
            logger.error("Failed to insert job row: %s", ex)
            raise HTTPException(
                status_code=500,
                detail={
                    "error": "db_error",
                    "message": f"Failed to insert job row: {ex}",
                },
            )

    @staticmethod
    def _build_response(
        *,
        session_id: int,
        location: str,
        mapset: str,
        dsm_raster: str,
        output_base: str,
        step: float,
        distance: float,
        maxdistance_m: float,
        maxdistance_value: float,
        nprocs: int,
        outputs: List[str],
        parameters: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "status": "finished",
            "message": "Horizon analysis completed using GRASS-parallel runner inside the actinia container.",
            "location": location,
            "mapset": mapset,
            "session_id": session_id,
            "dsm_raster": dsm_raster,
            "horizon_output_base": output_base,
            "step": step,
            "distance": distance,
            "maxdistance_m": maxdistance_m,
            "maxdistance_value": maxdistance_value,
            "nprocs": nprocs,
            "outputs": outputs,
            "result_manifest": parameters.get("result_manifest", []),
        }
