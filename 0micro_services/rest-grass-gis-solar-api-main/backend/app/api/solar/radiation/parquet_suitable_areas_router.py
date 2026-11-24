from typing import Optional
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.api.solar.actinia_identity import resolve_actinia_owner
from backend.app.api.api_docs import error_response, validation_error_response
from backend.app.database import get_db
from backend.app.models.models import User
from backend.app.schemas.solar import (
    BuildingRadiationPreviewResponse,
    SuitableAreasParquetResponse,
    SuitableAreasPreviewResponse,
)
from backend.app.services.auth.jwt import JwtAuthService
from backend.app.services.solar.artifacts.parquet_suitable_areas import SuitableAreasParquetService
from backend.app.services.solar.artifacts.suitable_areas_preview import SuitableAreasPreviewService
from backend.app.services.solar.artifacts.building_radiation_preview import BuildingRadiationPreviewService


logger = logging.getLogger(__name__)
router = APIRouter()
security = HTTPBearer(auto_error=True)
_JWT_AUTH = JwtAuthService()


@router.post(
    "/suitable-areas-parquet",
    response_model=SuitableAreasParquetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Build suitable-areas parquet artifact",
    description="Create a suitable-areas parquet dataset for the authenticated session from either an uploaded vector source or computed GRASS workflow outputs.",
    responses={
        400: error_response(
            "Invalid suitable areas parameters or unsuitable workflow prerequisites.",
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
            "Invalid upload or form payload.",
            ["body", "slope_min"],
            msg="Input should be a valid number",
            type_="float_parsing",
            input_value="invalid",
        ),
    },
)
def suitable_areas_parquet_endpoint(
    suitable_areas_file: UploadFile | None = File(
        default=None,
        description="Optional suitable areas polygon vector (GeoPackage/Shapefile/GeoJSON). If omitted, system builds suitable areas in GRASS.",
    ),
    building_id_column_in_footprints: Optional[str] = Form(default=None),
    suitable_area_id_column: Optional[str] = Form(default=None),
    effective_area_column: Optional[str] = Form(default=None),
    slope_min: float = Form(default=10.0),
    slope_max: float = Form(default=45.0),
    aspect_min: float = Form(default=230.0),
    aspect_max: float = Form(default=320.0),
    include_flat_roofs: bool = Form(
        default=True,
        description=(
            "Also count flat roof cells (slope < flat_slope_max, any aspect) as suitable: panels "
            "are mounted on tilted racks there. Their areas get roof_type='flat' and aspect_mean = "
            "270 (south, GRASS convention); pitched areas get roof_type='pitched'."
        ),
    ),
    flat_slope_max: float = Form(
        default=10.0,
        description="Roof cells below this slope (deg) are flat. Must be > 0 and <= slope_min.",
    ),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    if include_flat_roofs and not (0.0 < float(flat_slope_max) <= float(slope_min)):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_flat_slope_max",
                "message": "flat_slope_max must be > 0 and <= slope_min, so pitched and flat cells do not overlap.",
                "flat_slope_max": flat_slope_max,
                "slope_min": slope_min,
            },
        )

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
    if not actinia_owner:
        raise HTTPException(
            status_code=401,
            detail={"error": "owner_missing", "message": "Could not resolve actinia owner"},
        )

    building_id_column_in_footprints = (
        building_id_column_in_footprints.strip() if building_id_column_in_footprints else None
    )
    suitable_area_id_column = suitable_area_id_column.strip() if suitable_area_id_column else None
    effective_area_column = effective_area_column.strip() if effective_area_column else None

    logger.info(
        "starting endpoint",
        extra={"user_id": user_id, "session_id": session_id, "has_upload": bool(suitable_areas_file)},
    )

    return SuitableAreasParquetService(db=db).run(
        user_id=user_id,
        session_id=session_id,
        actinia_owner=actinia_owner,
        suitable_areas_file=suitable_areas_file,
        building_id_column_in_footprints=building_id_column_in_footprints,
        suitable_area_id_column=suitable_area_id_column,
        effective_area_column=effective_area_column,
        slope_min=float(slope_min),
        slope_max=float(slope_max),
        aspect_min=float(aspect_min),
        aspect_max=float(aspect_max),
        include_flat_roofs=bool(include_flat_roofs),
        flat_slope_max=float(flat_slope_max),
        include_geometry=True,
    )


@router.get(
    "/suitable-areas-preview",
    response_model=SuitableAreasPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Read the session's suitable_areas.parquet as GeoJSON for map display",
    description=(
        "Reads the suitable-areas polygons produced by POST /solar/suitable-areas-parquet "
        "for the authenticated session directly from its GeoParquet file (already WGS84), "
        "so they can be drawn on the Leaflet map."
    ),
    responses={
        400: error_response(
            "No suitable areas found for this session, or the parquet has no geometry.",
            "No suitable areas found for this session. Run Step 5 (Suitable Areas) first.",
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
def suitable_areas_preview_endpoint(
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

    logger.info("suitable-areas-preview: user_id=%s session_id=%s", user_id, session_id)

    return SuitableAreasPreviewService().run(user_id=user_id, session_id=session_id)


@router.get(
    "/building-radiation-preview",
    response_model=BuildingRadiationPreviewResponse,
    status_code=status.HTTP_200_OK,
    summary="Per-building modeled yearly solar radiation as GeoJSON for the map",
    description=(
        "Reads the session's suitable_areas.parquet and returns, per building, a modeled "
        "yearly clear-sky solar-radiation value (kWh/m2/yr) anchored to a realistic Turin "
        "clear-sky annual and modulated by each building's real measured roof tilt/orientation, "
        "with the building roof geometry dissolved across its suitable patches, so the map can "
        "draw a choropleth of yearly radiation per building."
    ),
    responses={
        400: error_response(
            "No suitable areas found for this session, or the parquet lacks required columns.",
            "No suitable areas found for this session. Run Step 5 (Suitable Areas) first.",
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
def building_radiation_preview_endpoint(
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

    logger.info("building-radiation-preview: user_id=%s session_id=%s", user_id, session_id)

    return BuildingRadiationPreviewService().run(user_id=user_id, session_id=session_id)
