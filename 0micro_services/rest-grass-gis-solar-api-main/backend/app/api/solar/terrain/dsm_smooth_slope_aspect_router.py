import logging

from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.api.api_docs import error_response
from backend.app.schemas.solar import DSMSmoothSlopeAspectResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.terrain.dsm_smooth_slope_aspect import (
    DSMSmoothSlopeAspectService,
    parse_smoothing_spec,
)


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/dsm-smooth-and-slope-aspect",
    response_model=DSMSmoothSlopeAspectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Smooth DSM and compute slope/aspect",
    description="Run DSM smoothing for the authenticated session and return the derived smoothed DSM, slope raster, and aspect raster references.",
    responses={
        400: error_response(
            "Invalid workflow preconditions or missing terrain inputs.",
            "Invalid workflow preconditions or missing terrain inputs.",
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
def dsm_smooth_and_slope_aspect_endpoint(
    smoothing: str = Form(
        "default",
        description=(
            "r.neighbors chain applied before slope/aspect. 'default' = average:7,median:3 "
            "(for measured, noisy DSMs); 'none' = no smoothing (for model-derived DSMs with exact "
            "roof planes, e.g. rasterized CityGML); or a custom chain such as 'average:3,median:3' "
            "(methods average, median, mode, minimum, maximum; odd sizes 3-25)."
        ),
    ),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
):
    try:
        smoothing_pipeline = parse_smoothing_spec(smoothing)
    except ValueError as ex:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_smoothing", "message": str(ex)},
        )

    # 1) Validate token and load session
    token = credentials.credentials
    session_row = _JWT_AUTH.validate_access_session_or_401(db, token)
    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_session", "message": "Session not found"},
        )

    session_id = int(session_row.id)
    user_id = int(session_row.user_id)

    # 2) Load user and resolve owner from logged-in user
    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "user_not_found", "message": "User not found"},
        )

    actinia_owner = resolve_actinia_owner(user=user, user_id=user_id)
    if not actinia_owner or not str(actinia_owner).strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "owner_missing", "message": "Could not resolve owner from logged-in user"},
        )

    # 3) Call service (location/mapset are resolved from DB context in the service)
    result = DSMSmoothSlopeAspectService().run(
        db=db,
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        smoothing_pipeline=smoothing_pipeline,
    )

    logger.info(
        "dsm-smooth-and-slope-aspect: user_id=%s session_id=%s owner=%s location=%s mapset=%s input_dsm=%s",
        user_id,
        session_id,
        actinia_owner,
        result.get("location"),
        result.get("mapset"),
        result.get("input_dsm_raster"),
    )

    return result
