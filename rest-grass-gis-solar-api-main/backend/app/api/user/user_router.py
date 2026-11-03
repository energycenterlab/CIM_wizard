from fastapi import APIRouter, Depends, Query, Path, status, HTTPException, Body
from sqlalchemy.orm import Session
from typing import Dict, Any
from backend.app.database import get_db
from backend.app.models.models import User                     
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.schemas.user import DeleteUserResponse, UserProfileOut, UserUpdate, PreferencesOut, UserOut
from backend.app.services.auth.actinia_auth import get_current_user      
from backend.app.services.user.user_profile import UserProfileService
from backend.app.services.user.user_profile_admin import UserProfileAdminService
from backend.app.schemas.user import CreateUserAdminBody

router = APIRouter()
_USER_PROFILE_SERVICE = UserProfileService()
_USER_PROFILE_ADMIN_SERVICE = UserProfileAdminService()

#-----------Helpers -----------
# --- inline admin guard
def require_admin(current: User = Depends(get_current_user)) -> User:
    # Adjust roles if your system uses different names
    if not hasattr(current, "role") or current.role not in {"admin", "superadmin"}:
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return current

# ---------- Self-service ----------
@router.get(
    "/me",
    response_model=UserProfileOut,
    summary="Get the current user profile",
    description="Return the profile data for the authenticated user.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
    },
)
def get_me(current: User = Depends(get_current_user)):
    return _USER_PROFILE_SERVICE.get_me(current)

@router.patch(
    "/me",
    response_model=UserProfileOut,
    summary="Update the current user profile",
    description="Update mutable profile fields for the authenticated user and return the updated profile.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        422: validation_error_response(
            "Invalid request payload.",
            ["body", "email"],
            msg="value is not a valid email address",
            type_="value_error",
            input_value="not-an-email",
        ),
    },
)
def update_me(
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    return _USER_PROFILE_SERVICE.update_me(db, current, payload)

@router.get(
    "/me/preferences",
    response_model=PreferencesOut,
    summary="Get current user preferences",
    description="Return the stored preference values for the authenticated user.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
    },
)
def get_my_prefs(current: User = Depends(get_current_user)):
    return _USER_PROFILE_SERVICE.get_preferences(current)

@router.patch(
    "/me/preferences",
    response_model=PreferencesOut,
    summary="Update current user preferences",
    description="Merge the provided preference values into the authenticated user's stored preferences.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        422: validation_error_response(
            "Invalid request payload.",
            ["body"],
            msg="Input should be a valid dictionary",
            type_="dict_type",
            input_value=[],
        ),
    },
)
def set_my_prefs(
    prefs: Dict[str, Any] = Body(..., example={"language": "en", "theme": "dark"}),
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
):
    return _USER_PROFILE_SERVICE.set_preferences(db, current, prefs)


# ---------- Only Admin Can Access ----------
# List all Actinia users
@router.get(
    "",
    response_model=list[str],
    summary="List Actinia users",
    description="Return Actinia usernames for administrative review. Requires admin or superadmin privileges.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        403: error_response(
            "Admin privileges required.",
            "Admin privileges required.",
        ),
    },
)
def list_users(current_user: User = Depends(get_current_user)):
    if getattr(current_user, "role", "user") not in {"admin", "superadmin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Forbidden: only admin or superadmin can access this API.")
    return _USER_PROFILE_ADMIN_SERVICE.fetch_actinia_usernames()

# create user 
@router.post(
    "/{user_id}",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create Actinia user and persist locally",
    description="Create an Actinia user, persist the corresponding local user record, and return the created user. Requires admin or superadmin privileges.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        403: error_response(
            "Admin privileges required.",
            "Admin privileges required.",
        ),
        422: validation_error_response(
            "Invalid request payload.",
            ["query", "password"],
        ),
    },
)
def create_user_endpoint(
    user_id: str = Path(..., description="Actinia username"),
    password: str = Query(..., description="Actinia password"),
    group: str = Query(..., description="Actinia group name"),
    body: CreateUserAdminBody | None = Body(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if getattr(current_user, "role", "user") not in {"admin", "superadmin"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only admin or superadmin can create users")

    user = _USER_PROFILE_ADMIN_SERVICE.create_user_admin(
        db,
        user_id=user_id,
        password=password,
        group=group,
        email=(body.email if body else None),
        full_name=(body.full_name if body else None),
    )
    return UserOut.model_validate(user)

# read user details 
@router.get(
    "/{user_id}",
    response_model=UserProfileOut,
    dependencies=[Depends(require_admin)],
    summary="Read user details",
    description="Return local profile details for the requested user. Requires admin or superadmin privileges.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        403: error_response(
            "Admin privileges required.",
            "Admin privileges required.",
        ),
        404: error_response(
            "Requested user record was not found.",
            "Requested user record was not found.",
        ),
    },
)
def read_user_admin(user_id: int = Path(..., ge=1), db: Session = Depends(get_db)):
    return _USER_PROFILE_ADMIN_SERVICE.read_user(db, user_id)

# delete user 
@router.delete(
    "/{user_id}",
    response_model=DeleteUserResponse,
    summary="Delete Actinia user and persist locally",
    description="Delete the Actinia user together with the corresponding local record. Requires admin or superadmin privileges.",
    responses={
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        403: error_response(
            "Admin privileges required.",
            "Admin privileges required.",
        ),
        404: error_response(
            "Requested user record was not found.",
            "Requested user record was not found.",
        ),
    },
)
def delete_user_endpoint(
    user_id: str = Path(..., description="Actinia username"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _USER_PROFILE_ADMIN_SERVICE.delete_user_admin(
        db,
        user_id=user_id,
        current_user=current_user,
    )
