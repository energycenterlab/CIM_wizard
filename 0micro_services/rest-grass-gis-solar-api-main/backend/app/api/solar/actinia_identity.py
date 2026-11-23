from backend.app.models.models import User
from backend.app.utils.geodata import sanitize_grass_name


def resolve_actinia_owner(user: User, user_id: int) -> str:
    return "superadmin"


def resolve_location_user_tag(user: User, user_id: int) -> str:
    raw = (
        getattr(user, "actinia_username", None)
        or getattr(user, "username", None)
        or f"user_{user_id}"
    )
    return sanitize_grass_name(raw.replace("-", "_"))
