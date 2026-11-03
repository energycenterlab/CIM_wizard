from __future__ import annotations

import json
import logging
import textwrap
from typing import Any, Dict, List, Tuple

from fastapi import HTTPException

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.rsun_hourly import RSunHourlyRepository
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()


class RSunHourlyResolver:
    """Resolve upstream session context for System 5 (r.sun hourly)."""

    def __init__(self, repository: RSunHourlyRepository):
        self.repository = repository

    def resolve_rsun_inputs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str]:
        """
        Return (location, mapset, smoothed_DSM, slope, aspect) for System 6 (r.sun).
        Matches the lookup pattern of System 5.
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            location_c = (cached.get("location") or "").strip()
            mapset_c = (cached.get("mapset") or "").strip()
            smoothed_c = cached.get("smoothed_dsm") or cached.get("smoothed_DSM") or ""
            smoothed_c = str(smoothed_c).strip()
            slope_c = (cached.get("slope_raster") or "").strip()
            aspect_c = (cached.get("aspect_raster") or "").strip()
            if location_c and mapset_c == target_mapset and smoothed_c and slope_c and aspect_c:
                logger.info(
                    "resolved r.sun inputs from Valkey (location=%s mapset=%s smoothed=%s slope=%s aspect=%s)",
                    location_c,
                    mapset_c,
                    smoothed_c,
                    slope_c,
                    aspect_c,
                )
                return location_c, target_mapset, smoothed_c, slope_c, aspect_c

        latest = self.repository.get_latest_rsun_inputs_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if latest:
            _VALKEY_CACHE.set_slope_aspect_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(latest["location"]),
                mapset=str(latest["mapset"]),
                smoothed_dsm=str(latest["elevation"]),
                slope_raster=str(latest["slope"]),
                aspect_raster=str(latest["aspect"]),
            )
            logger.info(
                "resolved r.sun inputs from job_id=%s (location=%s mapset=%s)",
                latest["job_id"],
                latest["location"],
                latest["mapset"],
            )
            return (
                latest["location"],
                latest["mapset"],
                latest["elevation"],
                latest["slope"],
                latest["aspect"],
            )

        raise HTTPException(
            status_code=400,
            detail={
                "error": "smoothed_dsm_not_found",
                "message": (
                    "Required layers (smoothed DSM, slope, aspect) not found for this session. "
                    "Run DSM smoothing first."
                ),
            },
        )

    def resolve_horizon_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, float]:
        """
        Return (horizon_output_base, step) for this session.
        Uses Valkey first, then DB fallback.
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_horizon_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            mapset_c = (cached.get("mapset") or "").strip()
            base_c = (cached.get("horizon_output_base") or "").strip() or "horizon_DSM"
            outputs_c = cached.get("outputs") or []
            if mapset_c == target_mapset and isinstance(outputs_c, list) and outputs_c:
                try:
                    step_c = float(cached.get("step") or 20.0)
                except (TypeError, ValueError):
                    step_c = 20.0
                return base_c, step_c

        latest = self.repository.get_latest_horizon_context_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if latest:
            _VALKEY_CACHE.set_horizon_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(latest.get("location") or ""),
                mapset=target_mapset,
                horizon_output_base=str(latest["horizon_output_base"]),
                step=float(latest["step"]),
                outputs=[str(x) for x in (latest.get("outputs") or [])],
            )
            return str(latest["horizon_output_base"]), float(latest["step"])

        raise HTTPException(
            status_code=400,
            detail={
                "error": "horizon_not_found",
                "message": "No horizon outputs found for this session. Run horizon analysis first.",
            },
        )


