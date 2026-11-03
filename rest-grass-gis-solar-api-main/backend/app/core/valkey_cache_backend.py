from __future__ import annotations

import logging
import os
import subprocess
from typing import Callable, Optional

from backend.app.config import settings


logger = logging.getLogger(__name__)


class _DockerExecValkeyClient:
    def __init__(
        self,
        *,
        container_name: str,
        password: Optional[str],
        docker_run: Callable[..., subprocess.CompletedProcess],
    ) -> None:
        self.container_name = str(container_name).strip()
        self.password = str(password or "").strip() or None
        self._docker_run = docker_run

    def _base_cmd(self) -> list[str]:
        cmd = ["docker", "exec", self.container_name, "valkey-cli", "--raw"]
        if self.password:
            cmd.extend(["-a", self.password])
        return cmd

    def get(self, key: str) -> Optional[str]:
        proc = self._docker_run(self._base_cmd() + ["GET", str(key)], timeout_sec=3.0)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "docker-exec valkey GET failed")
        out = (proc.stdout or "").rstrip("\n")
        # With --raw, nil is represented as empty output.
        return out if out else None

    def setex(self, key: str, ttl_sec: int, value: str) -> bool:
        proc = self._docker_run(
            self._base_cmd() + ["SETEX", str(key), str(int(ttl_sec)), str(value)],
            timeout_sec=3.0,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "docker-exec valkey SETEX failed")
        return True


class ValkeyCacheBackend:
    def __init__(self) -> None:
        self._valkey_client = None
        self._valkey_client_init_failed = False
        self._valkey_container_name: Optional[str] = None

    @staticmethod
    def dsm_context_key(user_id: int, session_id: int) -> str:
        return f"dsm_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def slope_aspect_context_key(user_id: int, session_id: int) -> str:
        return f"slope_aspect_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def horizon_context_key(user_id: int, session_id: int) -> str:
        return f"horizon_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def points_static_context_key(user_id: int, session_id: int) -> str:
        return f"points_static_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def suitable_areas_context_key(user_id: int, session_id: int) -> str:
        return f"suitable_areas_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def area_clearsky_means_context_key(user_id: int, session_id: int) -> str:
        return f"area_clearsky_means_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def validation_weather_context_key(user_id: int, session_id: int) -> str:
        return f"validation_weather_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def validation_simulation_context_key(user_id: int, session_id: int) -> str:
        return f"validation_simulation_context:user:{int(user_id)}:session:{int(session_id)}"

    @staticmethod
    def _unique_keep_order(values: list[str]) -> list[str]:
        seen = set()
        out: list[str] = []
        for v in values:
            vv = (v or "").strip()
            if not vv or vv in seen:
                continue
            seen.add(vv)
            out.append(vv)
        return out

    @staticmethod
    def _docker_run(cmd: list[str], timeout_sec: float = 2.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )

    def _container_exists(self, container_name: str) -> bool:
        probe = self._docker_run(
            ["docker", "ps", "--filter", f"name=^/{container_name}$", "--format", "{{.Names}}"],
            timeout_sec=2.0,
        )
        if probe.returncode != 0:
            return False
        return (probe.stdout or "").strip() == container_name

    def _discover_valkey_container_name(self) -> Optional[str]:
        if self._valkey_container_name:
            return self._valkey_container_name

        env_container = os.getenv("VALKEY_CONTAINER_NAME", "")
        cfg_container = str(getattr(settings, "VALKEY_CONTAINER_NAME", "") or "").strip()
        actinia_container = str(getattr(settings, "ACTINIA_CONTAINER_NAME", "") or "").strip()
        guessed_from_actinia = (
            actinia_container.replace("-actinia-", "-valkey-")
            if "-actinia-" in actinia_container
            else ""
        )

        for cand in self._unique_keep_order([env_container, cfg_container, guessed_from_actinia, "valkey"]):
            if self._container_exists(cand):
                self._valkey_container_name = cand
                return self._valkey_container_name

        # Fallback: discover by Docker Compose service label.
        listed = self._docker_run(
            ["docker", "ps", "--filter", "label=com.docker.compose.service=valkey", "--format", "{{.Names}}"],
            timeout_sec=2.0,
        )
        if listed.returncode != 0:
            return None
        first = ((listed.stdout or "").strip().splitlines() or [""])[0].strip()
        if first:
            self._valkey_container_name = first
            return self._valkey_container_name
        return None

    def get_valkey_client(self):
        if self._valkey_client is not None:
            return self._valkey_client
        if self._valkey_client_init_failed:
            return None

        password = str(settings.VALKEY_PASSWORD or "").strip() or None

        redis_import_error: Optional[Exception] = None
        tcp_connect_error: Optional[Exception] = None
        fallback_error: Optional[Exception] = None

        # 1) Preferred path: native redis/valkey TCP client.
        try:
            import redis  # type: ignore
        except Exception as ex:  # pragma: no cover
            redis_import_error = ex
        else:
            try:
                tcp_client = redis.Redis(
                    host=str(settings.VALKEY_HOST),
                    port=int(settings.VALKEY_PORT),
                    password=password,
                    decode_responses=True,
                    socket_connect_timeout=1.0,
                    socket_timeout=1.0,
                    health_check_interval=30,
                )
                # Force a quick connectivity check.
                tcp_client.ping()
                self._valkey_client = tcp_client
                logger.info(
                    "Valkey cache connected via TCP (%s:%s).",
                    str(settings.VALKEY_HOST),
                    int(settings.VALKEY_PORT),
                )
                return self._valkey_client
            except Exception as ex:
                tcp_connect_error = ex

        # 2) Fallback path: docker exec valkey-cli (works when port 6379 is not exposed to host).
        try:
            container_name = self._discover_valkey_container_name()
            if container_name:
                docker_client = _DockerExecValkeyClient(
                    container_name=container_name,
                    password=password,
                    docker_run=self._docker_run,
                )
                docker_client.get("__valkey_cache_probe__")
                self._valkey_client = docker_client
                if tcp_connect_error is not None:
                    logger.info(
                        "Valkey TCP unreachable (%s:%s), using docker-exec fallback (container=%s): %s",
                        str(settings.VALKEY_HOST),
                        int(settings.VALKEY_PORT),
                        container_name,
                        tcp_connect_error,
                    )
                else:
                    logger.info("Valkey cache connected via docker exec (container=%s).", container_name)
                return self._valkey_client
        except Exception as ex:
            fallback_error = ex

        if redis_import_error is not None:
            logger.warning("Valkey client library is not available: %s", redis_import_error)
        if tcp_connect_error is not None:
            logger.warning(
                "Valkey TCP connection failed (%s:%s): %s",
                str(settings.VALKEY_HOST),
                int(settings.VALKEY_PORT),
                tcp_connect_error,
            )
        if fallback_error is not None:
            logger.warning("Valkey docker-exec fallback failed: %s", fallback_error)

        self._valkey_client_init_failed = True
        return None
