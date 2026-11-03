from typing import Optional
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import HorizonResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.radiation.horizon import HorizonService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/horizon",
    response_model=HorizonResponse,
    status_code=status.HTTP_200_OK,
    summary="Horizon analysis on smoothed DSM",
    description="Run GRASS-based horizon analysis for the authenticated session and return the generated horizon outputs and execution metadata.",
    responses={
        400: error_response(
            "Invalid horizon parameters or missing terrain prerequisites.",
            "Invalid query or form parameters.",
        ),
        401: error_response(
            "Missing, invalid, or expired access token.",
            "Missing, invalid, or expired access token.",
        ),
        404: error_response(
            "Authenticated user record was not found.",
            "Authenticated user record was not found.",
        ),
        422: validation_error_response(
            "Invalid horizon form payload.",
            ["body", "step"],
            msg="Input should be a valid number",
            type_="float_parsing",
            input_value="invalid",
        ),
    },
)
def horizon_endpoint(
    step: float = Form(20.0, description="Angle step between directions in degrees."),
    maxdistance_m: float = Form(10000.0, description="Maximum search distance in meters."),
    distance: float = Form(0.5, description="r.horizon distance in [0.5, 1.5]."),
    nprocs: int = Form(8, description="Number of processes for GRASS parallel run."),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    token = credentials.credentials
    session_row = _JWT_AUTH.validate_access_session_or_401(db, token)
    if session_row is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "invalid_session", "message": "Session not found"},
        )

    session_id = int(session_row.id)
    user_id = int(session_row.user_id)

    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(
            status_code=404,
            detail={"error": "user_not_found", "message": "User not found"},
        )

    actinia_owner = resolve_actinia_owner(user, user_id)
    if not actinia_owner or not str(actinia_owner).strip():
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve owner from logged-in user"},
        )

    logger.info(
        "horizon called: user_id=%s session_id=%s owner=%s step=%s maxdistance_m=%s distance=%s nprocs=%s",
        user_id, session_id, actinia_owner, step, maxdistance_m, distance, nprocs
    )

    result = HorizonService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        step=step,
        distance=distance,
        maxdistance_m=maxdistance_m,
        nprocs=nprocs,
    )

    outputs = result.get("outputs") or []
    logger.info(
        "horizon done: user_id=%s session_id=%s owner=%s location=%s mapset=%s outputs=%s",
        user_id, session_id, actinia_owner, result.get("location"), result.get("mapset"), len(outputs)
    )

    return result
