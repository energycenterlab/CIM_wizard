from typing import Optional
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner, resolve_location_user_tag
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import RealDSMResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.terrain.real_dsm import RealDSMService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/upload-real-dsm",
    response_model=RealDSMResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload user-provided DSM (1 m or finer) and import it into GRASS",
    description="Upload a real DSM together with building footprints, import the data into the authenticated session mapset, and return the resulting terrain resource metadata.",
    responses={
        400: error_response(
            "Invalid dataset inputs or DSM import preconditions.",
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
            ["body", "dsm_file_input"],
        ),
    },
)
def upload_real_dsm_endpoint(
    dsm_file_input: UploadFile = File(...),
    buildings_file_input: UploadFile = File(...),
    epsg: Optional[str] = Form(default=None),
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
    mapset_name = f"session_{session_id}"

    epsg_int: Optional[int] = None
    if epsg is not None and epsg != "":
        try:
            epsg_int = int(epsg)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "invalid_epsg",
                    "message": f"EPSG must be an integer (e.g. 32632); got: {epsg!r}",
                },
            )

    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "user_not_found", "message": "User not found"},
        )

    grass_username = resolve_actinia_owner(user, user_id)
    location_user_tag = resolve_location_user_tag(user, user_id)

    logger.info(
        "upload-real-dsm: starting user_id=%s session_id=%s mapset=%s epsg_override=%s owner=%s footprint=%s",
        user_id,
        session_id,
        mapset_name,
        epsg_int,
        grass_username,
        getattr(buildings_file_input, "filename", None),
    )

    result = RealDSMService().run(
        db=db,
        user_id=user_id,
        mapset_name=mapset_name,
        dsm_file_input=dsm_file_input,
        buildings_file_input=buildings_file_input,
        epsg=epsg_int,
        actinia_owner=grass_username,
        location_user_tag=location_user_tag,
    )

    return result
