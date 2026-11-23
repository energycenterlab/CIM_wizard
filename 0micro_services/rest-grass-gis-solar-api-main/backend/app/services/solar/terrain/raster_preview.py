from __future__ import annotations

import base64
import io
import logging
import os
import re
from typing import Any, Dict, List, Tuple

from fastapi import HTTPException
from PIL import Image
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService
from backend.app.utils.actinia_runner import ActiniaRunner
from backend.app.utils.geodata import to_container_path

logger = logging.getLogger(__name__)
_VALKEY_CACHE = ValkeyCacheService()
_ACTINIA_RUNNER = ActiniaRunner()

# Web map previews don't need native raster resolution — a user-uploaded DSM can be
# thousands of pixels across and take 10+ seconds to render/transfer at full size,
# which is slow enough to be vulnerable to any transient network hiccup. Downsample
# anything larger than this on the longer side before returning it.
_MAX_PREVIEW_DIM_PX = 1600


def _downsample_png_bytes(data: bytes, *, max_dim: int = _MAX_PREVIEW_DIM_PX) -> bytes:
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            longest = max(width, height)
            if longest <= max_dim:
                return data

            scale = max_dim / float(longest)
            new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
            resized = img.resize(new_size, Image.LANCZOS)

            out = io.BytesIO()
            resized.save(out, format="PNG")
            return out.getvalue()
    except Exception as exc:
        logger.warning("PNG downsample failed, returning original image: %s", exc)
        return data

_VALID_LAYERS = ("dsm", "smoothed_dsm", "slope", "aspect", "horizon", "beam", "diff")

_COLOR_TABLE_BY_LAYER = {
    "dsm": "elevation",
    "smoothed_dsm": "elevation",
    "slope": "slope",
    "aspect": "aspectcolr",
    "horizon": "bcyr",
    "beam": "bcyr",
    "diff": "bcyr",
}

# beam_<day>_<HH>_<MM> / diff_<day>_<HH>_<MM> — deterministic naming from rsun_hourly_support.py.
_RSUN_RASTER_NAME_RE = re.compile(r"^(beam|diff)_\d{1,3}_\d{2}_\d{2}$")

# Maps a UI layer name to the key used in the cached slope/aspect session context.
_SLOPE_ASPECT_CONTEXT_KEY_BY_LAYER = {
    "smoothed_dsm": "smoothed_dsm",
    "slope": "slope_raster",
    "aspect": "aspect_raster",
}


