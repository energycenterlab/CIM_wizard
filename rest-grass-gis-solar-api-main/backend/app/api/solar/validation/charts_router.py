import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.api_docs import error_response
from backend.app.core.valkey_cache import ValkeyCacheService
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import ValidationChartResponse
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.validation.charts import render_daily_profile_chart, render_monthly_chart


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()
_VALKEY_CACHE = ValkeyCacheService()


@router.get(
    "/validation/chart",
    response_model=ValidationChartResponse,
    status_code=status.HTTP_200_OK,
    summary="Render a validation analysis chart (daily profile or monthly energy comparison)",
    description=(
        "chart_type=daily_profile: up to 3 dates, power [kW] vs time of day for the chosen models. "
        "chart_type=monthly: a 4-panel daily-energy [kWh] comparison (DISC/DIRINT/DIRINDEX/ERBS) "
        "for one calendar month; requires all 4 Model-2 variants to have been simulated."
    ),
    responses={
        400: error_response(
            "No simulation results for this session, or invalid chart parameters.",
            "No simulation results found for this session. Run Step 8 (Simulation) first.",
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
def validation_chart_endpoint(
    chart_type: str = Query(..., description="'daily_profile' or 'monthly'"),
    dates: Optional[List[str]] = Query(
        None, description="daily_profile: 1-3 ISO dates (YYYY-MM-DD), e.g. ?dates=2020-05-05&dates=2020-05-15"
    ),
    models: Optional[List[str]] = Query(
        None,
        description="daily_profile: which models to plot, e.g. ?models=model1&models=model2_erbs. "
        "Default: model1,model2_erbs.",
    ),
    year: Optional[int] = Query(None, description="monthly: calendar year, e.g. 2020"),
    month: Optional[int] = Query(None, description="monthly: calendar month 1-12"),
    mode: str = Query("auto", description="monthly: 'auto' | 'sim_under' | 'sim_over'"),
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

    user = db.get(User, user_id) if hasattr(db, "get") else db.query(User).get(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "user_not_found", "message": "User not found"},
        )

    sim_context = _VALKEY_CACHE.get_validation_simulation_context_for_session(
        user_id=user_id, session_id=session_id
    )
    if not sim_context:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "simulation_context_not_found",
                "message": "No simulation results found for this session. Run Step 8 (Simulation) first.",
            },
        )

    chart_type_norm = (chart_type or "").strip().lower()
    result_parquet_path = sim_context["result_parquet_path"]
    measured_col_present = bool(sim_context.get("measured_col"))

    if chart_type_norm == "daily_profile":
        chosen_models = models or ["model1", "model2_erbs"]
        result = render_daily_profile_chart(
            result_parquet_path=result_parquet_path,
            dates=dates or [],
            models=chosen_models,
            measured_col_present=measured_col_present,
        )
    elif chart_type_norm == "monthly":
        if year is None or month is None:
            raise HTTPException(
                status_code=400,
                detail={"error": "missing_month", "message": "chart_type=monthly requires both year and month."},
            )
        result = render_monthly_chart(
            result_parquet_path=result_parquet_path,
            year=year,
            month=month,
            mode=mode,
        )
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_chart_type",
                "message": f"chart_type must be 'daily_profile' or 'monthly'; got {chart_type!r}.",
            },
        )

    return {
        "status": "ok",
        "message": f"Rendered {chart_type_norm} chart.",
        "session_id": session_id,
        "chart_type": chart_type_norm,
        "png_base64": result["png_base64"],
    }
