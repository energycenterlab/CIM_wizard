import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import BuildingsPreviewResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.terrain.buildings_preview import BuildingsPreviewService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.get(
    "/buildings-preview",
    response_model=BuildingsPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Export the uploaded buildings-footprint vector (Step 0) as WGS84 GeoJSON",
    description=(
        "Exports the buildings vector uploaded in Step 0 for the authenticated session, "
        "reprojected to WGS84, so it can be drawn directly on the Leaflet map."
    ),
    responses={
        400: error_response(
            "No buildings footprint found for this session, or invalid session.",
            "No buildings footprint found for this session. Run Step 0 (Upload DSM & Buildings) first.",
        ),
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        404: error_response(
            "Authenticated user record was not found.",
            "Authenticated user record was not found.",
        ),
    },
)
def buildings_preview_endpoint(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
):
    token = credentials.credentials
    session_row = _JWT_AUTH.validate_access_session_or_401(db, token)
    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_session", "message": "Session not found"},
        )

    session_id = int(session_row.id)
    user_id = int(session_row.user_id)

    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "user_not_found", "message": "User not found"},
        )

    actinia_owner = resolve_actinia_owner(user, user_id)

    logger.info(
        "buildings-preview: user_id=%s session_id=%s owner=%s",
        user_id,
        session_id,
        actinia_owner,
    )

    result = BuildingsPreviewService().run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
    )

    return result
