import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.api.api_docs import error_response
from backend.app.schemas.solar import AreaClearskyMeansParquetResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.artifacts.parquet_area_clearsky_means import (
    AreaClearskyMeansParquetService,
)


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/area-clearsky-means-parquet",
    response_model=AreaClearskyMeansParquetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Build area-level clear-sky means parquet artifact",
    description="Aggregate point-level clear-sky parquet inputs into area-level parquet outputs for the authenticated session and return the generated dataset metadata.",
    responses={
        400: error_response(
            "Invalid area clear-sky means workflow inputs or missing prerequisites.",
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
def area_clearsky_means_parquet_endpoint(
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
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

    logger.info(
        "starting endpoint",
        extra={"user_id": user_id, "session_id": session_id},
    )

    # Note: System 2.3 is GRASS-free and runs fully in Python using parquet inputs.
    result = AreaClearskyMeansParquetService(db=db).run(
        user_id=user_id,
        session_id=session_id,
    )

    logger.info(
        "done endpoint",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "location": result.get("location"),
            "mapset": result.get("mapset"),
            "out_dir": result.get("out_dir"),
            "partitions_processed": result.get("partitions_processed"),
            "rows_written_total": result.get("rows_written_total"),
        },
    )

    return result
