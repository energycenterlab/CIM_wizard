from typing import Optional
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner, resolve_location_user_tag
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import SyntheticDSMResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.terrain.synthetic_dsm import SyntheticDSMService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/upload-and-synthetic-dsm",
    response_model=SyntheticDSMResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload building vector (+ optional DSM/DTM) and build synthetic DSM in a single pipeline",
    description="Upload terrain inputs, construct a synthetic DSM workflow for the authenticated session, and return the generated GRASS resource metadata.",
    responses={
        400: error_response(
            "Invalid numeric parameter values or inconsistent slope/raster settings.",
            "Invalid request payload.",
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
            "Invalid upload payload or EPSG form value.",
            ["body", "buildings_input"],
        ),
    },
)
def upload_and_synthetic_dsm_endpoint(
    # Required building footprints
    buildings_input: UploadFile = File(
        ..., description="Building footprint vector dataset (e.g. Shapefile/GeoPackage)"
    ),
    epsg: Optional[str] = Form(
        default=None,
        description=(
            "Optional EPSG override (e.g. 32632). "
            "Leave empty to autodetect from the vector dataset."
        ),
    ),
    # Optional: attribute-based height column
    height_source_col: Optional[str] = Form(
        default=None,
        description=(
            "Name of the height column in the building footprint vector. "
            "If omitted or empty, heights will be derived from DSM+DTM (if both are provided)."
        ),
    ),
    # Optional: DSM/DTM rasters for raster-based heights
    dsm_input: UploadFile | None = File(
        default=None,
        description="Optional DSM raster (GeoTIFF). Used together with DTM when no height column is provided.",
    ),
    dtm_input: UploadFile | None = File(
        default=None,
        description="Optional DTM raster (GeoTIFF). Used together with DSM when no height column is provided.",
    ),
    # Other parameters
    slope_min_deg: float = Form(23.0, description="Minimum random slope value in degrees (inclusive)"),
    slope_max_deg: float = Form(30.0, description="Maximum random slope value in degrees (exclusive upper bound)"),
    step_m: float = Form(1.0, description="Buffer step in meters for each ring"),
    res_m: float = Form(1.0, description="Target ground resolution in meters for the DSM region"),
    # Auth / DB
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    # 1) Validate access token and resolve session
    token = credentials.credentials
    session_row = _JWT_AUTH.validate_access_session_or_401(db, token)
    if session_row is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "invalid_session", "message": "Session not found"},
        )

    session_id = int(session_row.id)
    user_id = int(session_row.user_id)
    mapset_name = f"session_{session_id}"

    # 2) Parse EPSG (if provided)
    epsg_int: Optional[int] = None
    if epsg is not None and epsg.strip():
        try:
            epsg_int = int(epsg)
        except Exception:
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_epsg", "message": f"EPSG must be an integer (e.g. 32632); got: {epsg!r}"},
            )

    # 3) Basic parameter sanity checks (API level)
    try:
        slope_min = float(slope_min_deg)
        slope_max = float(slope_max_deg)
        step_val = float(step_m)
        res_val = float(res_m)
    except Exception:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_params", "message": "slope_min_deg, slope_max_deg, step_m, res_m must be numeric."},
        )

    if step_val <= 0:
        raise HTTPException(status_code=400, detail={"error": "invalid_step_m", "message": "step_m must be > 0."})
    if res_val <= 0:
        raise HTTPException(status_code=400, detail={"error": "invalid_res_m", "message": "res_m must be > 0."})
    if slope_min < 0 or slope_max <= 0 or slope_min >= slope_max:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_slope_range",
                "message": "Require 0 <= slope_min_deg < slope_max_deg.",
            },
        )

    # 4) User retrieval (consistency with other endpoints)
    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail={"error": "user_not_found", "message": "User not found"})
    actinia_owner = resolve_actinia_owner(user, user_id)
    location_user_tag = resolve_location_user_tag(user, user_id)

    logger.info(
        "upload+syntheticDSM: starting",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "mapset": mapset_name,
            "epsg_override": epsg_int,
            "has_dsm": dsm_input is not None,
            "has_dtm": dtm_input is not None,
            "height_source_col": (height_source_col or "").strip(),
            "step_m": step_val,
            "res_m": res_val,
        },
    )

    # 6) Run service
    result = SyntheticDSMService().run(
        db=db,
        user_id=user_id,
        session_id=session_id,
        mapset_name=mapset_name,
        buildings_input=buildings_input,
        dsm_input=dsm_input,
        dtm_input=dtm_input,
        epsg=epsg_int,
        actinia_owner=actinia_owner,
        location_user_tag=location_user_tag,
        height_source_col=(height_source_col or ""),
        slope_min_deg=slope_min,
        slope_max_deg=slope_max,
        step_m=step_val,
        res_m=res_val,
    )

    logger.info(
        "upload+syntheticDSM: done user_id=%s session_id=%s location=%s mapset=%s vector=%s",
        user_id,
        session_id,
        result.get("location"),
        result.get("mapset"),
        result.get("vector"),
    )

    return result
