from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

from backend.app.core.valkey_cache_backend import ValkeyCacheBackend


logger = logging.getLogger(__name__)

_DSM_CONTEXT_TTL_SEC = 24 * 60 * 60


class ValkeyCacheService:
    def __init__(self, backend: Optional[ValkeyCacheBackend] = None) -> None:
        self.backend = backend or ValkeyCacheBackend()

    def get_dsm_context_for_session(self, *, user_id: int, session_id: int) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.dsm_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "dsm_raster", "dsm_type")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for DSM context: %s", ex)
            return None

    def set_dsm_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        dsm_raster: str,
        dsm_type: str,
        buildings_vector: Optional[str] = None,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "dsm_raster": str(dsm_raster),
            "dsm_type": str(dsm_type),
            "buildings_vector": str(buildings_vector) if buildings_vector else None,
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.dsm_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for DSM context: %s", ex)

    def get_slope_aspect_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.slope_aspect_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "smoothed_dsm", "slope_raster", "aspect_raster")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for slope/aspect context: %s", ex)
            return None

    def set_slope_aspect_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        smoothed_dsm: str,
        slope_raster: str,
        aspect_raster: str,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "smoothed_dsm": str(smoothed_dsm),
            "slope_raster": str(slope_raster),
            "aspect_raster": str(aspect_raster),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.slope_aspect_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for slope/aspect context: %s", ex)

    def get_horizon_context_for_session(self, *, user_id: int, session_id: int) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.horizon_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "horizon_output_base", "step", "outputs")
            if any(payload.get(k) in (None, "") for k in required):
                return None

            outputs = payload.get("outputs")
            if not isinstance(outputs, list):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for horizon context: %s", ex)
            return None

    def set_horizon_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        horizon_output_base: str,
        step: float,
        outputs: list[str],
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "horizon_output_base": str(horizon_output_base),
            "step": float(step),
            "outputs": [str(x) for x in (outputs or [])],
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.horizon_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for horizon context: %s", ex)

    def get_points_static_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.points_static_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "parquet_path")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for points_static context: %s", ex)
            return None

    def set_points_static_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        parquet_path: str,
        timeseries_root: Optional[str] = None,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "parquet_path": str(parquet_path),
            "timeseries_root": str(timeseries_root or ""),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.points_static_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for points_static context: %s", ex)

    def get_suitable_areas_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.suitable_areas_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "parquet_path")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for suitable_areas context: %s", ex)
            return None

    def set_suitable_areas_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        parquet_path: str,
        include_geometry: Optional[bool] = None,
        effective_area_column: Optional[str] = None,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "parquet_path": str(parquet_path),
            "include_geometry": bool(include_geometry) if include_geometry is not None else None,
            "effective_area_column": str(effective_area_column or ""),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.suitable_areas_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for suitable_areas context: %s", ex)

    def get_area_clearsky_means_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.area_clearsky_means_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("location", "mapset", "out_dir")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for area_clearsky_means context: %s", ex)
            return None

    def set_area_clearsky_means_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        location: str,
        mapset: str,
        out_dir: str,
        partitions_processed: Optional[int] = None,
        rows_written_total: Optional[int] = None,
        finalized_areas: Optional[int] = None,
        mapping_cache_path: Optional[str] = None,
        mapping_cache_signature: Optional[str] = None,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "location": str(location),
            "mapset": str(mapset),
            "out_dir": str(out_dir),
            "partitions_processed": int(partitions_processed) if partitions_processed is not None else None,
            "rows_written_total": int(rows_written_total) if rows_written_total is not None else None,
            "finalized_areas": int(finalized_areas) if finalized_areas is not None else None,
            "mapping_cache_path": str(mapping_cache_path or ""),
            "mapping_cache_signature": str(mapping_cache_signature or ""),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.area_clearsky_means_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for area_clearsky_means context: %s", ex)

    def get_validation_weather_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.validation_weather_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("weather_host_path", "column_map", "time_col_real")
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for validation weather context: %s", ex)
            return None

    def set_validation_weather_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        weather_host_path: str,
        column_map: Dict[str, str],
        time_col_real: str,
        timezone: str,
        timestamp_format: Optional[str],
        row_count: int,
        first_timestamp: str,
        last_timestamp: str,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "weather_host_path": str(weather_host_path),
            "column_map": {str(k): str(v) for k, v in (column_map or {}).items()},
            "time_col_real": str(time_col_real),
            "timezone": str(timezone),
            "timestamp_format": (
                str(timestamp_format)
                if timestamp_format
                else None
            ),
            "row_count": int(row_count),
            "first_timestamp": str(first_timestamp),
            "last_timestamp": str(last_timestamp),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.validation_weather_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for validation weather context: %s", ex)

    def get_validation_simulation_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
    ) -> Optional[Dict[str, Any]]:
        client = self.backend.get_valkey_client()
        if client is None:
            return None

        try:
            raw = client.get(self.backend.validation_simulation_context_key(user_id, session_id))
            if not raw:
                return None
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                return None

            required = ("result_parquet_path",)
            if any(not payload.get(k) for k in required):
                return None
            return payload
        except Exception as ex:
            logger.warning("Valkey read failed for validation simulation context: %s", ex)
            return None

    def set_validation_simulation_context_for_session(
        self,
        *,
        user_id: int,
        session_id: int,
        result_parquet_path: str,
        models: list[str],
        timezone: str,
        measured_col: Optional[str] = None,
        ttl_sec: int = _DSM_CONTEXT_TTL_SEC,
    ) -> None:
        client = self.backend.get_valkey_client()
        if client is None:
            return

        payload = {
            "user_id": int(user_id),
            "session_id": int(session_id),
            "result_parquet_path": str(result_parquet_path),
            "models": [str(m) for m in (models or [])],
            "measured_col": str(measured_col or ""),
            "timezone": str(timezone or "UTC"),
            "cached_at_unix": int(time.time()),
        }

        try:
            client.setex(
                self.backend.validation_simulation_context_key(user_id, session_id),
                int(ttl_sec),
                json.dumps(payload),
            )
        except Exception as ex:
            logger.warning("Valkey write failed for validation simulation context: %s", ex)
