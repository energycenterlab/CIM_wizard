from typing import Optional
from datetime import datetime, timezone

from fastapi import HTTPException, status, Depends, APIRouter, Request, Form, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.auth import LoginResponse, LogoutResponse, MeResponse, RefreshResponse
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.services.auth.actinia_auth import ActiniaAuthService
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.user.user_sync import UserSyncService


router = APIRouter()
http_bearer = HTTPBearer(auto_error=True)
_ACTINIA_AUTH = ActiniaAuthService()
_JWT_AUTH = JwtAuthService()
_USER_SYNC_SERVICE = UserSyncService()


def _get_ip(req: Optional[Request]) -> Optional[str]:
    if not req:
        return None
    fwd = req.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return req.client.host if req.client else None


@router.post(
    "/login",
    response_model=LoginResponse,
    summary="Authenticate user and issue tokens",
    description="Validate Actinia credentials, create a backend session, and return access and refresh tokens.",
    responses={
        401: error_response("Invalid credentials.", "Invalid credentials."),
        422: validation_error_response(
            "Invalid query or form parameters.",
            ["body", "username"],
        ),
    },
)
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    actinia_username = username

    _ACTINIA_AUTH.validate_actinia_credentials(actinia_username, password)

    user = _USER_SYNC_SERVICE.sync_user_from_actinia(db, actinia_username=actinia_username)
    role = user.role
    group = user.group

    session_row = _JWT_AUTH.create_session_shell(
        db,
        user_id=user.id,
        device_info=request.headers.get("user-agent"),
        ip_address=_get_ip(request),
    )
    sid = session_row.id

    now_ts = int(datetime.now(timezone.utc).timestamp())
    issuer = "rest-sun-grass"

    access = _JWT_AUTH.create_access_token(
        {
            "sub": str(user.id),
            "sid": str(sid),
            "iat": now_ts,
            "iss": issuer,
            "actinia_username": actinia_username,
            "role": role,
            "group": group,
        }
    )
    refresh = _JWT_AUTH.create_refresh_token(
        {
            "sub": str(user.id),
            "sid": str(sid),
            "iat": now_ts,
            "iss": issuer,
        }
    )

    _JWT_AUTH.attach_tokens_to_session(
        db,
        sid=sid,
        refresh_token=refresh,
    )

    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "actinia_username": actinia_username,
            "role": role,
            "group": group,
        },
    }


@router.post(
    "/refresh",
    response_model=RefreshResponse,
    summary="Refresh access and refresh tokens",
    description="Validate the current refresh token, rotate session tokens, and return a new token pair.",
    responses={
        401: error_response(
            "Invalid, expired, or revoked refresh token.",
            "Invalid, expired, or revoked refresh token.",
        ),
        422: validation_error_response(
            "Invalid query or form parameters.",
            ["query", "refresh_token"],
        ),
    },
)
def refresh(
    refresh_token: str = Query(..., description="Refresh token"),
    db: Session = Depends(get_db),
):
    """
    Sliding refresh:
      - Validate current refresh token + session
      - Issue NEW access + NEW refresh
      - Update session row (hash of refresh + expires_at) via attach_tokens_to_session
    """
    row = _JWT_AUTH.validate_refresh_session_or_401(db, refresh_token)

    user = db.query(User).filter(User.id == row.user_id).first()
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="User not found")

    now_ts = int(datetime.now(timezone.utc).timestamp())
    issuer = "rest-sun-grass"

    new_access = _JWT_AUTH.create_access_token(
        {
            "sub": str(user.id),
            "sid": str(row.id),
            "iat": now_ts,
            "iss": issuer,
            "actinia_username": user.actinia_username,
            "role": user.role,
            "group": user.group,
        }
    )
    new_refresh = _JWT_AUTH.create_refresh_token(
        {
            "sub": str(user.id),
            "sid": str(row.id),
            "iat": now_ts,
            "iss": issuer,
        }
    )

    _JWT_AUTH.attach_tokens_to_session(
        db,
        sid=row.id,
        refresh_token=new_refresh,
    )

    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
    }


@router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="Revoke the active refresh session",
    description="Invalidate the session associated with the provided refresh token and mark it as logged out.",
    responses={
        401: error_response(
            "Invalid, expired, or revoked refresh token.",
            "Invalid, expired, or revoked refresh token.",
        ),
        422: validation_error_response(
            "Invalid query or form parameters.",
            ["query", "refresh_token"],
        ),
    },
)
def logout(
    refresh_token: str = Query(..., description="Refresh token"),
    db: Session = Depends(get_db),
):
    row = _JWT_AUTH.validate_refresh_session_or_401(db, refresh_token)
    row.is_active = False
    row.revoked_at = datetime.now(timezone.utc)
    row.revoke_reason = "user_logout"
    db.commit()
    return {"status": "ok", "revoked": True, "sid": row.id}


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Get the current authenticated session",
    description="Return the authenticated user identity together with the active session identifier and session expiry timestamp.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
    },
)
def me(
    credentials: HTTPAuthorizationCredentials = Depends(http_bearer),
    db: Session = Depends(get_db),
):
    row = _JWT_AUTH.validate_access_session_or_401(db, credentials.credentials)
    user = db.query(User).filter(User.id == row.user_id).first()
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="User not found")

    return {
        "id": user.id,
        "actinia_username": user.actinia_username,
        "role": user.role,
        "group": user.group,
        "sid": row.id,
        "exp_session": row.expires_at.isoformat(),
    }
