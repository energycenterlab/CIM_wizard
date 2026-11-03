from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import hashlib
import hmac
import os

from fastapi import HTTPException, status
from jose import JWTError, jwt
from sqlalchemy.orm import Session as OrmSession

from backend.app.config import settings
from backend.app.models.models import Session as SessionModel


_PEPPER = os.getenv("TOKEN_PEPPER", settings.JWT_SECRET)


class JwtAuthService:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def exp_in(self, seconds: int) -> datetime:
        return self.now() + timedelta(seconds=seconds)

    def hash_token(self, token: str) -> str:
        return hmac.new(
            _PEPPER.encode("utf-8"),
            token.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def create_access_token(
        self,
        claims: Dict[str, Any],
        ttl_seconds: Optional[int] = None,
    ) -> str:
        payload = claims.copy()
        payload["typ"] = "access"
        payload["exp"] = self.exp_in(ttl_seconds or settings.ACCESS_TTL)
        return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALG)

    def create_refresh_token(
        self,
        claims: Dict[str, Any],
        ttl_seconds: Optional[int] = None,
    ) -> str:
        payload = claims.copy()
        payload["typ"] = "refresh"
        payload["exp"] = self.exp_in(ttl_seconds or settings.REFRESH_TTL)
        return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALG)

    def decode_token(self, token: str) -> Optional[Dict[str, Any]]:
        try:
            return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALG])
        except JWTError:
            return None

    def require_access_token(self, token: str) -> Dict[str, Any]:
        payload = self.decode_token(token)
        if not payload or payload.get("typ") != "access":
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired access token",
            )
        return payload

    def require_refresh_token(self, token: str) -> Dict[str, Any]:
        payload = self.decode_token(token)
        if not payload or payload.get("typ") != "refresh":
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired refresh token",
            )
        return payload

    def create_session_shell(
        self,
        db: OrmSession,
        *,
        user_id: int,
        device_info: Optional[str] = None,
        ip_address: Optional[str] = None,
    ) -> SessionModel:
        """
        Create a session row *before* issuing tokens so we have its id as `sid`.
        Set initial expires_at = now + REFRESH_TTL (will be aligned to refresh.exp after attach).
        """
        row = SessionModel(
            user_id=user_id,
            refresh_token="",
            expires_at=self.now() + timedelta(seconds=settings.REFRESH_TTL),
            device_info=device_info,
            ip_address=ip_address,
            is_active=True,
            last_used_at=self.now(),
            revoked_at=None,
            revoke_reason=None,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def attach_tokens_to_session(
        self,
        db: OrmSession,
        *,
        sid: int,
        refresh_token: str,
    ) -> SessionModel:
        """
        After creating JWTs (which include `sid`), store the **hash** of the refresh
        token and align expires_at to refresh.exp.
        """
        payload = self.require_refresh_token(refresh_token)
        exp_ts = payload.get("exp")
        if not isinstance(exp_ts, (int, float)):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Refresh token lacks exp claim",
            )
        expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)

        row = (
            db.query(SessionModel)
            .filter(SessionModel.id == sid, SessionModel.is_active == True)
            .first()
        )
        if not row:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Session not found or inactive",
            )

        row.refresh_token = self.hash_token(refresh_token)
        row.expires_at = expires_at
        row.last_used_at = self.now()
        row.is_active = True
        row.revoked_at = None
        row.revoke_reason = None
        db.commit()
        db.refresh(row)
        return row

    def validate_access_session_or_401(
        self,
        db: OrmSession,
        access_token: str,
    ) -> SessionModel:
        """
        Verify access JWT, then enforce instant logout by checking session row (sid).
        """
        payload = self.require_access_token(access_token)
        sid = payload.get("sid")
        sub = payload.get("sub")
        if not sid or not sub:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Access token missing sid/sub",
            )

        row = (
            db.query(SessionModel)
            .filter(SessionModel.id == int(sid), SessionModel.user_id == int(sub))
            .first()
        )
        if not row or not row.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Session inactive")
        if row.expires_at <= self.now():
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Session expired")
        row.last_used_at = self.now()
        return row

    def validate_refresh_session_or_401(
        self,
        db: OrmSession,
        refresh_token: str,
    ) -> SessionModel:
        """
        Verify refresh JWT, then look up the session by (sid, user_id, hash) and ensure active & unexpired.
        """
        payload = self.require_refresh_token(refresh_token)
        sid = payload.get("sid")
        sub = payload.get("sub")
        if not sid or not sub:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Refresh token missing sid/sub",
            )

        rt_hash = self.hash_token(refresh_token)
        row = (
            db.query(SessionModel)
            .filter(
                SessionModel.id == int(sid),
                SessionModel.user_id == int(sub),
                SessionModel.refresh_token == rt_hash,
                SessionModel.is_active == True,
            )
            .first()
        )
        if not row:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token invalid or revoked",
            )
        if row.expires_at <= self.now():
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token expired",
            )
        row.last_used_at = self.now()
        return row
