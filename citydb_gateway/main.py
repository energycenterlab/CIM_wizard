"""CityDB Gateway: read-only FastAPI service over a 3DCityDB 4.x database.

Run locally from citydb_gateway/:
    uvicorn main:app --port 8012
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api_docs import API_DESCRIPTION, TAGS, errors
from app.db import build_engine
from app.routers import buildings, clip, dynamizer, eureca, export, idf, meta, transit, validate, vis
from app.settings import get_settings

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.engine = build_engine(settings)
    yield
    app.state.engine.dispose()


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    summary="Read-only API over the Torino 3DCityDB: GeoJSON/JSON, CityGML + Energy ADE, CityJSON, validation and 3D layers.",
    description=API_DESCRIPTION,
    openapi_tags=TAGS,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
    expose_headers=["X-Origin", "X-CRS", "X-Object-Count", "X-Building-Count", "Content-Disposition"],
)

for module in (meta, buildings, export, validate, vis, dynamizer, transit, eureca, idf, clip):
    app.include_router(module.router, prefix=settings.API_PREFIX)


@app.get("/health", tags=["meta"], summary="Health check", responses=errors(503))
def health(request: Request) -> JSONResponse:
    """`{"status": "ok"}` when the database answers, 503 otherwise."""
    try:
        with request.app.state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "database unreachable"}, status_code=503)
    return JSONResponse({"status": "ok"})
