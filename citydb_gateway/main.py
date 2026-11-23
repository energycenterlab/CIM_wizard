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

from app.db import build_engine
from app.routers import buildings, export, meta, validate, vis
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
    description=(
        "Read-only gateway over the Torino 3DCityDB: GeoJSON/JSON for services, "
        "CityGML 2.0 + Energy ADE 3.0 and CityJSON for simulators, XSD validation, "
        "and the 3DCityDB VIS layer catalogue for the visualizer."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

for module in (meta, buildings, export, validate, vis):
    app.include_router(module.router, prefix=settings.API_PREFIX)


@app.get("/health", tags=["meta"])
def health(request: Request) -> JSONResponse:
    try:
        with request.app.state.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "database unreachable"}, status_code=503)
    return JSONResponse({"status": "ok"})
