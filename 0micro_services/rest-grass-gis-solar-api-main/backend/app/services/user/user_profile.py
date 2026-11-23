from datetime import datetime, timezone
from typing import Dict, Any
from sqlalchemy.orm import Session

from backend.app.models.models import User
from backend.app.schemas.user import UserUpdate


EXPOSED_FIELDS = ["id", "email", "full_name", "role", "group","preferences", "created_at", "updated_at",]

SELF_UPDATABLE_FIELDS = ["full_name", "email",]


class UserProfileService:
    def get_me(self, current: User) -> dict:
        return self._serialize_user(current)

    def update_me(self, db: Session, current: User, payload: UserUpdate) -> dict:
        for field, value in payload.model_dump(exclude_unset=True).items():
            if field in SELF_UPDATABLE_FIELDS and hasattr(current, field):
                setattr(current, field, value)

        if hasattr(current, "updated_at"):
            setattr(current, "updated_at", self._now())

        db.add(current)
        db.commit()
        db.refresh(current)

        return self._serialize_user(current)

    def get_preferences(self, current: User) -> dict:
        prefs = getattr(current, "preferences", None)
        return {"values": prefs or {}}

    def set_preferences(self, db: Session, current: User, prefs: Dict[str, Any]) -> dict:
        # optional: whitelist
        # allowed_keys = {"language", "theme", "notifications"}
        # prefs = {k: v for k, v in prefs.items() if k in allowed_keys}

        current_prefs = current.preferences or {}
        merged = {**current_prefs, **(prefs or {})}

        current.preferences = merged
        if hasattr(current, "updated_at"):
            current.updated_at = self._now()

        db.add(current)
        db.commit()
        db.refresh(current)

        return {"values": current.preferences or {}}

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _serialize_user(user: User) -> dict:
        out = {}
        for field in EXPOSED_FIELDS:
            if hasattr(user, field):
                out[field] = getattr(user, field)
        return out
