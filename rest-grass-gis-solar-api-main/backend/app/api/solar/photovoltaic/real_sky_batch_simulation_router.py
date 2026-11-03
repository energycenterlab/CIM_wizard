from typing import Optional
import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import RealSkyBatchSimulationResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.photovoltaic.real_sky_batch_simulation import RealSkyBatchSimulationService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/real-sky-batch",
    response_model=RealSkyBatchSimulationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Real-sky PV simulation (Batch via REST, partitioned output)",
    description="Run a batch photovoltaic simulation for the authenticated session using uploaded weather data and return job, output, and configuration metadata.",
    responses={
        400: error_response(
            "Invalid simulation parameters, weather metadata, or inverter/model configuration.",
            "Invalid simulation parameters.",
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
def real_sky_batch_endpoint(
    # -----------------------------
    # Step 1: Weather input
    # -----------------------------
    weather_file: UploadFile = File(
        ...,
        description="Weather file (.csv, .parquet/.pq, or .epw).",
    ),
    weather_columns_json: str = Form(
        ...,
        description='JSON mapping e.g. {"dni":"DNI","dhi":"DHI","temp_air":"Tair","wind_speed":"Wspd","time_col_real":"time"}.',
    ),
    timestamp_format: Optional[str] = Form(
        None,
        description=(
            "Optional Python strftime format for weather timestamps. "
            "If omitted, timestamps are auto-detected. "
            "Examples: %Y-%m-%d %H:%M:%S, %Y-%m-%d %H:%M, %d/%m/%Y %H:%M, %m/%d/%Y %H:%M, %Y%m%d:%H%M."
        ),
    ),
    timezone: str = Form(
        "UTC",
        description=(
            "Timezone of naive weather timestamps as IANA name. "
            "Examples: UTC, Europe/Rome, Asia/Tehran."
        ),
    ),
    # -----------------------------
    # Step 2: Parallel configuration
    # -----------------------------
    ray_num_cpus: Optional[int] = Form(
        None,
        description="Number of CPUs for Ray parallelization",
    ),

    # -----------------------------
    # Step 7: PV sizing
    # -----------------------------
    power_density_W_per_m2: float = Form(
        180.0,
        description="PV power density in W/m^2 (typical 150–200)",
    ),
    gamma_pdc: float = Form(
        -0.003,
        description=(
            "PVWatts temperature coefficient of power in 1/degC "
            "(e.g. -0.00478 = -0.478%/degC). Must be <= 0 and >= -0.02."
        ),
    ),

    # -----------------------------
    # Step 8: Temperature model
    # -----------------------------
    temp_model: str = Form(
        "sapm",
        description=(
            'Temperature model for PV cell calculation. '
            '"sapm" = Sandia model (wind-sensitive, more detailed). '
            '"pvsyst" = PVSyst thermal model (industry standard heat-loss model).'
        ),
    ),
    temp_class: Optional[str] = Form(
        None,
        description=(
            "Thermal mounting configuration class. "
            "For sapm: glass_glass__open_rack, glass_glass__close_mount, "
            "glass_polymer__open_rack (default rooftop), glass_polymer__insulated_back. "
            "For pvsyst: freestanding (open rack), insulated, semi_integrated."
        ),
    ),

    # -----------------------------
    # Step 9: Output mode + inverter
    # -----------------------------
    output_mode: str = Form(
        "dc_ac",
        description='Output mode: "dc" or "dc_ac"',
    ),
    dc_ac_ratio: float = Form(
        1.2,
        description="DC/AC ratio (used only if output_mode=dc_ac)",
    ),
    eta_inv_nom: float = Form(
        0.96,
        description="PVWatts inverter nominal efficiency (used only if output_mode=dc_ac)",
    ),
    eta_inv_ref: float = Form(
        0.9637,
        description="PVWatts inverter reference efficiency (used only if output_mode=dc_ac)",
    ),

    # -----------------------------
    # Dependencies
    # -----------------------------
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    # --- Auth/session ---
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

    # --- Owner resolution (from logged-in user, no fallbacks) ---
    actinia_owner = resolve_actinia_owner(user, user_id)
    if not actinia_owner or not str(actinia_owner).strip():
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve actinia owner"},
        )

    # --- Validate ray_num_cpus (normalize to int if provided) ---
    if ray_num_cpus is not None:
        try:
            ray_num_cpus = int(ray_num_cpus)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_ray_num_cpus", "message": "ray_num_cpus must be an integer"},
            )
        if ray_num_cpus <= 0:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_ray_num_cpus", "message": "ray_num_cpus must be > 0"},
            )

    weather_columns: Optional[dict] = None
    filename = (weather_file.filename or "").lower()
    if not (filename.endswith(".csv") or filename.endswith(".parquet") or filename.endswith(".pq") or filename.endswith(".epw")):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unsupported_weather_file_type",
                "message": "Weather file must be csv (.csv), parquet (.parquet or .pq), or epw (.epw).",
            },
        )

    try:
        weather_columns = json.loads(weather_columns_json)
        if not isinstance(weather_columns, dict):
            raise ValueError
        weather_columns = {str(k).strip(): str(v).strip() for k, v in weather_columns.items()}
    except Exception:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_weather_columns_json", "message": "weather_columns_json must be a JSON object"},
        )

    required_keys = ["dni", "dhi", "temp_air", "wind_speed", "time_col_real"]
    missing = [k for k in required_keys if not weather_columns.get(k)]
    if missing:
        raise HTTPException(
            status_code=400,
            detail={"error": "weather_columns_missing", "missing_keys": missing},
        )

    # --- Validate PV params ---
    output_mode_norm = str(output_mode).strip().lower()
    if output_mode_norm not in {"dc", "dc_ac"}:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_output_mode", "message": "output_mode must be 'dc' or 'dc_ac'"},
        )

    if power_density_W_per_m2 <= 0:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_power_density", "message": "power_density_W_per_m2 must be > 0"},
        )

    if gamma_pdc > 0 or gamma_pdc < -0.02:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_gamma_pdc",
                "message": "gamma_pdc must be <= 0 and >= -0.02 (1/degC), e.g. -0.00478.",
            },
        )

    if output_mode_norm == "dc_ac":
        if dc_ac_ratio <= 0:
            raise HTTPException(status_code=400, detail={"error": "invalid_dc_ac_ratio"})
        if not (0 < eta_inv_nom <= 1.0):
            raise HTTPException(status_code=400, detail={"error": "invalid_eta_inv_nom"})
        if not (0 < eta_inv_ref <= 1.0):
            raise HTTPException(status_code=400, detail={"error": "invalid_eta_inv_ref"})

    # --- Validate temperature model params ---
    temp_model_norm = str(temp_model).strip().lower()
    if temp_model_norm not in {"sapm", "pvsyst"}:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_temp_model", "message": "temp_model must be 'sapm' or 'pvsyst'"},
        )
    sapm_classes = {
        "glass_glass__open_rack",
        "glass_glass__close_mount",
        "glass_polymer__open_rack",
        "glass_polymer__insulated_back",
    }

    pvsyst_classes = {
        "freestanding",
        "insulated",
        "semi_integrated",
    }

    if temp_class:
        temp_class_norm = temp_class.strip()

        if temp_model_norm == "sapm" and temp_class_norm not in sapm_classes:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_temp_class_for_sapm"},
            )

        if temp_model_norm == "pvsyst" and temp_class_norm not in pvsyst_classes:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_temp_class_for_pvsyst"},
            )
    else:
        temp_class_norm = None

    if temp_model_norm not in {"sapm", "pvsyst"}:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_temp_model", "message": "temp_model must be 'sapm' or 'pvsyst'"},
        )
    temp_class = temp_class.strip() if temp_class else None

    logger.info(
        "real-sky batch: starting",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "owner": actinia_owner,
            "weather_input_mode": "upload",
            "output_mode": output_mode_norm,
            "gamma_pdc": gamma_pdc,
            "temp_model": temp_model_norm,
            "temp_class": temp_class,
            "timestamp_format": timestamp_format,
            "timezone": timezone,
            "ray_num_cpus": ray_num_cpus,
        },
    )

    result = RealSkyBatchSimulationService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        weather_file=weather_file,
        weather_columns=weather_columns,
        timestamp_format=timestamp_format,
        timezone=timezone,
        ray_num_cpus=ray_num_cpus,
        power_density_W_per_m2=float(power_density_W_per_m2),
        output_mode=output_mode_norm,
        dc_ac_ratio=float(dc_ac_ratio),
        eta_inv_nom=float(eta_inv_nom),
        eta_inv_ref=float(eta_inv_ref),
        gamma_pdc=float(gamma_pdc),
        temp_model=temp_model_norm,
        temp_class=temp_class_norm,
    )

    logger.info(
        "real-sky batch: completed",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "out_root": result.get("out_root"),
            "result_rows_count": result.get("result_rows_count"),
        },
    )

    return result
