from __future__ import annotations

from typing import Tuple
from sqlalchemy.orm import Session

from backend.app.models.models import User
from backend.app.services.auth.actinia_auth import ActiniaAuthService
from backend.app.schemas.auth import ActiniaUserInfo


class UserSyncService:
    def __init__(self) -> None:
        self._actinia_auth = ActiniaAuthService()

    @staticmethod
    def _map_role_group(info: ActiniaUserInfo) -> Tuple[str, str]:
        """
        Map Actinia role/group to local role/group.
        Supported roles: superadmin, admin, user, guest.
        """
        actinia_role = (info.role or "user").lower()
        if actinia_role == "superadmin":
            local_role = "superadmin"
        elif actinia_role == "admin":
            local_role = "admin"
        elif actinia_role == "guest":
            local_role = "guest"
        else:
            local_role = "user"

        local_group = info.group or "users"
        return local_role, local_group

    def sync_user_from_actinia(
        self,
        db: Session,
        *,
        actinia_username: str,
    ) -> User:
        """
        Pull user profile from Actinia and upsert the local user row.

        Updates only Actinia-owned fields: role, group.
        Does not touch preferences or permissions.
        Returns the up-to-date local User row.
        """
        info = self._actinia_auth.fetch_actinia_user_info(actinia_username)
        role, group = self._map_role_group(info)

        user = (
            db.query(User)
            .filter(User.actinia_username == actinia_username)
            .first()
        )

        # Create new user if not found
        if not user:
            user = User(
                actinia_username=actinia_username,
                role=role,
                group=group,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            return user

        # Update role/group if changed
        changed = False
        if user.role != role:
            user.role = role
            changed = True
        if user.group != group:
            user.group = group
            changed = True

        if changed:
            db.commit()
            db.refresh(user)

        return user
