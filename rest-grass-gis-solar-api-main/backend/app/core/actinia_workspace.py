import logging
from typing import Optional, Dict
import requests
from fastapi import HTTPException
from backend.app.config import settings

logger = logging.getLogger(__name__)


class ActiniaWorkspace:
    @staticmethod
    def _normalize_exists(resp) -> str:
        """Extract a lowercased message from an HTTP response."""
        try:
            payload = resp.json()
            return str(payload.get("message") or payload).lower()
        except Exception:
            return str(resp.text or "").lower()

    def owner_api(self, owner_user: Optional[str] = None) -> str:
        """
        Resolve the Actinia API username to use for requests.
        Args:
            owner_user: Optional per-request username override.
        Returns:
            The username that should be used to address Actinia resources.
        """
        return owner_user or (settings.ACTINIA_USERNAME or "actinia-gdi")

    def fs_owner_safe(self, owner_user: Optional[str] = None) -> str:
        return self.owner_api(owner_user)

    def ensure_location(self, *, location: str, epsg: int, owner_user: Optional[str] = None) -> None:
        """
        Ensure an Actinia GRASS location exists for the given EPSG code.
        This is intended to be idempotent: if the location already exists, the call
        is treated as success.
        Args:
            location: Actinia location name to create/ensure.
            epsg: EPSG code to associate with the location.
            owner_user: Logged-in user namespace for Actinia resources (sent as X-Actinia-User).
        Raises:
            HTTPException: If creation fails for reasons other than "already exists".
        """
        url = f"{settings.ACTINIA_BASE_URL.rstrip('/')}/api/v3/locations/{location}"
        auth = (settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD)

        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if owner_user:
            headers["X-Actinia-User"] = str(owner_user)

        try:
            resp = requests.post(
                url,
                json={"epsg": str(int(epsg))},
                headers=headers,
                auth=auth,
                timeout=60.0,
            )
        except requests.RequestException as ex:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "actinia_request_failed",
                    "message": f"Failed to connect to Actinia while ensuring location: {ex}",
                },
            ) from ex

        if resp.status_code in (200, 201):
            return

        msg = self._normalize_exists(resp)
        # Treat "exists" as success (idempotent behavior).
        if resp.status_code in (400, 409) and ("exists" in msg):
            return

        raise HTTPException(
            status_code=resp.status_code,
            detail={"error": "ensure_location_failed", "message": msg},
        )

    def ensure_mapset(self, *, location: str, mapset: str, owner_user: Optional[str] = None) -> None:
        """
        Ensure an Actinia GRASS mapset exists for the given location.
        This is intended to be idempotent: if the mapset already exists, the call
        is treated as success.
        Args:
            location: Actinia location name.
            mapset: Actinia mapset name to create/ensure.
            owner_user: Logged-in user namespace for Actinia resources (sent as X-Actinia-User).
        Raises:
            HTTPException: If creation fails for reasons other than "already exists".
        """
        url = f"{settings.ACTINIA_BASE_URL.rstrip('/')}/api/v3/locations/{location}/mapsets/{mapset}"
        auth = (settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD)

        headers: Dict[str, str] = {}
        if owner_user:
            headers["X-Actinia-User"] = str(owner_user)

        try:
            resp = requests.post(
                url,
                headers=headers,
                auth=auth,
                timeout=60.0,
            )
        except requests.RequestException as ex:
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "actinia_request_failed",
                    "message": f"Failed to connect to Actinia while ensuring mapset: {ex}",
                },
            ) from ex

        if resp.status_code in (200, 201):
            return

        msg = self._normalize_exists(resp)
        # Treat "exists" as success (idempotent behavior).
        if resp.status_code in (400, 409) and ("exists" in msg):
            return

        raise HTTPException(
            status_code=resp.status_code,
            detail={"error": "ensure_mapset_failed", "message": msg},
        )
