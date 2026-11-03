from __future__ import annotations

from typing import Any, Dict, List

import httpx
import logging
from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.models.models import User
from backend.app.services.auth.actinia_auth import ActiniaAuthService
from backend.app.services.user.user_profile import UserProfileService
from backend.app.services.user.user_sync import UserSyncService


logger = logging.getLogger(__name__)


class UserProfileAdminService:
    def __init__(self) -> None:
        self._actinia_auth = ActiniaAuthService()
        self._user_profile_service = UserProfileService()
        self._user_sync_service = UserSyncService()

    def fetch_actinia_usernames(self) -> List[str]:
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}/api/v3/users"
        try:
            response = httpx.get(
                url,
                auth=(settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD),
                timeout=60.0,
            )
        except Exception as e:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Failed to connect to Actinia: {e}",
            )

        if response.status_code != 200:
            raise HTTPException(
                response.status_code,
                detail=response.text or "Actinia list users failed",
            )

        try:
            data = response.json()
        except Exception:
            logger.warning("Non-JSON response from Actinia /users: %s", response.text[:500])
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Invalid JSON from Actinia",
            )

        names = self._extract_usernames(data)
        if not names:
            logger.warning(
                "Unexpected Actinia /users payload keys: %s",
                list(data.keys()) if isinstance(data, dict) else type(data),
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Unexpected Actinia response shape",
            )

        return names

    def create_user_admin(
        self,
        db: Session,
        *,
        user_id: str,
        password: str,
        group: str,
        email: str | None,
        full_name: str | None,
    ) -> User:
        self._actinia_create_user(user_id, password, group)

        info = self._actinia_auth.fetch_actinia_user_info(user_id)
        role, mapped_group = self._user_sync_service._map_role_group(info)

        try:
            user = db.query(User).filter(User.actinia_username == user_id).first()
            if not user:
                user = User(
                    actinia_username=user_id,
                    full_name=full_name,
                    email=email,
                    role=role,
                    group=mapped_group,
                )
                db.add(user)
            else:
                user.role = role
                user.group = mapped_group
                if full_name is not None:
                    user.full_name = full_name
                if email is not None:
                    user.email = email

            db.commit()
            db.refresh(user)
            return user
        except Exception:
            self._actinia_delete_user_best_effort(user_id)
            raise

    def read_user(self, db: Session, user_id: int) -> dict:
        user = db.query(User).get(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found.")
        return self._user_profile_service._serialize_user(user)

    def delete_user_admin(
        self,
        db: Session,
        *,
        user_id: str,
        current_user: User,
    ) -> Dict[str, bool | str]:
        if getattr(current_user, "role", "user") not in {"admin", "superadmin"}:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="Only admin or superadmin can delete users",
            )

        if not self._actinia_user_exists(user_id):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                detail="Actinia user not found",
            )

        self._actinia_delete_user(user_id)

        db_deleted = False
        db_user = db.query(User).filter(User.actinia_username == user_id).first()
        if db_user:
            try:
                db.delete(db_user)
                db.commit()
                db_deleted = True
            except IntegrityError:
                db.rollback()
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    detail="Cannot delete: related records exist",
                )

        return {"status": "ok", "actinia_deleted": True, "db_deleted": db_deleted}

    def _collect_names(self, seq: list) -> List[str]:
        names: List[str] = []
        for user in seq:
            if isinstance(user, str):
                names.append(user)
            elif isinstance(user, dict):
                name = (
                    user.get("user")
                    or user.get("username")
                    or user.get("name")
                    or user.get("id")
                )
                if name:
                    names.append(name)
        return names

    def _extract_usernames(self, payload: Any) -> List[str]:
        if isinstance(payload, list):
            return sorted(set(self._collect_names(payload)))

        if isinstance(payload, dict):
            for key in ("users", "usernames", "items", "list", "result", "data"):
                value = payload.get(key)
                if isinstance(value, list):
                    names = self._collect_names(value)
                    if names:
                        return sorted(set(names))
            for value in payload.values():
                if isinstance(value, list):
                    names = self._collect_names(value)
                    if names:
                        return sorted(set(names))

        return []

    def _actinia_create_user(self, user_id: str, password: str, group: str) -> None:
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}/api/v3/users/{user_id}"
        try:
            response = httpx.post(
                url,
                params={"password": password, "group": group},
                auth=(settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD),
                timeout=60.0,
            )
        except Exception as e:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Actinia unreachable: {e}",
            )

        if response.status_code in (200, 201):
            return
        if response.status_code == 409:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail="Actinia user already exists",
            )
        if response.status_code == 400:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail=response.text or "Actinia rejected payload",
            )
        if response.status_code == 401:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Invalid Actinia admin credentials",
            )
        raise HTTPException(
            response.status_code,
            detail=response.text or "Unexpected Actinia create-user response",
        )

    def _actinia_delete_user_best_effort(self, user_id: str) -> None:
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}/api/v3/users/{user_id}"
        try:
            httpx.delete(
                url,
                auth=(settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD),
                timeout=60.0,
            )
        except Exception:
            pass

    def _actinia_user_exists(self, user_id: str) -> bool:
        try:
            self._actinia_auth.fetch_actinia_user_info(user_id)
            return True
        except HTTPException as e:
            if e.status_code == status.HTTP_404_NOT_FOUND:
                return False
            raise

    def _actinia_delete_user(self, user_id: str) -> None:
        base = settings.ACTINIA_BASE_URL.rstrip("/")
        url = f"{base}/api/v3/users/{user_id}"
        try:
            response = httpx.delete(
                url,
                auth=(settings.ACTINIA_USERNAME, settings.ACTINIA_PASSWORD),
                timeout=60.0,
            )
        except Exception as e:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Actinia unreachable: {e}",
            )

        if response.status_code in (200, 204):
            return
        if response.status_code == 404:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Actinia reported 404 after existence check",
            )
        if response.status_code == 401:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                detail="Invalid Actinia admin credentials",
            )
        raise HTTPException(
            response.status_code,
            detail=response.text or "Unexpected Actinia delete-user response",
        )
