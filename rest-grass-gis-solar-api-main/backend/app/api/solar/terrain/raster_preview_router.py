import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import RasterPreviewResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.terrain.raster_preview import RasterPreviewService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.get(
    "/raster-preview",
    response_model=RasterPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Render a terrain raster as a colorized PNG preview with WGS84 bounds",
    description=(
        "Renders the requested terrain layer (dsm / smoothed_dsm / slope / aspect / horizon) for the "
        "authenticated session's mapset as a base64-encoded PNG, together with its WGS84 "
        "bounding box, so it can be displayed as a map overlay. layer=horizon additionally "
        "requires a `raster` query param naming one of the direction rasters returned by "
        "POST /solar/horizon (e.g. horizon_DSM_000)."
    ),
    responses={
        400: error_response(
            "Requested layer not yet produced for this session, or invalid layer name.",
            "No smoothed DSM/slope/aspect found for this session. Run Step 1 (Slope & Aspect) first.",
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
def raster_preview_endpoint(
    layer: str = Query(..., description="One of: dsm, smoothed_dsm, slope, aspect, horizon"),
    raster: Optional[str] = Query(
        None,
        description="Required when layer=horizon: exact output raster name from POST /solar/horizon's `outputs` list.",
    ),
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
        "raster-preview: user_id=%s session_id=%s layer=%s owner=%s",
        user_id,
        session_id,
        layer,
        actinia_owner,
    )

    result = RasterPreviewService().run(
        db=db,
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        layer=layer,
        raster=raster,
    )

    return result
