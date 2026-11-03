from typing import Dict, Optional
import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import FastHorizonPVSimulationResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.photovoltaic.fast_horizon_pv_simulation import (
    FastHorizonPVSimulationService,
)


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()

_SAPM_CLASSES = {
    "glass_glass__open_rack",
    "glass_glass__close_mount",
    "glass_polymer__open_rack",
    "glass_polymer__insulated_back",
}
_PVSYST_CLASSES = {
    "freestanding",
    "insulated",
    "semi_integrated",
}
def _normalize_optional_str(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


@router.post(
    "/fast-horizon-pv-simulation",
    response_model=FastHorizonPVSimulationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Fast Horizon-Based PV Simulation",
    description=(
        "Run an alternative fast horizon-based PV simulation branch for the authenticated session. "
        "This endpoint reuses existing horizon-analysis outputs and does not rerun horizon analysis. "
        "It runs on the full suitable-area dataset, either from an uploaded suitable-areas file or from "
        "existing workflow context. Weather input may come from an uploaded weather file or from an existing "
        "workflow-context weather dataset. Uploaded weather requires weather_columns_json. Outputs are intended "
        "to be persisted and returned as metadata, paths, and summaries. "
        "Missing prerequisite: horizon analysis outputs not found. Run the horizon service first."
    ),
    responses={
        400: error_response(
            "Invalid simulation parameters, weather upload metadata, or temperature/inverter configuration.",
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
            ["body", "power_density_W_per_m2"],
            msg="Input should be a valid number",
            type_="float_parsing",
            input_value="invalid",
        ),
    },
)
def fast_horizon_pv_simulation_endpoint(
    suitable_areas_file: UploadFile | None = File(
        default=None,
        description=(
            "Optional suitable-areas polygon dataset. If omitted, the service will later try to resolve "
            "an existing suitable-areas artifact from workflow context."
        ),
    ),
    suitable_area_id_column: Optional[str] = Form(
        default=None,
        description="Optional source column name for suitable_area_id in uploaded suitable areas.",
    ),
    effective_area_column: Optional[str] = Form(
        default=None,
        description="Optional source column name for effective_area_m2 in uploaded suitable areas.",
    ),
    slope_mean_column: Optional[str] = Form(
        default=None,
        description="Optional source column name for slope_mean in uploaded suitable areas.",
    ),
    aspect_mean_column: Optional[str] = Form(
        default=None,
        description="Optional source column name for aspect_mean in uploaded suitable areas.",
    ),
    weather_file: UploadFile | None = File(
        default=None,
        description=(
            "Optional weather file (.csv, .parquet/.pq, or .epw). If omitted, the service will later try "
            "to resolve an existing weather dataset from workflow context."
        ),
    ),
    weather_columns_json: Optional[str] = Form(
        default=None,
        description=(
            'JSON column mapping for uploaded weather, e.g. '
            '{"dni":"DNI","dhi":"DHI","temp_air":"Tair","wind_speed":"Wspd","time_col_real":"time"}. '
            "Required only when weather_file is uploaded."
        ),
    ),
    timestamp_format: Optional[str] = Form(
        default=None,
        description=(
            "Optional Python strftime format for uploaded weather timestamps. If omitted, timestamps are "
            "auto-detected where supported. Examples: %Y-%m-%d %H:%M:%S, %Y-%m-%d %H:%M, %d/%m/%Y %H:%M."
        ),
    ),
    power_density_W_per_m2: float = Form(
        180.0,
        description="PV power density in W/m^2.",
    ),
    gamma_pdc: float = Form(
        -0.003,
        description=(
            "PVWatts temperature coefficient of power in 1/degC "
            "(e.g. -0.00478 = -0.478%/degC). Must be <= 0 and >= -0.02."
        ),
    ),
    temp_model: str = Form(
        "sapm",
        description="Temperature model for PV cell calculation. Allowed values: sapm, pvsyst.",
    ),
    temp_class: Optional[str] = Form(
        None,
        description=(
            "Optional thermal mounting class. "
            "For sapm: glass_glass__open_rack, glass_glass__close_mount, "
            "glass_polymer__open_rack, glass_polymer__insulated_back. "
            "For pvsyst: freestanding, insulated, semi_integrated."
        ),
    ),
    output_mode: str = Form(
        "dc_ac",
        description='Output mode: "dc" or "dc_ac".',
    ),
    dc_ac_ratio: float = Form(
        1.2,
        description="DC/AC ratio, used when output_mode is dc_ac.",
    ),
    eta_inv_nom: float = Form(
        0.96,
        description="PVWatts inverter nominal efficiency, used when output_mode is dc_ac.",
    ),
    eta_inv_ref: float = Form(
        0.9637,
        description="PVWatts inverter reference efficiency, used when output_mode is dc_ac.",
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

    suitable_area_id_column = _normalize_optional_str(suitable_area_id_column)
    effective_area_column = _normalize_optional_str(effective_area_column)
    slope_mean_column = _normalize_optional_str(slope_mean_column)
    aspect_mean_column = _normalize_optional_str(aspect_mean_column)
    timestamp_format = _normalize_optional_str(timestamp_format)

    weather_columns: Optional[Dict[str, str]] = None
    if weather_file is not None:
        filename = (weather_file.filename or "").lower()
        if not (
            filename.endswith(".csv")
            or filename.endswith(".parquet")
            or filename.endswith(".pq")
            or filename.endswith(".epw")
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "unsupported_weather_file_type",
                    "message": "Weather file must be csv (.csv), parquet (.parquet or .pq), or epw (.epw).",
                },
            )
        if not weather_columns_json or not str(weather_columns_json).strip():
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "weather_columns_required",
                    "message": "weather_columns_json is required when weather_file is provided.",
                },
            )
        try:
            parsed = json.loads(weather_columns_json)
            if not isinstance(parsed, dict):
                raise ValueError
            weather_columns = {
                str(k).strip(): str(v).strip()
                for k, v in parsed.items()
                if str(k).strip() and str(v).strip()
            }
        except Exception:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_weather_columns_json",
                    "message": "weather_columns_json must be a JSON object.",
                },
            )

        required_keys = ["dni", "dhi", "temp_air", "wind_speed", "time_col_real"]
        missing = [k for k in required_keys if not weather_columns.get(k)]
        if missing:
            raise HTTPException(
                status_code=400,
                detail={"error": "weather_columns_missing", "missing_keys": missing},
            )
    elif weather_columns_json and str(weather_columns_json).strip():
        raise HTTPException(
            status_code=400,
            detail={
                "error": "weather_columns_without_weather_file",
                "message": "weather_columns_json may only be provided together with weather_file.",
            },
        )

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

    temp_model_norm = str(temp_model).strip().lower()
    if temp_model_norm not in {"sapm", "pvsyst"}:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_temp_model", "message": "temp_model must be 'sapm' or 'pvsyst'"},
        )

    temp_class_norm = _normalize_optional_str(temp_class)
    if temp_class_norm:
        if temp_model_norm == "sapm" and temp_class_norm not in _SAPM_CLASSES:
            raise HTTPException(status_code=400, detail={"error": "invalid_temp_class_for_sapm"})
        if temp_model_norm == "pvsyst" and temp_class_norm not in _PVSYST_CLASSES:
            raise HTTPException(status_code=400, detail={"error": "invalid_temp_class_for_pvsyst"})

    logger.info(
        "fast-horizon pv simulation: request validated",
        extra={
            "user_id": user_id,
            "session_id": session_id,
            "owner": actinia_owner,
            "has_suitable_areas_upload": bool(suitable_areas_file),
            "weather_input_mode": "upload" if weather_file is not None else "resolve_existing_artifact",
            "output_mode": output_mode_norm,
            "gamma_pdc": gamma_pdc,
            "temp_model": temp_model_norm,
            "temp_class": temp_class_norm,
            "timestamp_format": timestamp_format,
        },
    )

    return FastHorizonPVSimulationService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        suitable_areas_file=suitable_areas_file,
        suitable_area_id_column=suitable_area_id_column,
        effective_area_column=effective_area_column,
        slope_mean_column=slope_mean_column,
        aspect_mean_column=aspect_mean_column,
        weather_file=weather_file,
        weather_columns=weather_columns,
        timestamp_format=timestamp_format,
        power_density_W_per_m2=float(power_density_W_per_m2),
        output_mode=output_mode_norm,
        dc_ac_ratio=float(dc_ac_ratio),
        eta_inv_nom=float(eta_inv_nom),
        eta_inv_ref=float(eta_inv_ref),
        gamma_pdc=float(gamma_pdc),
        temp_model=temp_model_norm,
        temp_class=temp_class_norm,
    )