class RSunHourlyRunner:
    """Run GRASS r.sun execution flow for System 5."""

    def run_grass_parallel_rsun_in_container(
        self,
        *,
        location: str,
        mapset: str,
        elevation: str,
        slope: str,
        aspect: str,
        horizon_basename: str,
        horizon_step: float,
        albedo_value: float,
        nprocs: int,
        rsun_days: List[int],
        rsun_times: List[float],
        linke_series: List[float],
        owner: str,
    ) -> Dict[str, Any]:
        container = str(settings.ACTINIA_CONTAINER_NAME or "").strip()
        if not container:
            raise RuntimeError("ACTINIA_CONTAINER_NAME is not set.")

        payload = self._build_payload(
            location=location,
            mapset=mapset,
            elevation=elevation,
            slope=slope,
            aspect=aspect,
            horizon_basename=horizon_basename,
            horizon_step=horizon_step,
            albedo_value=albedo_value,
            nprocs=nprocs,
            rsun_days=rsun_days,
            rsun_times=rsun_times,
            linke_series=linke_series,
            owner=owner,
        )
        runner_code = self._build_runner_code(payload=payload)

        logger.info(
            "System6: Running r.sun runner (adaptive nprocs + adaptive chunk_size)",
            extra={
                "location": location,
                "mapset": mapset,
                "owner": owner,
                "nprocs_requested": int(nprocs),
                "horizon_basename": horizon_basename,
                "horizon_step": horizon_step,
                "horizon_step_type": type(horizon_step).__name__,
                "days": len(rsun_days),
                "times": len(rsun_times),
            },
        )

        proc = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["python3", "-c", runner_code],
            check=False,
        )

        if proc.returncode != 0:
            logger.error(f"r.sun runner failed: {proc.stderr}")
            raise RuntimeError(f"GRASS runner failed: {proc.stderr}")

        return self._parse_runner_output(stdout=proc.stdout)

    @staticmethod
    def _build_payload(
        *,
        location: str,
        mapset: str,
        elevation: str,
        slope: str,
        aspect: str,
        horizon_basename: str,
        horizon_step: float,
        albedo_value: float,
        nprocs: int,
        rsun_days: List[int],
        rsun_times: List[float],
        linke_series: List[float],
        owner: str,
    ) -> Dict[str, Any]:
        userdata_root = str(settings.USERDATA_CONTAINER_ROOT or "").strip().rstrip("/")
        fallback_gisdbase = f"{userdata_root}/{owner}" if userdata_root else ""

        return {
            "gisdbase": fallback_gisdbase,
            "location": location,
            "mapset": mapset,
            "elevation": elevation,
            "slope": slope,
            "aspect": aspect,
            "horizon_basename": horizon_basename,
            "horizon_step": horizon_step,
            "albedo_value": float(albedo_value),
            "nprocs": int(nprocs),
            "rsun_days": list(rsun_days),
            "rsun_times": list(rsun_times),
            "linke_series": list(linke_series),
        }

    @staticmethod
    def _build_runner_code(*, payload: Dict[str, Any]) -> str:
        return textwrap.dedent(r"""
    import json
    import sys
    import traceback
    import os
    import time
    import multiprocessing as mp

    import grass.script as gs
    from grass.script import setup as gsetup

    RESULT_MARKER = "__RSUN_RESULT__"

    RUN_TAG = "rsun_" + str(int(time.time())) + "_" + str(os.getpid())
    PROG_FILE = None
    ERR_FILE = None

    def _w(path, msg):
        try:
            with open(path, "a") as f:
                f.write(msg + "\n")
                f.flush()
        except Exception:
            pass

    def _format_time_label(t):
        h = int(t)
        m = int(round((t - h) * 60))
        if m == 60:
            h, m = h + 1, 0
        return f"{h:02d}_{m:02d}"

    def _chunk_list(xs, size):
        size = int(size) if size else 1
        size = max(1, size)
        return [xs[i:i+size] for i in range(0, len(xs), size)]

    def _choose_chunk_size(nprocs_effective):
        # Adaptive chunk sizing based on effective parallelism
        # (balances overhead vs. load balancing)
        if nprocs_effective <= 3:
            return 16
        if nprocs_effective <= 6:
            return 12
        if nprocs_effective <= 10:
            return 8
        return 4

    def _worker_chunk(args):
        # args: (p, day, linke, times_chunk, chunk_index)
        p, day, linke, times_chunk, chunk_index = args
        day = int(day)
        linke = float(linke)

        # Each process must init its GRASS session
        gsetup.init(p["gisdbase"], p["location"], p["mapset"])

        # Use a temporary region to avoid multiple processes racing on WIND
        gs.use_temp_region()
        try:
            gs.run_command("g.region", raster=p["elevation"], align=p["elevation"], quiet=True)

            _w(PROG_FILE, f"[WORKER pid={os.getpid()}] DAY {day} chunk={chunk_index} times={len(times_chunk)} start linke={linke}")

            out = []
            for t in times_chunk:
                t = float(t)
                label = _format_time_label(t)

                beam = f"beam_{day}_{label}"
                diff = f"diff_{day}_{label}"

                rsun_kwargs = dict(
                    elevation=p["elevation"],
                    slope=p["slope"],
                    aspect=p["aspect"],
                    beam_rad=beam,
                    diff_rad=diff,
                    day=day,
                    time=t,
                    linke_value=linke,
                    albedo_value=float(p["albedo_value"]),
                    horizon_basename=p["horizon_basename"],
                    horizon_step=p["horizon_step"],  # preserve int vs float
                    overwrite=True,
                    quiet=True,
                )
                if not p.get("is_latlon", False):
                    rsun_kwargs["long"] = "lon_rsun"
                gs.run_command("r.sun", **rsun_kwargs)

                out.append({"day": day, "time": t, "label": label, "beam": beam, "diff": diff})

            _w(PROG_FILE, f"[WORKER pid={os.getpid()}] DAY {day} chunk={chunk_index} done outputs={len(out)}")
            return out
        finally:
            try:
                gs.del_temp_region()
            except Exception:
                pass

    def run(p):
        global PROG_FILE, ERR_FILE

        tmp_dir = (p.get("tmp_dir") or "/tmp")
        PROG_FILE = f"{tmp_dir}/rsun_progress_{RUN_TAG}.txt"
        ERR_FILE  = f"{tmp_dir}/rsun_error_{RUN_TAG}.txt"
                                  
        open(PROG_FILE, "w").write("start\n")
        open(ERR_FILE, "w").write("")

        # -----------------------------
        # CPU-aware clamp: usable = cpu_count - 2
        # -----------------------------
        cpu = os.cpu_count() or 1
        usable = max(1, cpu - 2)

        try:
            requested = int(p.get("nprocs", 1))
        except Exception:
            requested = 1
        requested = max(1, requested)

        # Apply "two less than max" policy
        nprocs_effective = min(requested, usable)

        # Choose chunk_size automatically from nprocs_effective
        chunk_size = _choose_chunk_size(nprocs_effective)

        _w(PROG_FILE, f"cpu_count={cpu} usable(cpu-2)={usable} requested_nprocs={requested} nprocs_effective={nprocs_effective} chunk_size={chunk_size}")
        _w(PROG_FILE, f"payload days={len(p['rsun_days'])} times={len(p['rsun_times'])} (parallel over DAY+TIME_CHUNKS)")
        _w(PROG_FILE, f"gisdbase={p['gisdbase']} location={p['location']} mapset={p['mapset']}")
        _w(PROG_FILE, f"elevation={p['elevation']} slope={p['slope']} aspect={p['aspect']}")
        _w(PROG_FILE, f"horizon_basename={p['horizon_basename']} horizon_step={p['horizon_step']} type={type(p['horizon_step']).__name__}")

        # Main process init + preflight (runs ONCE)
        env_info = {}
        try:
            env_info = gs.gisenv() or {}
        except Exception:
            env_info = {}

        gisdbase = (env_info.get("GISDBASE") or p.get("gisdbase") or "").strip()
        location = (env_info.get("LOCATION_NAME") or p.get("location") or "").strip()
        mapset = (env_info.get("MAPSET") or p.get("mapset") or "").strip()

        if not gisdbase or not location or not mapset:
            raise RuntimeError(
                f"Invalid GRASS runtime env: GISDBASE={gisdbase!r} LOCATION_NAME={location!r} MAPSET={mapset!r}"
            )

        p["gisdbase"] = gisdbase
        p["location"] = location
        p["mapset"] = mapset

        gsetup.init(gisdbase, location, mapset)
        _w(PROG_FILE, "main init ok")

        gs.run_command("g.region", raster=p["elevation"], align=p["elevation"], quiet=True)
        _w(PROG_FILE, "region set ok")

        # Detect CRS: lon_rsun is needed only in projected (metric) coordinates.
        # In geographic (Lat/Lon) coordinates GRASS ignores it and this GRASS
        # version crashes with a G_calloc overflow at nighttime solar angles.
        try:
            proj_info = gs.parse_command("g.proj", flags="g")
            is_latlon = proj_info.get("proj", "").lower() == "ll"
        except Exception:
            is_latlon = False
        p["is_latlon"] = is_latlon

        if not is_latlon:
            gs.mapcalc("lon_rsun = x()", overwrite=True, quiet=True)
            _w(PROG_FILE, "lon_rsun created (projected CRS)")
        else:
            _w(PROG_FILE, "lon_rsun skipped (geographic/Lat-Lon CRS)")

        # Preflight: check horizon rasters exist
        hz = gs.read_command("g.list", type="raster", pattern=f"{p['horizon_basename']}_*").strip()
        if not hz:
            raise RuntimeError(
                f"No horizon rasters found for basename={p['horizon_basename']}. "
                f"Expected pattern: {p['horizon_basename']}_000, etc."
            )
        _w(PROG_FILE, "horizon rasters found ok")

        # Build CHUNKED tasks: (day + chunk of times)
        times_chunks = _chunk_list(p["rsun_times"], chunk_size)

        worker_args = []
        for (day, linke) in zip(p["rsun_days"], p["linke_series"]):
            for idx, tc in enumerate(times_chunks):
                worker_args.append((p, day, linke, tc, idx))

        _w(PROG_FILE, f"tasks built: {len(worker_args)} (days={len(p['rsun_days'])} chunks_per_day={len(times_chunks)})")

        # Pool execution
        _w(PROG_FILE, "pool starting")
        outputs = []
        with mp.Pool(processes=nprocs_effective) as pool:
            chunk_results = pool.map(_worker_chunk, worker_args)

        # Flatten
        for lst in chunk_results:
            outputs.extend(lst)

        _w(PROG_FILE, f"all done total_outputs={len(outputs)}")
        print(RESULT_MARKER + json.dumps({
            "outputs": outputs,
            "progress_file": PROG_FILE,
            "error_file": ERR_FILE,
            "cpu_count": cpu,
            "usable_cores": usable,
            "requested_nprocs": requested,
            "nprocs_effective": nprocs_effective,
            "time_chunk_size": chunk_size
        }))

    if __name__ == "__main__":
        try:
            p = json.loads(r'''__PAYLOAD__''')
            run(p)
        except Exception as e:
            try:
                _w(ERR_FILE, "runner failed: " + str(e))
                _w(ERR_FILE, traceback.format_exc())
            except Exception:
                pass
            print("[ERROR] runner failed: " + str(e), file=sys.stderr, flush=True)
            traceback.print_exc(file=sys.stderr)
            raise
    """).replace("__PAYLOAD__", json.dumps(payload))

    @staticmethod
    def _parse_runner_output(*, stdout: str) -> Dict[str, Any]:
        marker = "__RSUN_RESULT__"
        if marker in (stdout or ""):
            result_json = stdout.split(marker)[1].strip()
            return json.loads(result_json)
        raise RuntimeError("Result marker not found in output")
