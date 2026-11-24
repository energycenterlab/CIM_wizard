from __future__ import annotations

import json
import logging
import os
import textwrap
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService

_VALKEY_CACHE = ValkeyCacheService()
from backend.app.db.repositories.parquet_points_static import PointsStaticParquetRepository
from backend.app.utils.actinia_runner import ActiniaRunner

logger = logging.getLogger(__name__)
_ACTINIA_RUNNER = ActiniaRunner()


class PointsStaticParquetResolver:
    """Resolve upstream/session context for points-static parquet workflow."""

    def __init__(self, repository: PointsStaticParquetRepository):
        self.repository = repository

    def resolve_smoothed_slope_aspect_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, str, str, str, str, str]:
        """
        From System 3 job (job_type='dsm_smooth_slope_aspect'):
          return (location, mapset, input_dsm_raster, smoothed_dsm, slope_raster, aspect_raster)
        """
        target_mapset = f"session_{session_id}"

        latest = self.repository.get_latest_smoothed_slope_aspect_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if latest:
            location = str(latest["location"])
            input_dsm = latest.get("input_dsm_raster")
            smoothed = str(latest.get("smoothed_dsm") or "smoothed_DSM")
            slope = str(latest.get("slope_raster") or "slope")
            aspect = str(latest.get("aspect_raster") or "aspect")

            if not input_dsm:
                dsm_cached = _VALKEY_CACHE.get_dsm_context_for_session(user_id=user_id, session_id=session_id)
                if isinstance(dsm_cached, dict) and (dsm_cached.get("mapset") or "").strip() == target_mapset:
                    input_dsm = dsm_cached.get("dsm_raster")
            input_dsm = str(input_dsm or smoothed)

            logger.info(
                "resolved context from job_id=%s (location=%s mapset=%s input_dsm=%s smoothed=%s slope=%s aspect=%s)",
                latest.get("job_id"), location, target_mapset, input_dsm, smoothed, slope, aspect
            )
            return location, target_mapset, input_dsm, smoothed, slope, aspect

        logger.warning(
            "Outputs not found (user_id=%s session_id=%s target_mapset=%s)",
            user_id, session_id, target_mapset
        )
        raise HTTPException(
            status_code=400,
            detail={
                "error": "system3_not_found",
                "message": "No outputs found for this session. Run DSM smoothing + slope/aspect first.",
            },
        )

    def resolve_timeseries_nprocs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        default_nprocs: int = 4,
    ) -> int:
        """
        Prefer the effective/requested nprocs used by the latest successful r.sun run
        for the same mapset. Falls back to default_nprocs.
        """
        resolved_nprocs = self.repository.get_latest_timeseries_nprocs_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if resolved_nprocs is not None:
            return resolved_nprocs

        try:
            d = int(default_nprocs)
        except (TypeError, ValueError):
            d = 4
        return max(1, d)

    def resolve_horizon_outputs_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Tuple[str, float, List[str]]:
        """
        From System 5 job (job_type='horizon_analysis'):
          return (horizon_output_base, step, outputs_list)
        """
        target_mapset = f"session_{session_id}"

        cached = _VALKEY_CACHE.get_horizon_context_for_session(user_id=user_id, session_id=session_id)
        if isinstance(cached, dict):
            mapset_c = (cached.get("mapset") or "").strip()
            base_c = (cached.get("horizon_output_base") or "").strip()
            outputs_c = cached.get("outputs") or []
            try:
                step_c = float(cached.get("step") or 20.0)
            except (TypeError, ValueError):
                step_c = 20.0

            if mapset_c == target_mapset and base_c and isinstance(outputs_c, list) and outputs_c:
                outputs = [str(x) for x in outputs_c if str(x).strip()]
                if outputs:
                    logger.info(
                        "resolved horizon outputs from Valkey (user_id=%s session_id=%s mapset=%s base=%s outputs=%s..)",
                        user_id,
                        session_id,
                        target_mapset,
                        base_c,
                        outputs[:3],
                    )
                    return base_c, step_c, outputs

        latest = self.repository.get_latest_horizon_outputs_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if latest:
            base = str(latest["horizon_output_base"])
            step = float(latest["step"])
            outputs = [str(x) for x in (latest.get("outputs") or [])]

            _VALKEY_CACHE.set_horizon_context_for_session(
                user_id=user_id,
                session_id=session_id,
                location=str(latest.get("location") or ""),
                mapset=target_mapset,
                horizon_output_base=base,
                step=step,
                outputs=outputs,
            )
            logger.info(
                "resolved System horizon outputs from job_id=%s (base=%s step=%s outputs=%s..)",
                latest.get("job_id"), base, step, outputs[:3]
            )
            return base, step, outputs

        logger.warning(
            "horizon outputs not found (user_id=%s session_id=%s target_mapset=%s)",
            user_id, session_id, target_mapset
        )
        raise HTTPException(
            status_code=400,
            detail={
                "error": "horizon_not_found",
                "message": "No horizon outputs found for this session. Run r.horizon first.",
            },
        )

    def resolve_buildings_vector_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        fs_owner: str,
    ) -> str:
        target_mapset = f"session_{session_id}"

        base_name: Optional[str] = None
        source_data = self.repository.get_latest_buildings_vector_basename_for_session(
            user_id=user_id,
            session_id=session_id,
        )
        if source_data:
            base_name = str(source_data.get("base_name") or "").strip()
            source = str(source_data.get("source") or "").strip()
            if source == "upload_import_real_dsm":
                logger.info(
                    "system8: found buildings_vector from upload_import_real_dsm job_id=%s: %s",
                    source_data.get("job_id"),
                    base_name,
                )
            elif source == "upload_import_vector":
                logger.info(
                    "system8: found v.import output from upload_import_vector job_id=%s: %s",
                    source_data.get("job_id"),
                    base_name,
                )

        if not base_name:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "buildings_vector_not_found",
                    "message": "No building footprint vector found for this session.",
                },
            )

        # Prefer enriched versions if present
        candidates: List[str] = []
        if base_name.endswith("_input"):
            candidates.append(base_name.replace("_input", "_input_attrs"))
        candidates.append(f"{base_name}_attrs")
        candidates.append(base_name)

        seen: set[str] = set()
        candidates = [c for c in candidates if not (c in seen or seen.add(c))]

        existing = self._list_vectors_in_mapset(location=location, mapset=target_mapset, owner=fs_owner)

        for cand in candidates:
            if cand in existing:
                logger.info(
                    "system8: resolved buildings vector in mapset: %s (location=%s mapset=%s fs_owner=%s)",
                    cand, location, target_mapset, fs_owner
                )
                return cand

        raise HTTPException(
            status_code=400,
            detail={
                "error": "buildings_vector_missing_in_mapset",
                "message": f"Resolved candidate(s) not found in GRASS mapset. Tried: {candidates}",
            },
        )

    @staticmethod
    def _list_vectors_in_mapset(*, location: str, mapset: str, owner: str) -> Set[str]:
        proc = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["g.list", "type=vector"],
            check=False,
        )

        if proc.returncode != 0:
            logger.error(
                "Failed to list vectors in mapset (location=%s mapset=%s owner=%s). STDERR=%s",
                location, mapset, owner, proc.stderr.strip()
            )
            raise RuntimeError(
                "Failed to list vectors in mapset.\n"
                f"STDOUT:\n{proc.stdout}\n\nSTDERR:\n{proc.stderr}"
            )

        names: Set[str] = set()
        for line in proc.stdout.splitlines():
            s = line.strip()
            if not s:
                continue
            # g.list usually prints one name per line; but keep split() just in case
            for part in s.split():
                if part:
                    names.add(part)
                    names.add(part.split("@", 1)[0])

        logger.info(
            "Listed %s vector(s) in mapset (location=%s mapset=%s owner=%s): sample=%s",
            len(names), location, mapset, owner, sorted(list(names))[:5]
        )
        return names


