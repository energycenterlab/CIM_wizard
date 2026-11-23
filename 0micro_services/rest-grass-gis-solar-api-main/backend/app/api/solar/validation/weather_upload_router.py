import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import ValidationWeatherUploadResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.validation.weather_upload import ValidationWeatherUploadService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()
_VALKEY_CACHE = ValkeyCacheService()

# Defaults match the PoliTo Cittadella station file format used for validation.
POLITO_DEFAULTS = {
    "time_col": "timestamp_nodst",
    "ghi_col": "RadGLOBale",
    "dni_col": "R_DIR_n",
    "dhi_col": "R_DIFF",
    "temp_air_col": "TempARIA",
    "wind_speed_col": "VELVento",
    "measured_pv_col": "PV Cittadella",
    "timezone": "Etc/GMT-1",
}


@router.post(
    "/validation/weather-upload",
    response_model=ValidationWeatherUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a merged station weather file for the PV-model validation pipeline",
    description=(
        "Uploads and validates a merged weather CSV/XLSX (e.g. the merged PoliTo Cittadella "
        "station file) for the authenticated session. Column names default to the PoliTo "
        "station's own headers but can be overridden for other stations."
    ),
    responses={
        400: error_response(
            "Invalid weather file, missing columns, or unparseable timestamps.",
            "One or more mapped columns were not found in the uploaded file.",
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
            "Invalid multipart form payload.",
            ["body", "weather_file"],
        ),
    },
)
def validation_weather_upload_endpoint(
    weather_file: UploadFile = File(..., description="Merged station weather file (.csv or .xlsx)."),
    time_col: str = Form(POLITO_DEFAULTS["time_col"]),
    ghi_col: str = Form(POLITO_DEFAULTS["ghi_col"]),
    dni_col: str = Form(POLITO_DEFAULTS["dni_col"]),
    dhi_col: str = Form(POLITO_DEFAULTS["dhi_col"]),
    temp_air_col: str = Form(POLITO_DEFAULTS["temp_air_col"]),
    wind_speed_col: str = Form(POLITO_DEFAULTS["wind_speed_col"]),
    measured_pv_col: Optional[str] = Form(POLITO_DEFAULTS["measured_pv_col"]),
    timezone: str = Form(POLITO_DEFAULTS["timezone"]),
    timestamp_format: Optional[str] = Form(None),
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

    host_dir = os.path.join(settings.WORKSPACE_TMP_HOST_ROOT, f"session_{session_id}", "validation")

    logger.info(
        "validation weather-upload: user_id=%s session_id=%s filename=%s",
        user_id,
        session_id,
        weather_file.filename,
    )

    result = ValidationWeatherUploadService().run(
        weather_file=weather_file,
        host_dir=host_dir,
        time_col=time_col,
        ghi_col=ghi_col,
        dni_col=dni_col,
        dhi_col=dhi_col,
        temp_air_col=temp_air_col,
        wind_speed_col=wind_speed_col,
        measured_pv_col=measured_pv_col,
        timezone_name=timezone,
        timestamp_format=timestamp_format,
    )

    _VALKEY_CACHE.set_validation_weather_context_for_session(
        user_id=user_id,
        session_id=session_id,
        weather_host_path=result["weather_host_path"],
        column_map=result["column_map"],
        time_col_real=result["time_col_real"],
        timezone=result["timezone"],
        timestamp_format=result.get("timestamp_format"),
        row_count=result["row_count"],
        first_timestamp=result["first_timestamp"],
        last_timestamp=result["last_timestamp"],
    )

    return {
        "status": "ok",
        "message": f"Weather file uploaded: {result['row_count']} rows.",
        "session_id": session_id,
        "row_count": result["row_count"],
        "first_timestamp": result["first_timestamp"],
        "last_timestamp": result["last_timestamp"],
        "column_map": result["column_map"],
        "timezone": result["timezone"],
        "available_columns": result["available_columns"],
    }
