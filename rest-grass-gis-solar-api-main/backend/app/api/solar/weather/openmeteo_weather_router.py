from typing import Optional
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import OpenMeteoWeatherResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.photovoltaic.real_sky_batch_simulation import RealSkyBatchSimulationService
from backend.app.services.solar.weather.openmeteo_weather import OpenMeteoWeatherService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/weather/open-meteo",
    response_model=OpenMeteoWeatherResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Fetch Open-Meteo weather and persist parquet artifact",
    description="Fetch weather data from Open-Meteo for the authenticated session, resample it to the backend target cadence, and return the generated parquet artifact metadata.",
    responses={
        400: error_response(
            "Invalid weather query inputs or weather parquet generation failed.",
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
            "Invalid weather form payload.",
            ["body", "start_date"],
        ),
    },
)
def weather_open_meteo_endpoint(
    start_date: str = Form(..., description="Start date in YYYY-MM-DD."),
    end_date: str = Form(..., description="End date in YYYY-MM-DD."),
    timezone: str = Form("UTC", description="IANA timezone name. Time axis is forced to UTC in fetch."),
    latitude: Optional[float] = Form(
        None,
        description="Optional latitude in degrees for weather query. If omitted, resolved from suitable areas.",
    ),
    longitude: Optional[float] = Form(
        None,
        description="Optional longitude in degrees for weather query. If omitted, resolved from suitable areas.",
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

    actinia_owner = resolve_actinia_owner(user, user_id)
    if not actinia_owner or not str(actinia_owner).strip():
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve actinia owner"},
        )

    logger.info(
        "weather/open-meteo: starting",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "owner": actinia_owner,
            "start_date": start_date,
            "end_date": end_date,
            "timezone": timezone,
            "latitude": latitude,
            "longitude": longitude,
        },
    )

    result = RealSkyBatchSimulationService(db=db).run_open_meteo_weather_parquet(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        start_date=start_date,
        end_date=end_date,
        timezone=timezone,
        latitude=latitude,
        longitude=longitude,
        weather_service=OpenMeteoWeatherService(),
    )

    logger.info(
        "weather/open-meteo: completed",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "weather_parquet_path": result.get("weather_parquet_path"),
            "row_count": result.get("row_count"),
            "weather_query_source": result.get("weather_query_source"),
        },
    )
    return result
