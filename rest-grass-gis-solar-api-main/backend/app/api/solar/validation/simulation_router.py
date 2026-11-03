import logging
import os
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.api_docs import error_response
from backend.app.config import settings
from backend.app.core.valkey_cache import ValkeyCacheService
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import ValidationSimulationResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.validation.validation_simulation import ValidationSimulationService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()
_VALKEY_CACHE = ValkeyCacheService()

# Defaults match the Cittadella validation system (631 kWp array on the Cittadella building).
CITTADELLA_DEFAULTS = {
    "latitude": 45.065264,
    "longitude": 7.659204,
    "altitude": 240.0,
    "tilt_deg": 25.0,
    "azimuth_deg": 180.0,
    "pdc0_w": 631000.0,
    "gamma_pdc": -0.0033,
    "pac0_w": 635000.0,
    "eta_inv": 0.98,
    "temp_model": "sapm",
    "temp_class": "open_rack_glass_polymer",
    "clearsky_model": "ineichen",
    "elevation_min_deg": 5.0,
}


@router.post(
    "/validation/simulate",
    response_model=ValidationSimulationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Run the 5-model irradiance + PV simulation for a validation system",
    description=(
        "Runs Model 1 (closure) and the 4 Model 2 decomposition variants (DISC/DIRINT/"
        "DIRINDEX/ERBS) through the PV chain (POA-Perez -> cell temperature -> PVWatts DC/AC), "
        "using the weather file uploaded in Step 7. Defaults match the Cittadella validation "
        "system; all parameters are overridable."
    ),
    responses={
        400: error_response(
            "No weather uploaded for this session, or invalid simulation parameters.",
            "No weather file found for this session. Run Step 7 (Weather Upload) first.",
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
def validation_simulate_endpoint(
    latitude: float = Form(CITTADELLA_DEFAULTS["latitude"]),
    longitude: float = Form(CITTADELLA_DEFAULTS["longitude"]),
    altitude: float = Form(CITTADELLA_DEFAULTS["altitude"]),
    tilt_deg: float = Form(CITTADELLA_DEFAULTS["tilt_deg"], description="PV panel tilt/slope in degrees."),
    azimuth_deg: float = Form(CITTADELLA_DEFAULTS["azimuth_deg"], description="PV panel azimuth (180=south)."),
    pdc0_w: float = Form(CITTADELLA_DEFAULTS["pdc0_w"], description="DC capacity in W."),
    gamma_pdc: float = Form(CITTADELLA_DEFAULTS["gamma_pdc"], description="Temperature coefficient of power, 1/degC."),
    pac0_w: float = Form(CITTADELLA_DEFAULTS["pac0_w"], description="AC/inverter capacity in W."),
    eta_inv: float = Form(CITTADELLA_DEFAULTS["eta_inv"], description="Inverter nominal efficiency."),
    temp_model: str = Form(CITTADELLA_DEFAULTS["temp_model"], description="'sapm' or 'pvsyst'."),
    temp_class: Optional[str] = Form(CITTADELLA_DEFAULTS["temp_class"]),
    clearsky_model: str = Form(CITTADELLA_DEFAULTS["clearsky_model"], description="pvlib clear-sky model."),
    elevation_min_deg: float = Form(
        CITTADELLA_DEFAULTS["elevation_min_deg"], description="Min sun elevation for kb/kd threshold."
    ),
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

    weather_context = _VALKEY_CACHE.get_validation_weather_context_for_session(
        user_id=user_id, session_id=session_id
    )
    if not weather_context:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "weather_context_not_found",
                "message": "No weather file found for this session. Run Step 7 (Weather Upload) first.",
            },
        )

    temp_model_norm = str(temp_model).strip().lower()
    if temp_model_norm not in {"sapm", "pvsyst"}:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_temp_model", "message": "temp_model must be 'sapm' or 'pvsyst'."},
        )

    host_dir = os.path.join(settings.WORKSPACE_TMP_HOST_ROOT, f"session_{session_id}", "validation")

    logger.info("validation simulate: user_id=%s session_id=%s", user_id, session_id)

    result = ValidationSimulationService().run(
        weather_context=weather_context,
        host_dir=host_dir,
        latitude=latitude,
        longitude=longitude,
        altitude=altitude,
        tilt_deg=tilt_deg,
        azimuth_deg=azimuth_deg,
        pdc0_w=pdc0_w,
        gamma_pdc=gamma_pdc,
        pac0_w=pac0_w,
        eta_inv=eta_inv,
        temp_model=temp_model_norm,
        temp_class=temp_class,
        clearsky_model=clearsky_model,
        elevation_min_deg=elevation_min_deg,
    )

    _VALKEY_CACHE.set_validation_simulation_context_for_session(
        user_id=user_id,
        session_id=session_id,
        result_parquet_path=result["result_parquet_path"],
        models=result["models"],
        measured_col=result.get("measured_col"),
        timezone=weather_context.get("timezone") or "UTC",
    )

    return {
        "status": "ok",
        "message": f"Simulation completed for {len(result['models'])} models.",
        "session_id": session_id,
        "models": result["models"],
        "measured_col": result.get("measured_col"),
        "row_count": result["row_count"],
        "peak_kw": result["peak_kw"],
        "error_metrics": result["error_metrics"],
    }
