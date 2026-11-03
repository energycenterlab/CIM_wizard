import logging
import re
import shlex
import subprocess
import time
from typing import List, Optional
from fastapi import HTTPException

from backend.app.config import settings
from backend.app.core.actinia_workspace import ActiniaWorkspace

logger = logging.getLogger(__name__)


class ActiniaRunner:
    def __init__(self, *, config=settings) -> None:
        self._settings = config
        self._workspace = ActiniaWorkspace()

    def docker_exec(
        self,
        *,
        args: List[str],
        check: bool = True,
        error_context: str = "docker exec failed",
    ) -> subprocess.CompletedProcess:
        """
        Run `docker exec <container> <args...>` and optionally raise on non-zero exit.
        """
        container = self._actinia_container_name()
        cmd = ["docker", "exec", container, *args]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"{error_context}\n"
                f"container={container}\n"
                f"CMD: {' '.join(cmd)}\n"
                f"STDOUT:\n{proc.stdout}\n"
                f"STDERR:\n{proc.stderr}\n"
            )
        return proc

    def docker_exec_sh(
        self,
        *,
        shell_cmd: str,
        check: bool = True,
        error_context: str = "docker exec sh failed",
    ) -> subprocess.CompletedProcess:
        """
        Run a shell command inside the configured Actinia container.

        This executes:
          docker exec <ACTINIA_CONTAINER_NAME> sh -lc "<shell_cmd>"

        Args:
            shell_cmd: Command string evaluated by `sh -lc` in the container.
            check: If True, raise RuntimeError when return code is non-zero.
            error_context: Prefix text used in raised error messages.

        Returns:
            subprocess.CompletedProcess with captured stdout/stderr.
        """
        return self.docker_exec(args=["sh", "-lc", shell_cmd], check=check, error_context=error_context)

    def docker_exec_grass_python(
        self,
        *,
        mapset_path: str,
        python_code: str,
        check: bool = True,
        error_context: str = "docker exec grass python failed",
    ) -> subprocess.CompletedProcess:
        """
        Run python code in GRASS mapset context:
          docker exec <container> grass <mapset_path> --exec python3 -c <python_code>
        """
        return self.docker_exec(
            args=["grass", mapset_path, "--exec", "python3", "-c", python_code],
            check=check,
            error_context=error_context,
        )

    def docker_cp_from_container(
        self,
        *,
        container_src_path: str,
        host_dst_path: str,
        check: bool = True,
        error_context: str = "docker cp from container failed",
    ) -> subprocess.CompletedProcess:
        """
        Run `docker cp <container>:<src> <dst>` for the configured Actinia container.
        """
        container = self._actinia_container_name()
        cmd = ["docker", "cp", f"{container}:{container_src_path}", host_dst_path]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise RuntimeError(
                f"{error_context}\n"
                f"container={container}\n"
                f"src={container_src_path}\n"
                f"dst={host_dst_path}\n"
                f"CMD: {' '.join(cmd)}\n"
                f"STDOUT:\n{proc.stdout}\n"
                f"STDERR:\n{proc.stderr}\n"
            )
        return proc

    def grass_exec(
        self,
        *,
        location: str,
        mapset: str,
        owner: str,
        args: List[str],
        check: bool = True,
        overwrite: bool = False,
        ensure_container_dirs: Optional[List[str]] = None,
    ) -> subprocess.CompletedProcess:
        container = self._actinia_container_name()
        requested_owner = str(owner or "").strip()
        grass_owner = str(self._settings.ACTINIA_USERNAME or "").strip() or requested_owner

        if ensure_container_dirs:
            for d in ensure_container_dirs:
                self._ensure_container_dir(container=container, dir_path=d)

        owner_user = requested_owner or grass_owner
        self._ensure_workspace_mapset(location=location, mapset=mapset, owner_user=owner_user)

        mapset_path = self.resolve_existing_mapset_path(
            container=container,
            location=location,
            mapset=mapset,
            owner=requested_owner or grass_owner,
            wait_timeout_sec=12.0,
            poll_interval_sec=0.5,
        )

        exec_part = " ".join(shlex.quote(a) for a in args)

        prefix = "GRASS_OVERWRITE=1 " if overwrite else ""
        shell_cmd = f"{prefix}grass {shlex.quote(mapset_path)} --exec {exec_part}"

        proc = self.docker_exec_sh(
            shell_cmd=shell_cmd,
            check=False,
            error_context="GRASS command failed",
        )

        if check and proc.returncode != 0:
            raise RuntimeError(
                "GRASS command failed\n"
                f"owner={grass_owner} requested_owner={owner} location={location} mapset={mapset}\n"
                f"CMD: docker exec {container} sh -lc {shell_cmd}\n"
                f"STDOUT:\n{proc.stdout}\n"
                f"STDERR:\n{proc.stderr}\n"
            )

        return proc

    def resolve_existing_mapset_path(
        self,
        *,
        container: str,
        location: str,
        mapset: str,
        owner: str,
        wait_timeout_sec: float = 0.0,
        poll_interval_sec: float = 0.5,
    ) -> str:
        """
        Return the first existing mapset path from known candidates.
        Raise with details if none exist.
        """
        candidates = self._candidate_mapset_paths(location=location, mapset=mapset, owner=owner)
        deadline = time.time() + max(0.0, float(wait_timeout_sec or 0.0))

        while True:
            for p in candidates:
                if self._is_valid_grass_mapset_path(path=p):
                    return p

            roots: List[str] = []
            userdata_root = str(self._settings.USERDATA_CONTAINER_ROOT or "").strip().rstrip("/")
            if userdata_root:
                roots.append(userdata_root)
            roots.extend(["/actinia_core/grassdb", "/actinia_core/workspace/temp_db"])

            wanted_suffix = f"/{str(location).strip('/')}/{str(mapset).strip('/')}"
            for root in self._unique_keep_order(roots):
                scan = self.docker_exec_sh(
                    shell_cmd=(
                        f"find {shlex.quote(root)} -maxdepth 8 -type d "
                        f"-path {shlex.quote('*' + wanted_suffix)}"
                    ),
                    check=False,
                    error_context="dynamic mapset path scan failed",
                )
                found_lines = [ln.strip() for ln in (scan.stdout or "").splitlines() if ln.strip()]
                for found in found_lines:
                    if self._is_valid_grass_mapset_path(path=found):
                        return found

            if time.time() >= deadline:
                break
            time.sleep(max(0.05, float(poll_interval_sec or 0.5)))

        raise RuntimeError(
            "GRASS mapset path not found in container.\n"
            f"container={container} owner={owner} location={location} mapset={mapset}\n"
            "Tried paths:\n- " + "\n- ".join(candidates)
        )

    def _ensure_workspace_mapset(
        self,
        *,
        location: str,
        mapset: str,
        owner_user: str,
    ) -> None:
        try:
            epsg = self._extract_epsg_from_location(location=location)
            if epsg is not None:
                self._workspace.ensure_location(
                    location=location,
                    epsg=epsg,
                    owner_user=owner_user,
                )

            self._workspace.ensure_mapset(
                location=location,
                mapset=mapset,
                owner_user=owner_user,
            )

        except HTTPException as ex:
            if ex.status_code != 503:
                raise

            logger.warning(
                "Actinia API unavailable while ensuring %s/%s; "
                "checking for an existing mapset inside the container.",
                location,
                mapset,
            )

    @staticmethod
    def _extract_epsg_from_location(*, location: str) -> Optional[int]:
        if not location:
            return None
        match = re.search(r"epsg(\d+)$", str(location).strip(), flags=re.IGNORECASE)
        if not match:
            return None
        try:
            return int(match.group(1))
        except ValueError:
            return None

    def _actinia_container_name(self) -> str:
        container = getattr(self._settings, "ACTINIA_CONTAINER_NAME", None)
        if not container:
            raise RuntimeError("ACTINIA_CONTAINER_NAME is not set.")
        return str(container).strip()

    @staticmethod
    def _unique_keep_order(values: List[str]) -> List[str]:
        seen = set()
        out: List[str] = []
        for v in values:
            if not v:
                continue
            if v in seen:
                continue
            seen.add(v)
            out.append(v)
        return out

    def _candidate_mapset_paths(self, *, location: str, mapset: str, owner: str) -> List[str]:
        """
        Build candidate GRASS mapset paths for different deployment layouts.
        """
        location = str(location).strip("/")
        mapset = str(mapset).strip("/")
        userdata_root = str(self._settings.USERDATA_CONTAINER_ROOT or "").strip().rstrip("/")

        actinia_user = str(self._settings.ACTINIA_USERNAME or "").strip()
        owner = str(owner or "").strip()

        owner_candidates = self._unique_keep_order(
            [
                actinia_user,
                owner,
                actinia_user.replace("-", "_") if actinia_user else "",
                owner.replace("-", "_") if owner else "",
            ]
        )

        paths: List[str] = []
        if userdata_root:
            for owner_name in owner_candidates:
                paths.append(f"{userdata_root}/{owner_name}/{location}/{mapset}")
            paths.append(f"{userdata_root}/{location}/{mapset}")

        paths.append(f"/actinia_core/grassdb/{location}/{mapset}")
        for owner_name in owner_candidates:
            paths.append(f"/actinia_core/grassdb/{owner_name}/{location}/{mapset}")

        paths.append(f"/actinia_core/workspace/temp_db/{location}/{mapset}")
        for owner_name in owner_candidates:
            paths.append(f"/actinia_core/workspace/temp_db/{owner_name}/{location}/{mapset}")
        return self._unique_keep_order(paths)

    def _is_valid_grass_mapset_path(self, *, path: str) -> bool:
        """
        A valid GRASS mapset must have:
        - mapset dir
        - mapset/WIND
        - location/PERMANENT and at least one WIND/DEFAULT_WIND there
        """
        probe = self.docker_exec_sh(
            shell_cmd=(
                f"p={shlex.quote(path)}; "
                "loc=$(dirname \"$p\"); "
                "test -d \"$p\" "
                "&& test -f \"$p/WIND\" "
                "&& test -d \"$loc/PERMANENT\" "
                "&& (test -f \"$loc/PERMANENT/DEFAULT_WIND\" || test -f \"$loc/PERMANENT/WIND\")"
            ),
            check=False,
            error_context="mapset validity probe failed",
        )
        return probe.returncode == 0

    def _ensure_container_dir(self, *, container: str, dir_path: str) -> None:
        """
        Ensure a directory exists inside the Docker container.
        Uses mkdir -p so it's idempotent.
        """
        dir_path = (dir_path or "").strip()
        if not dir_path:
            return

        self.docker_exec_sh(
            shell_cmd=f"mkdir -p {shlex.quote(dir_path)}",
            check=True,
            error_context=f"Failed to create directory inside container (container={container}, dir={dir_path})",
        )
