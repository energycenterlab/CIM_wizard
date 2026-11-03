from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse

from backend.app.api.auth import auth_router
from backend.app.api.solar.photovoltaic import (
    fast_horizon_pv_simulation_router,
    real_sky_batch_simulation_router,
)
from backend.app.api.solar.radiation import (
    parquet_area_clearsky_means_router,
    parquet_points_static_router,
    parquet_suitable_areas_router,
    rsun_hourly_router,
)
from backend.app.api.solar.terrain import (
    buildings_preview_router,
    dsm_smooth_slope_aspect_router,
    horizon_router,
    raster_preview_router,
    real_dsm_router,
    synthetic_dsm_router,
)
from backend.app.api.solar.validation import (
    validation_charts_router,
    validation_simulation_router,
    validation_weather_upload_router,
)
from backend.app.api.solar.weather import openmeteo_weather_router
from backend.app.api.user import user_router

from fastapi.middleware.cors import CORSMiddleware


APP_TITLE = "REST Sun Grass Backend API"
APP_DESCRIPTION = (
    "Backend API for authentication, user management, geospatial preprocessing, "
    "and rooftop photovoltaic simulation workflows."
)
APP_VERSION = "1.0.0"
DOCS_TITLE = f"{APP_TITLE} - Swagger UI"
REDOC_TITLE = f"{APP_TITLE} - ReDoc"

TERRAIN_ROUTERS = (
    synthetic_dsm_router,
    real_dsm_router,
    dsm_smooth_slope_aspect_router,
    horizon_router,
    raster_preview_router,
    buildings_preview_router,
)

RADIATION_ROUTERS = (
    rsun_hourly_router,
    parquet_points_static_router,
    parquet_suitable_areas_router,
    parquet_area_clearsky_means_router,
)

WEATHER_ROUTERS = (
    openmeteo_weather_router,
)

PHOTOVOLTAIC_ROUTERS = (
    real_sky_batch_simulation_router,
    fast_horizon_pv_simulation_router,
)

VALIDATION_ROUTERS = (
    validation_weather_upload_router,
    validation_simulation_router,
    validation_charts_router,
)

ROUTER_GROUPS = (
    ("Terrain", TERRAIN_ROUTERS),
    ("Radiation", RADIATION_ROUTERS),
    ("Weather", WEATHER_ROUTERS),
    ("Photovoltaic", PHOTOVOLTAIC_ROUTERS),
    ("Validation", VALIDATION_ROUTERS),
)

HEALTH_COMPONENTS = {
    "authentication": "ok",
    "user_management": "ok",
    "terrain": "ok",
    "radiation": "ok",
    "weather": "ok",
    "photovoltaic": "ok",
}

app = FastAPI(
    docs_url=None,
    redoc_url=None,
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=APP_VERSION,
)

#HTML
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    # App authenticates via a Bearer token in the Authorization header, not cookies, so
    # credentials are not needed. Keeping this False lets the server return
    # Access-Control-Allow-Origin: * (instead of echoing a "null" file:// origin with
    # Allow-Credentials, which some browsers reject) — valid for every origin.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/docs", include_in_schema=False)
def custom_docs():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=DOCS_TITLE,
    )


@app.get("/redoc", include_in_schema=False)
def custom_redoc():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=REDOC_TITLE,
    )


@app.get("/", include_in_schema=False, response_class=HTMLResponse)
def root() -> HTMLResponse:
    return HTMLResponse(
        content=f"""
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{APP_TITLE}</title>
    <style>
      :root {{
        color-scheme: light;
        --bg: #f6f7f9;
        --surface: #ffffff;
        --border: #d9dee5;
        --text: #17202a;
        --muted: #52606d;
        --accent: #0f5ea8;
      }}
      body {{
        margin: 0;
        font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif;
        background: var(--bg);
        color: var(--text);
      }}
      main {{
        max-width: 760px;
        margin: 56px auto;
        padding: 0 20px;
      }}
      section {{
        background: var(--surface);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 28px 32px;
        box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
      }}
      h1 {{
        margin: 0 0 10px;
        font-size: 1.9rem;
        line-height: 1.2;
      }}
      p {{
        margin: 0 0 14px;
        line-height: 1.6;
      }}
      .meta {{
        color: var(--muted);
        font-size: 0.95rem;
      }}
      nav {{
        margin-top: 22px;
        display: flex;
        flex-wrap: wrap;
        gap: 12px;
      }}
      a {{
        color: var(--accent);
        text-decoration: none;
        font-weight: 600;
      }}
      a:hover {{
        text-decoration: underline;
      }}
      ul {{
        margin: 18px 0 0;
        padding-left: 18px;
        color: var(--muted);
      }}
      li {{
        margin: 6px 0;
      }}
    </style>
  </head>
  <body>
    <main>
      <section>
        <h1>{APP_TITLE}</h1>
        <p>{APP_DESCRIPTION}</p>
        <p class="meta">Version {APP_VERSION}</p>
        <p class="meta">
          This page is the backend API entry point for the thesis application.
        </p>
        <nav aria-label="API links">
          <a href="/docs">Swagger Docs</a>
          <a href="/redoc">ReDoc</a>
          <a href="/health">Health</a>
        </nav>
        <ul aria-label="API domains">
          <li>Authentication and session management</li>
          <li>User management</li>
          <li>Terrain preprocessing workflows</li>
          <li>Radiation analysis workflows</li>
          <li>Weather data workflows</li>
          <li>Photovoltaic simulation workflows</li>
        </ul>
      </section>
    </main>
  </body>
</html>
""".strip()
    )

# Authentication and user-management routers.
app.include_router(auth_router, prefix="/auth", tags=["Authentication"])
app.include_router(user_router, prefix="/users", tags=["User Management"])

# Solar domain routers.
for tag_name, routers in ROUTER_GROUPS:
    for router in routers:
        app.include_router(router, prefix="/solar", tags=[tag_name])

@app.get("/health", include_in_schema=False)
def health_check():
    return {
        "status": "ok",
        "name": app.title,
        "version": app.version,
    }
