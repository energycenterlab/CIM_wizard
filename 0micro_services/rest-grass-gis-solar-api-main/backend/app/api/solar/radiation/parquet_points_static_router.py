import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.api.api_docs import error_response
from backend.app.schemas.solar import PointsStaticParquetResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.artifacts.parquet_points_static import PointsStaticParquetService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/points-static-parquet",
    response_model=PointsStaticParquetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Build rooftop points-static parquet artifacts",
    description="Generate static rooftop point parquet outputs together with associated clear-sky timeseries metadata for the authenticated session.",
    responses={
        400: error_response(
            "Invalid points-static workflow inputs or missing prerequisite datasets.",
            "Invalid workflow preconditions or missing prerequisite datasets.",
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
def points_static_parquet_endpoint(
    nprocs: int = Query(
        default=10,
        ge=1,
        le=32,
        description="Number of parallel processes for the timeseries phase (default 10).",
    ),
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

    actinia_owner = resolve_actinia_owner(user=user, user_id=user_id)
    if not actinia_owner:
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve actinia owner"},
        )

    result = PointsStaticParquetService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        nprocs=nprocs,
    )

    return result