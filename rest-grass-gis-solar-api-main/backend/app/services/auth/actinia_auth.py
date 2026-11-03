from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.auth import ActiniaUserInfo
from backend.app.services.auth.jwt import JwtAuthService


_VALIDATE_PATH = "/api/v3/token"
_JWT_AUTH = JwtAuthService()


class ActiniaAuthService:
    def _actinia_request(
        self,
        method: str,
        url: str,
        *,
        auth: tuple[str, str],
        params: Optional[dict] = None,
        timeout: float = 60.0,
    ) -> httpx.Response:
        try:
            return httpx.request(method, url, auth=auth, params=params, timeout=timeout)
        except Exception as e:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to connect to Actinia: {e}",
            )

    def validate_actinia_credentials(self, username: str, password: str) -> None:
        """
        Validate credentials by calling a protected endpoint with the user's Basic auth.
        200 => valid; 401 => invalid; others => surfaced as-is.
        """
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}{_VALIDATE_PATH}"
        response = self._actinia_request("GET", url, auth=(username, password))
        if response.status_code == 200:
            return
        if response.status_code == 401:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Actinia credentials",
            )
        raise HTTPException(
            response.status_code,
            detail=response.text or "Unexpected Actinia validation response",
        )

    def fetch_actinia_user_info(self, user_id: str) -> ActiniaUserInfo:
        """
        Fetch role/group/permissions using admin creds.
        GET /api/v3/users/{user_id} (requires admin).
        """
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}/api/v3/users/{user_id}"
        response = self._actinia_request(
            "GET",
            url,
            auth=(settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD),
        )
        if response.status_code == 200:
            try:
                data: Dict[str, Any] = response.json()
            except Exception:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY,
                    detail="Invalid JSON from Actinia (user info)",
                )

            perms = data.get("permissions") or data.get("perms")
            if not isinstance(perms, (list, dict)):
                perms = None

            return ActiniaUserInfo(
                user=data.get("user") or user_id,
                role=data.get("role") or data.get("user_role"),
                group=data.get("group") or data.get("user_group"),
                permissions=perms,
                raw=data,
            )
        if response.status_code == 404:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail="Actinia user not found by admin",
            )
        if response.status_code == 401:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Actinia admin credentials invalid",
            )
        raise HTTPException(
            response.status_code,
            detail=response.text or "Unexpected Actinia user-info response",
        )

# ---- JWT dependency helpers (so routers can do Depends(get_current_user)) ----
http_bearer = HTTPBearer(auto_error=True)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(http_bearer),
    db: Session = Depends(get_db),
) -> User:
    # validates the access JWT AND enforces instant logout via the session row (sid)
    row = _JWT_AUTH.validate_access_session_or_401(db, credentials.credentials)
    user = db.query(User).filter(User.id == row.user_id).first()
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user