class RasterPreviewService:
    """Render a terrain raster (DSM / smoothed DSM / slope / aspect) to a colorized PNG with WGS84 bounds."""

    def run(
        self,
        *,
        db: Session,
        user_id: int,
        session_id: int,
        actinia_owner: str,
        layer: str,
        raster: str | None = None,
    ) -> Dict[str, Any]:
        layer = (layer or "").strip().lower()
        if layer not in _VALID_LAYERS:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_layer",
                    "message": f"layer must be one of {_VALID_LAYERS}; got {layer!r}",
                },
            )

        if not actinia_owner or not str(actinia_owner).strip():
            raise HTTPException(
                status_code=401,
                detail={"error": "owner_missing", "message": "actinia_owner is required"},
            )

        location, mapset, raster_name = self._resolve_raster(
            user_id=user_id,
            session_id=session_id,
            layer=layer,
            raster=raster,
        )

        # Horizon and beam/diff rasters are computed over the full DSM bounding rectangle
        # (ground + buildings), unlike slope/aspect which are only valid over the building
        # footprints. For the preview, mask them to the same footprint so it visually matches
        # the other layers.
        footprint_mask_raster = None
        if layer in ("horizon", "beam", "diff"):
            footprint_mask_raster = self._resolve_footprint_mask_raster(
                user_id=user_id, session_id=session_id
            )

        self._apply_color_table(
            location=location,
            mapset=mapset,
            owner=actinia_owner,
            raster_name=raster_name,
            layer=layer,
        )

        bounds = self._compute_wgs84_bounds(
            location=location,
            mapset=mapset,
            owner=actinia_owner,
            raster_name=raster_name,
        )

        png_bytes = self._render_png(
            location=location,
            mapset=mapset,
            owner=actinia_owner,
            session_id=session_id,
            raster_name=raster_name,
            layer=layer,
            footprint_mask_raster=footprint_mask_raster,
        )

        logger.info(
            "raster-preview rendered (layer=%s raster=%s location=%s mapset=%s bytes=%s)",
            layer,
            raster_name,
            location,
            mapset,
            len(png_bytes),
        )

        return {
            "status": "ok",
            "message": f"Rendered preview for layer={layer} raster={raster_name}",
            "location": location,
            "mapset": mapset,
            "layer": layer,
            "raster": raster_name,
            "bounds": bounds,
            "png_base64": base64.b64encode(png_bytes).decode("ascii"),
        }

    def _resolve_raster(
        self, *, user_id: int, session_id: int, layer: str, raster: str | None
    ) -> Tuple[str, str, str]:
        if layer == "dsm":
            ctx = _VALKEY_CACHE.get_dsm_context_for_session(user_id=user_id, session_id=session_id)
            if not ctx:
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "dsm_context_not_found",
                        "message": "No DSM found for this session. Run Step 0 (Upload DSM) first.",
                    },
                )
            return ctx["location"], ctx["mapset"], ctx["dsm_raster"]

        if layer == "horizon":
            return self._resolve_horizon_raster(user_id=user_id, session_id=session_id, raster=raster)

        if layer in ("beam", "diff"):
            return self._resolve_rsun_raster(user_id=user_id, session_id=session_id, layer=layer, raster=raster)

        ctx = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "slope_aspect_context_not_found",
                    "message": "No smoothed DSM/slope/aspect found for this session. Run Step 1 (Slope & Aspect) first.",
                },
            )
        context_key = _SLOPE_ASPECT_CONTEXT_KEY_BY_LAYER[layer]
        return ctx["location"], ctx["mapset"], ctx[context_key]

    @staticmethod
    def _resolve_horizon_raster(
        *, user_id: int, session_id: int, raster: str | None
    ) -> Tuple[str, str, str]:
        ctx = _VALKEY_CACHE.get_horizon_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "horizon_context_not_found",
                    "message": "No horizon outputs found for this session. Run Step 2 (Horizon Computation) first.",
                },
            )

        outputs = [str(o) for o in (ctx.get("outputs") or [])]
        raster = (raster or "").strip()
        if not raster:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "raster_required",
                    "message": f"layer=horizon requires a 'raster' query param, one of: {outputs}",
                },
            )
        if raster not in outputs:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unknown_horizon_raster",
                    "message": f"raster={raster!r} is not one of this session's horizon outputs: {outputs}",
                },
            )
        return ctx["location"], ctx["mapset"], raster

    @staticmethod
    def _resolve_rsun_raster(
        *, user_id: int, session_id: int, layer: str, raster: str | None
    ) -> Tuple[str, str, str]:
        # Step 3 (solar radiation) doesn't cache an outputs list — beam_<day>_<HH>_<MM> /
        # diff_<day>_<HH>_<MM> are deterministic from the fixed 12-day x 73-time-step schedule,
        # so location/mapset are resolved from the same session context as the other terrain
        # layers, and the raster name itself is validated by shape instead of a stored list.
        raster = (raster or "").strip()
        if not raster:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "raster_required",
                    "message": f"layer={layer} requires a 'raster' query param, e.g. {layer}_162_12_00.",
                },
            )
        if not raster.startswith(f"{layer}_") or not _RSUN_RASTER_NAME_RE.match(raster):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_rsun_raster_name",
                    "message": f"raster={raster!r} does not match the expected {layer}_<day>_<HH>_<MM> format.",
                },
            )

        ctx = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "slope_aspect_context_not_found",
                    "message": "No session context found. Run Step 1 (Slope & Aspect) and Step 3 (Solar Radiation) first.",
                },
            )
        return ctx["location"], ctx["mapset"], raster

    @staticmethod
    def _resolve_footprint_mask_raster(*, user_id: int, session_id: int) -> str | None:
        """Best-effort lookup of the smoothed DSM to use as a footprint mask. Returns None if unavailable."""
        ctx = _VALKEY_CACHE.get_slope_aspect_context_for_session(user_id=user_id, session_id=session_id)
        if not ctx:
            return None
        return ctx.get("smoothed_dsm") or None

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

    def _apply_color_table(self, *, location: str, mapset: str, owner: str, raster_name: str, layer: str) -> None:
        color = _COLOR_TABLE_BY_LAYER[layer]
        _ACTINIA_RUNNER.grass_exec(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["r.colors", f"map={raster_name}", f"color={color}"],
            check=True,
        )

    def _compute_wgs84_bounds(self, *, location: str, mapset: str, owner: str, raster_name: str) -> Dict[str, float]:
        region_stdout = self._run_command_stdout(
            location=location,
            mapset=mapset,
            owner=owner,
            args=["g.region", f"raster={raster_name}", "-g"],
        )
        region = self._parse_region_kv(region_stdout)
        missing = [k for k in ("n", "s", "e", "w") if k not in region]
        if missing:
            raise RuntimeError(
                f"g.region output missing {missing} for raster={raster_name}\nstdout:\n{region_stdout}"
            )

        # m.proj's `coordinates=` takes a single x,y pair per call — reproject each corner separately.
        lon_w, lat_s = self._reproject_point_to_wgs84(
            location=location, mapset=mapset, owner=owner, x=region["w"], y=region["s"],
        )
        lon_e, lat_n = self._reproject_point_to_wgs84(
            location=location, mapset=mapset, owner=owner, x=region["e"], y=region["n"],
        )

        return {
            "south": min(lat_s, lat_n),
            "north": max(lat_s, lat_n),
            "west": min(lon_w, lon_e),
            "east": max(lon_w, lon_e),
        }

    def _reproject_point_to_wgs84(
        self, *, location: str, mapset: str, owner: str, x: float, y: float
    ) -> Tuple[float, float]:
        proj_stdout = self._run_command_stdout(
            location=location,
            mapset=mapset,
            owner=owner,
            args=[
                "m.proj",
                "-o",
                "-d",
                "separator=space",
                f"coordinates={x},{y}",
            ],
        )
        points = self._parse_proj_points(proj_stdout)
        if not points:
            raise RuntimeError(f"m.proj did not return a reprojected point for ({x}, {y}).\nstdout:\n{proj_stdout}")
        lon, lat = points[0]
        return lon, lat

    @staticmethod
    def _parse_region_kv(stdout: str) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for line in (stdout or "").splitlines():
            line = line.strip()
            if "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip().lower()
            if key not in ("n", "s", "e", "w"):
                continue
            try:
                out[key] = float(val.strip())
            except ValueError:
                continue
        return out

    @staticmethod
    def _parse_proj_points(stdout: str) -> List[Tuple[float, float]]:
        points: List[Tuple[float, float]] = []
        for line in (stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            parts = re.split(r"[,\s]+", line)
            parts = [p for p in parts if p]
            if len(parts) < 2:
                continue
            try:
                points.append((float(parts[0]), float(parts[1])))
            except ValueError:
                continue
        return points

    def _render_png(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        session_id: int,
        raster_name: str,
        layer: str,
        footprint_mask_raster: str | None = None,
    ) -> bytes:
        tmp_dir_host = os.path.join(
            settings.WORKSPACE_TMP_HOST_ROOT,
            f"session_{session_id}",
            "raster_preview",
        )
        os.makedirs(tmp_dir_host, exist_ok=True)
        # Use the raster name (not just `layer`) so distinct horizon-direction previews don't collide.
        png_host_path = os.path.join(tmp_dir_host, f"{raster_name}.png")
        png_container_path = to_container_path(
            png_host_path,
            settings.WORKSPACE_TMP_HOST_ROOT,
            settings.WORKSPACE_TMP_CONTAINER_ROOT,
        )

        export_raster = raster_name
        masked_tmp_raster: str | None = None
        if footprint_mask_raster and footprint_mask_raster != raster_name:
            masked_tmp_raster = f"{raster_name}_preview_mask_tmp"
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner,
                args=[
                    "r.mapcalc",
                    f"expression={masked_tmp_raster}=if(isnull({footprint_mask_raster}),null(),{raster_name})",
                    "--overwrite",
                ],
                check=True,
            )
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["r.colors", f"map={masked_tmp_raster}", f"color={_COLOR_TABLE_BY_LAYER[layer]}"],
                check=True,
            )
            export_raster = masked_tmp_raster

        try:
            _ACTINIA_RUNNER.grass_exec(
                location=location,
                mapset=mapset,
                owner=owner,
                args=["r.out.png", "-t", f"input={export_raster}", f"output={png_container_path}", "--overwrite"],
                check=True,
            )

            if not os.path.exists(png_host_path):
                raise RuntimeError(
                    "r.out.png did not produce the expected file on the shared workspace volume.\n"
                    f"expected_host_path={png_host_path}\n"
                    f"container_path={png_container_path}"
                )

            try:
                with open(png_host_path, "rb") as f:
                    data = f.read()
            finally:
                try:
                    os.remove(png_host_path)
                except OSError:
                    pass

            return _downsample_png_bytes(data)
        finally:
            if masked_tmp_raster:
                try:
                    _ACTINIA_RUNNER.grass_exec(
                        location=location,
                        mapset=mapset,
                        owner=owner,
                        args=["g.remove", "-f", "type=raster", f"name={masked_tmp_raster}"],
                        check=False,
                    )
                except Exception:
                    logger.warning("Failed to clean up temporary masked raster %s", masked_tmp_raster)