class PointsStaticParquetRunner:
    """Run GRASS and parquet support flow for points-static parquet workflow."""

    def run_grass_python(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        payload: Dict[str, Any],
    ) -> str:
        """
        Run a python snippet inside GRASS mapset context in the Actinia container.
        Returns stdout.

        Notes:
        - phase: static | timeseries | all
        - Ensures timeseries CSVs include timestamp_clear column.
        - Keeps region driven by input DSM.
        - point_id generation is done via sqlite3 directly (no db.execute / no $MAP issue).
        """
        workspace_tmp_root = str(settings.WORKSPACE_TMP_CONTAINER_ROOT or "").strip()
        if not workspace_tmp_root:
            raise RuntimeError("WORKSPACE_TMP_CONTAINER_ROOT is not set.")

        base_tmp_dir = f"{workspace_tmp_root.rstrip('/')}/{str(location).strip('/')}/{str(mapset).strip('/')}"

        payload = dict(payload or {})
        phase = (str(payload.get("phase") or "all")).strip().lower()

        if phase in ("static", "all") and not (payload.get("out_csv") or "").strip():
            payload["out_csv"] = f"{base_tmp_dir}/points_static.csv"

        if phase in ("timeseries", "all") and not (payload.get("out_dir_timeseries") or "").strip():
            payload["out_dir_timeseries"] = f"{base_tmp_dir}/timeseries"

        payload["tmp_dir"] = base_tmp_dir

        runner_code = self._build_runner_code(payload=payload)

        logger.info(
            "system8: running GRASS runner (owner=%s location=%s mapset=%s)",
            owner, location, mapset,
        )
        proc = _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["python3", "-c", runner_code],
            check=False,
            ensure_container_dirs=[base_tmp_dir],
        )

        if proc.returncode != 0:
            raise RuntimeError(
                "GRASS runner failed in container.\n"
                f"STDOUT:\n{proc.stdout}\n\nSTDERR:\n{proc.stderr}"
            )

        return proc.stdout or ""

    def run_static_phase(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        buildings_vec: str,
        slope_r: str,
        aspect_r: str,
        horizon_rasters: List[str],
        csv_path_container: str,
    ) -> str:
        payload_static = {
            "location": location,
            "mapset": mapset,
            "region_dsm": input_dsm_raster,
            "smoothed_dsm": smoothed_dsm,
            "buildings_vector": buildings_vec,
            "roof_mask": "roof_mask",
            "roof_points": "roof_points",
            "slope_raster": slope_r,
            "aspect_raster": aspect_r,
            "horizon_rasters": horizon_rasters,
            "out_csv": csv_path_container,
            "phase": "static",
        }
        return self.run_grass_python(
            location=location,
            mapset=mapset,
            owner=owner,
            payload=payload_static,
        )

    def run_timeseries_phase(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        input_dsm_raster: str,
        smoothed_dsm: str,
        buildings_vec: str,
        slope_r: str,
        aspect_r: str,
        horizon_rasters: List[str],
        ts_dir_container: str,
        timeseries_mode: str,
        timeseries_nprocs_requested: int,
        rsun_days: List[int],
        rsun_start_min: int,
        rsun_end_min: int,
        rsun_step_min: int,
    ) -> str:
        payload_ts = {
            "location": location,
            "mapset": mapset,
            "region_dsm": input_dsm_raster,
            "smoothed_dsm": smoothed_dsm,
            "buildings_vector": buildings_vec,
            "roof_mask": "roof_mask",
            "roof_points": "roof_points",
            "slope_raster": slope_r,
            "aspect_raster": aspect_r,
            "horizon_rasters": horizon_rasters,
            "phase": "timeseries",
            "out_dir_timeseries": ts_dir_container,
            "timeseries_mode": timeseries_mode,
            "timeseries_nprocs_requested": timeseries_nprocs_requested,
            "rsun_days": rsun_days,
            "rsun_start_min": rsun_start_min,
            "rsun_end_min": rsun_end_min,
            "rsun_step_min": rsun_step_min,
        }
        return self.run_grass_python(
            location=location,
            mapset=mapset,
            owner=owner,
            payload=payload_ts,
        )

    @staticmethod
    def parse_timeseries_stdout(*, stdout: str) -> Dict[str, Any]:
        ts_nprocs_requested: Optional[int] = None
        ts_nprocs_effective: Optional[int] = None
        day_files: Dict[str, str] = {}

        if stdout:
            for line in stdout.splitlines():
                line = line.strip()
                if line.startswith("TIMESERIES_NPROCS_REQUESTED="):
                    try:
                        ts_nprocs_requested = int(line.split("=", 1)[1])
                    except Exception:
                        pass
                    continue
                if line.startswith("TIMESERIES_NPROCS_EFFECTIVE="):
                    try:
                        ts_nprocs_effective = int(line.split("=", 1)[1])
                    except Exception:
                        pass
                    continue
                if line.startswith("TIMESERIES_FILES="):
                    try:
                        day_files = json.loads(line.split("=", 1)[1])
                    except Exception:
                        day_files = {}
                    continue

        return {
            "timeseries_nprocs_requested": ts_nprocs_requested,
            "timeseries_nprocs_effective": ts_nprocs_effective,
            "day_files": day_files,
        }

    @staticmethod
    def _build_runner_code(*, payload: Dict[str, Any]) -> str:
        return textwrap.dedent(
            """
            import json
            import os
            import shutil
            import sqlite3
            import multiprocessing as mp
            import grass.script as gs
            from grass.script import setup as gsetup

            def _build_timeslots(days, start_min, end_min, step_min):
                out = []
                for doy in days:
                    m = start_min
                    while m <= end_min:
                        hh = m // 60
                        mm = m % 60
                        hh_s = f"{hh:02d}"
                        mm_s = f"{mm:02d}"
                        label = f"{hh_s}_{mm_s}"
                        ts = f"{doy}_{hh_s}-{mm_s}"
                        out.append({
                            "timestamp_clear": ts,
                            "beam": f"beam_{doy}_{label}",
                            "diff": f"diff_{doy}_{label}",
                        })
                        m += step_min
                return out

            def _raster_exists(name: str) -> bool:
                try:
                    ff = gs.find_file(name, element="cell")
                    return bool(ff and ff.get("name"))
                except Exception:
                    return False

            def _vector_exists(name: str) -> bool:
                try:
                    ff = gs.find_file(name, element="vector")
                    return bool(ff and ff.get("name"))
                except Exception:
                    return False

            def _append_csv_with_ts(src_path: str, dst_path: str, ts: str, write_header: bool):
                with open(src_path, "r", encoding="utf-8") as fsrc:
                    lines = fsrc.readlines()
                if not lines:
                    return

                header = lines[0].rstrip("\\n")
                data_lines = lines[1:]

                out_lines = []
                if write_header:
                    out_lines.append(header + ",timestamp_clear\\n")

                for ln in data_lines:
                    ln = ln.rstrip("\\n")
                    if not ln:
                        continue
                    out_lines.append(ln + f",{ts}\\n")

                with open(dst_path, "a", encoding="utf-8") as fdst:
                    fdst.writelines(out_lines)

            def _get_table(vec_name: str) -> str:
                try:
                    vdb = gs.vector_db(vec_name)
                    if 1 in vdb and isinstance(vdb[1], dict):
                        return (vdb[1].get("table") or "").strip()
                except Exception:
                    pass
                return ""

            def _get_sqlite_db_path(gisdbase: str, location: str, mapset: str, vec_name: str) -> str:
                return os.path.join(gisdbase, location, mapset, "vector", vec_name, "sqlite.db")

            def _ensure_point_id_via_sqlite(db_path: str, table: str):
                if not os.path.exists(db_path):
                    raise Exception(f"sqlite.db not found for vector: {db_path}")

                conn = sqlite3.connect(db_path)
                try:
                    cur = conn.cursor()
                    cur.execute(f"PRAGMA table_info({table});")
                    cols = [r[1] for r in cur.fetchall()]
                    if "point_id" not in cols:
                        cur.execute(f"ALTER TABLE {table} ADD COLUMN point_id INTEGER;")

                    cur.execute(f"SELECT cat FROM {table} ORDER BY cat;")
                    cats = [r[0] for r in cur.fetchall()]

                    cur.execute("BEGIN;")
                    i = 1
                    for cat in cats:
                        cur.execute(f"UPDATE {table} SET point_id=? WHERE cat=?;", (i, cat))
                        i += 1
                    cur.execute("COMMIT;")

                    cur.execute(f"SELECT COUNT(*) FROM {table} WHERE point_id IS NULL;")
                    null_cnt = int(cur.fetchone()[0] or 0)
                    if null_cnt > 0:
                        raise Exception(f"point_id generation failed: {null_cnt} NULLs remain")
                finally:
                    conn.close()

            # Time steps sampled per r.what call (2 rasters each). One call reads the
            # points once, so batching is ~70x faster than v.what.rast per raster,
            # which rewrote every point's row in the SQLite table each time.
            RWHAT_TIMESTEPS_PER_CALL = 8
            RWHAT_POINT_CACHE = 20000

            def _worker_day_parallel(args):
                p, day, items, worker_idx = args
                day_s = str(day)

                gsetup.init(p["gisdbase"], p["location"], p["mapset"])
                gs.use_temp_region()

                base_vec = str(p["roof_points"])
                out_dir = str(p["out_dir_timeseries"])
                tmp_dir = str(p["tmp_dir"])
                region_dsm = str(p.get("region_dsm") or p["smoothed_dsm"])

                tmp_csv = os.path.join(tmp_dir, f"_tmp_ts_{day_s}_{int(worker_idx):02d}.csv")
                out_day = os.path.join(out_dir, f"ts_day_{day_s}.csv")
                part_paths = []

                written_rows = 0
                try:
                    gs.run_command("g.region", raster=region_dsm, align=region_dsm, flags="a", quiet=True)

                    if os.path.exists(out_day):
                        os.remove(out_day)

                    day_rasters = set()
                    for pat in (f"beam_{day_s}_*", f"diff_{day_s}_*"):
                        try:
                            listed = gs.read_command("g.list", type="raster", pattern=pat, quiet=True) or ""
                        except Exception:
                            listed = ""
                        for ln in listed.splitlines():
                            nm = (ln or "").strip()
                            if not nm:
                                continue
                            day_rasters.add(nm)
                            day_rasters.add(nm.split("@", 1)[0])

                    valid = []
                    for it in items:
                        ts = str(it.get("timestamp_clear") or "").strip()
                        beam_r = str(it.get("beam") or "").strip()
                        diff_r = str(it.get("diff") or "").strip()
                        if not ts or not beam_r or not diff_r:
                            continue
                        if day_rasters:
                            if (beam_r not in day_rasters) or (diff_r not in day_rasters):
                                continue
                        elif not _raster_exists(beam_r) or not _raster_exists(diff_r):
                            continue
                        valid.append((ts, beam_r, diff_r))

                    if not valid:
                        return {"day": day_s, "path": "", "written_rows": 0}

                    # r.what -v reports each point's category; point_id was assigned per cat.
                    cat_to_pid = {}
                    pid_csv = gs.read_command(
                        "v.db.select", map=base_vec, columns="cat,point_id", format="csv", quiet=True
                    ) or ""
                    for ln in pid_csv.splitlines()[1:]:
                        cat_s, sep, pid_s = ln.partition(",")
                        if sep and pid_s.strip():
                            cat_to_pid[cat_s.strip()] = pid_s.strip()

                    # Same CSV as before: header, then all points of one time step after
                    # another (the parquet writer splits chunks by timestamp_clear).
                    with open(out_day, "w", encoding="utf-8") as fout:
                        fout.write("point_id,beam_clear,diff_clear,timestamp_clear\\n")
                        for start in range(0, len(valid), RWHAT_TIMESTEPS_PER_CALL):
                            batch = valid[start:start + RWHAT_TIMESTEPS_PER_CALL]
                            n = len(batch)
                            maps = [b for _, b, _ in batch] + [d for _, _, d in batch]
                            gs.run_command(
                                "r.what",
                                flags="v",
                                map=",".join(maps),
                                points=base_vec,
                                separator="comma",
                                null_value="",
                                output=tmp_csv,
                                cache=RWHAT_POINT_CACHE,
                                overwrite=True,
                                quiet=True,
                            )

                            # r.what lines: cat,x,y,site,<n beam values>,<n diff values>
                            part_paths = [f"{tmp_csv}.{i}" for i in range(n)]
                            parts = [open(pp, "w", encoding="utf-8") for pp in part_paths]
                            unknown_cats = 0
                            try:
                                with open(tmp_csv, "r", encoding="utf-8") as fin:
                                    for ln in fin:
                                        f = ln.rstrip("\\n").split(",")
                                        pid = cat_to_pid.get(f[0])
                                        if pid is None:
                                            unknown_cats += 1
                                            continue
                                        vals = f[4:]
                                        for i in range(n):
                                            parts[i].write(f"{pid},{vals[i]},{vals[n + i]},{batch[i][0]}\\n")
                            finally:
                                for fh in parts:
                                    fh.close()
                            if unknown_cats:
                                raise Exception(
                                    f"r.what returned {unknown_cats} points without point_id (day {day_s})"
                                )

                            for pp in part_paths:
                                with open(pp, "r", encoding="utf-8") as fpart:
                                    shutil.copyfileobj(fpart, fout)
                                os.remove(pp)
                            part_paths = []
                            written_rows += n

                    return {"day": day_s, "path": out_day, "written_rows": written_rows}
                finally:
                    for pp in [tmp_csv] + part_paths:
                        try:
                            if os.path.exists(pp):
                                os.remove(pp)
                        except Exception:
                            pass
                    try:
                        gs.del_temp_region()
                    except Exception:
                        pass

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

                gisdbase = str(gisdbase).strip()
                location = str(location).strip()
                mapset = str(mapset).strip()
                if not gisdbase or not location or not mapset:
                    raise RuntimeError(
                        f"Invalid GRASS runtime env: GISDBASE={gisdbase!r} LOCATION_NAME={location!r} MAPSET={mapset!r}"
                    )

                gsetup.init(gisdbase, location, mapset)

                phase = (p.get("phase") or "all").strip().lower()

                smoothed = p["smoothed_dsm"]
                region_dsm = p.get("region_dsm") or smoothed
                buildings_vec = p["buildings_vector"]
                roof_mask = p["roof_mask"]
                roof_points = p["roof_points"]
                slope_r = p["slope_raster"]
                aspect_r = p["aspect_raster"]
                horizon_rasters = p["horizon_rasters"]

                out_csv = (p.get("out_csv") or "").strip()
                out_dir_timeseries = (p.get("out_dir_timeseries") or "").strip()

                tmp_dir = (p.get("tmp_dir") or "/tmp").strip()
                os.makedirs(tmp_dir, exist_ok=True)

                rsun_days = p.get("rsun_days") or []
                rsun_start_min = int(p.get("rsun_start_min") or 0)
                rsun_end_min = int(p.get("rsun_end_min") or 0)
                rsun_step_min = int(p.get("rsun_step_min") or 15)
                try:
                    timeseries_nprocs_requested = int(p.get("timeseries_nprocs_requested") or 1)
                except Exception:
                    timeseries_nprocs_requested = 1

                timeslots = []
                if (phase in ("timeseries", "all")) and out_dir_timeseries and rsun_days and rsun_end_min >= rsun_start_min and rsun_step_min > 0:
                    timeslots = _build_timeslots(rsun_days, rsun_start_min, rsun_end_min, rsun_step_min)

                p["gisdbase"] = gisdbase
                p["location"] = location
                p["mapset"] = mapset
                p["tmp_dir"] = tmp_dir
                p["out_dir_timeseries"] = out_dir_timeseries
                p["region_dsm"] = region_dsm
                p["roof_points"] = roof_points
                p["timeseries_nprocs_requested"] = max(1, timeseries_nprocs_requested)

                if phase in ("static", "all"):
                    if not out_csv:
                        raise Exception("phase=static requires out_csv")
                    os.makedirs(os.path.dirname(out_csv), exist_ok=True)

                if phase in ("timeseries", "all") and out_dir_timeseries:
                    os.makedirs(out_dir_timeseries, exist_ok=True)

                gs.run_command("g.region", raster=region_dsm, flags="ap", overwrite=True, quiet=True)

                if phase in ("static", "all"):
                    if not _raster_exists(roof_mask):
                        gs.run_command(
                            "v.to.rast",
                            input=buildings_vec,
                            output=roof_mask,
                            use="val",
                            value=1,
                            overwrite=True,
                            quiet=True,
                        )

                    if not _vector_exists(roof_points):
                        gs.run_command(
                            "r.to.vect",
                            input=roof_mask,
                            output=roof_points,
                            type="point",
                            overwrite=True,
                            quiet=True,
                        )

                    if not _vector_exists(roof_points):
                        raise Exception("roof_points was not created (vector missing)")

                    table = _get_table(roof_points)
                    if not table:
                        try:
                            gs.run_command("v.db.addtable", map=roof_points, layer=1, quiet=True)
                        except Exception:
                            pass
                        table = _get_table(roof_points)

                    if not table:
                        raise Exception("roof_points has no attribute table connection (missing table).")

                    db_path = _get_sqlite_db_path(gisdbase, location, mapset, roof_points)
                    _ensure_point_id_via_sqlite(db_path, table)

                    gs.run_command("v.to.db", map=roof_points, option="coor", columns="x,y", overwrite=True, quiet=True)

                    for col, typ in [("slope", "double precision"), ("aspect", "double precision")]:
                        try:
                            gs.run_command("v.db.addcolumn", map=roof_points, columns=f"{col} {typ}", quiet=True)
                        except Exception:
                            pass

                    gs.run_command("v.what.rast", map=roof_points, raster=slope_r, column="slope", overwrite=True, quiet=True)
                    gs.run_command("v.what.rast", map=roof_points, raster=aspect_r, column="aspect", overwrite=True, quiet=True)

                    for hr in horizon_rasters:
                        m = hr.rsplit("_", 1)[-1]
                        col = f"h{m}"
                        try:
                            gs.run_command("v.db.addcolumn", map=roof_points, columns=f"{col} double precision", quiet=True)
                        except Exception:
                            pass
                        gs.run_command("v.what.rast", map=roof_points, raster=hr, column=col, overwrite=True, quiet=True)
                else:
                    if not _vector_exists(roof_points):
                        raise Exception(
                            "phase=timeseries requires existing roof_points vector. "
                            "Run static phase first in the same mapset."
                        )
                    table = _get_table(roof_points)
                    if not table:
                        raise Exception(
                            "phase=timeseries requires roof_points table with point_id. "
                            "Run static phase first in the same mapset."
                        )
                    db_path = _get_sqlite_db_path(gisdbase, location, mapset, roof_points)
                    _ensure_point_id_via_sqlite(db_path, table)

                if phase in ("static", "all"):
                    cols = ["point_id","x","y","slope","aspect"] + [f"h{hr.rsplit('_',1)[-1]}" for hr in horizon_rasters]
                    gs.run_command(
                        "v.db.select",
                        map=roof_points,
                        format="csv",
                        columns=",".join(cols),
                        file=out_csv,
                        overwrite=True,
                        quiet=True,
                    )
                    print(out_csv)
                    if phase == "static":
                        return

                timeseries_mode = (p.get("timeseries_mode") or "per_day").strip()

                if (phase in ("timeseries", "all")) and timeslots and out_dir_timeseries:
                    try:
                        gs.run_command("v.db.addcolumn", map=roof_points, columns="beam_clear double precision", quiet=True)
                    except Exception:
                        pass
                    try:
                        gs.run_command("v.db.addcolumn", map=roof_points, columns="diff_clear double precision", quiet=True)
                    except Exception:
                        pass

                    tmp_csv = os.path.join(tmp_dir, "_tmp_ts.csv")

                    if timeseries_mode == "per_timestamp":
                        for it in timeslots:
                            ts = it.get("timestamp_clear") or ""
                            beam_r = it.get("beam") or ""
                            diff_r = it.get("diff") or ""
                            if not ts or not beam_r or not diff_r:
                                continue
                            if not _raster_exists(beam_r) or not _raster_exists(diff_r):
                                continue

                            out_csv_ts = os.path.join(out_dir_timeseries, f"ts_{ts}.csv")

                            gs.run_command("v.what.rast", map=roof_points, raster=beam_r, column="beam_clear", overwrite=True, quiet=True)
                            gs.run_command("v.what.rast", map=roof_points, raster=diff_r, column="diff_clear", overwrite=True, quiet=True)

                            gs.run_command(
                                "v.db.select",
                                map=roof_points,
                                format="csv",
                                columns="point_id,beam_clear,diff_clear",
                                file=tmp_csv,
                                overwrite=True,
                                quiet=True,
                            )

                            if os.path.exists(out_csv_ts):
                                os.remove(out_csv_ts)
                            _append_csv_with_ts(tmp_csv, out_csv_ts, ts, write_header=True)

                        print("TIMESERIES_MODE=per_timestamp")

                    elif timeseries_mode == "single_file":
                        out_all = os.path.join(out_dir_timeseries, "ts_all.csv")
                        if os.path.exists(out_all):
                            os.remove(out_all)

                        wrote_header = False
                        for it in timeslots:
                            ts = it.get("timestamp_clear") or ""
                            beam_r = it.get("beam") or ""
                            diff_r = it.get("diff") or ""
                            if not ts or not beam_r or not diff_r:
                                continue
                            if not _raster_exists(beam_r) or not _raster_exists(diff_r):
                                continue

                            gs.run_command("v.what.rast", map=roof_points, raster=beam_r, column="beam_clear", overwrite=True, quiet=True)
                            gs.run_command("v.what.rast", map=roof_points, raster=diff_r, column="diff_clear", overwrite=True, quiet=True)

                            gs.run_command(
                                "v.db.select",
                                map=roof_points,
                                format="csv",
                                columns="point_id,beam_clear,diff_clear",
                                file=tmp_csv,
                                overwrite=True,
                                quiet=True,
                            )

                            _append_csv_with_ts(tmp_csv, out_all, ts, write_header=(not wrote_header))
                            wrote_header = True

                        print(out_all)

                    else:
                        day_to_items = {}
                        for it in timeslots:
                            ts = str(it.get("timestamp_clear") or "").strip()
                            beam_r = str(it.get("beam") or "").strip()
                            diff_r = str(it.get("diff") or "").strip()
                            if not ts or not beam_r or not diff_r:
                                continue
                            doy = str(ts).split("_", 1)[0]
                            day_to_items.setdefault(doy, []).append(
                                {"timestamp_clear": ts, "beam": beam_r, "diff": diff_r}
                            )

                        day_keys = sorted(day_to_items.keys())
                        requested = max(1, int(p.get("timeseries_nprocs_requested") or 1))
                        cpu = os.cpu_count() or 1
                        usable = max(1, cpu - 2)
                        nprocs_effective = max(1, min(requested, usable, max(1, len(day_keys))))

                        worker_args = []
                        for idx, day in enumerate(day_keys, start=1):
                            worker_args.append((p, day, day_to_items[day], idx))

                        results = []
                        if worker_args:
                            with mp.Pool(processes=nprocs_effective) as pool:
                                results = pool.map(_worker_day_parallel, worker_args)

                        day_to_file = {}
                        for r in results:
                            day = str(r.get("day") or "").strip()
                            path = str(r.get("path") or "").strip()
                            if day and path:
                                day_to_file[day] = path

                        print("TIMESERIES_NPROCS_REQUESTED=" + str(requested))
                        print("TIMESERIES_NPROCS_EFFECTIVE=" + str(nprocs_effective))
                        print("TIMESERIES_FILES=" + json.dumps(day_to_file))

            p = json.loads(r'''__PAYLOAD__''')
            run(p)
            """
        ).lstrip().replace("__PAYLOAD__", json.dumps(payload))
