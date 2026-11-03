from typing import Optional
import logging
import re

from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import SolarRadiationResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.radiation.rsun_hourly import RSunHourlyService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/solar-radiation",
    response_model=SolarRadiationResponse,
    status_code=status.HTTP_200_OK,
    summary="Run r.sun solar radiation analysis on smoothed DSM",
    description="Execute hourly solar radiation analysis for the authenticated session and return the generated output manifest and execution metadata.",
    responses={
        400: error_response(
            "Invalid analysis parameters such as Linke values or process counts.",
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
            "Invalid radiation form payload.",
            ["body", "horizon_step"],
            msg="Input should be a valid number",
            type_="float_parsing",
            input_value="invalid",
        ),
    },
)
def solar_radiation_endpoint(
    horizon_step: float = Form(20.0),
    albedo_value: float = Form(0.2),
    nprocs: int = Form(10),
    linke_values_str: str = Form("3.5,4.3,4.0,4.2,4.6,4.6,4.4,4.5,4.3,4.0,4.4,4.4"),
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

    # --- Sanitize nprocs at API level ---
    try:
        nprocs = int(nprocs)
    except Exception:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_nprocs", "message": "nprocs must be an integer."},
        )

    NPROCS_MIN = 1
    NPROCS_MAX = 64
    if nprocs < NPROCS_MIN or nprocs > NPROCS_MAX:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_nprocs_range",
                "message": f"nprocs must be between {NPROCS_MIN} and {NPROCS_MAX}.",
            },
        )

    # --- Owner resolution (from logged-in user, no fallbacks) ---
    actinia_owner = resolve_actinia_owner(user, user_id)
    if not actinia_owner or not str(actinia_owner).strip():
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve owner from logged-in user"},
        )

    # --- Parse linke_values_str ---
    linke_values = None
    if linke_values_str and linke_values_str.strip():
        parts = [p.strip() for p in re.split(r"[;,]", linke_values_str) if p.strip()]
        if len(parts) != 12:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_linke_values", "message": f"Expected 12 values, got {len(parts)}."},
            )
        try:
            linke_values = [float(p) for p in parts]
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_linke_values_format", "message": "All Linke values must be numeric."},
            )

    logger.info(
        "rsun: starting endpoint",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "owner": actinia_owner,
            "nprocs_requested": nprocs,
        },
    )

    result = RSunHourlyService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        horizon_basename="horizon_DSM",
        horizon_step=horizon_step,
        albedo_value=albedo_value,
        nprocs=nprocs,
        linke_values=linke_values,
    )

    return result
