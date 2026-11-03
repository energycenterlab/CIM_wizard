# REST Sun Grass Backend

FastAPI backend for authenticated Actinia/GRASS workflows and PV simulation.

This project provides:
- JWT-based authentication and session management backed by PostgreSQL.
- User synchronization and admin user operations with Actinia as identity source.
- A multi-stage geospatial processing pipeline (DSM, horizon, r.sun, parquet outputs).
- Two PV simulation branches: batch real-sky PV simulation and fast horizon-based simulation, both powered by `pvlib`.

## Table of Contents
- [Scientific Motivation](#scientific-motivation)
- [Architecture](#architecture)
- [Architectural Design Principles](#architectural-design-principles)
- [Tech Stack](#tech-stack)
- [Repository Layout](#repository-layout)
- [Quick Start](#quick-start)
- [Documentation](#documentation)
- [Environment Variables](#environment-variables)
- [API Overview](#api-overview)
- [Pipeline Execution Order](#pipeline-execution-order)
- [Energy Modeling Logic](#energy-modeling-logic)
- [Data and Output Layout](#data-and-output-layout)
- [High-Level Pipeline Flow](#high-level-pipeline-flow)
- [Data Layer Concept](#data-layer-concept)
- [Development Notes](#development-notes)
- [Research Contribution](#research-contribution)
- [Troubleshooting](#troubleshooting)

## Scientific Motivation

Large-scale rooftop photovoltaic (PV) potential assessment requires 
a reproducible, modular, and scalable computational architecture.

Traditional GIS-based solar workflows often suffer from:

- Tight coupling between raster processing and simulation logic
- Limited reproducibility of intermediate datasets
- Weak separation between static geometry-derived variables and dynamic weather-driven variables
- Lack of scalable batch processing for high-resolution building datasets

This project addresses these limitations by introducing:

1. A multi-stage geospatial pipeline built on Actinia/GRASS GIS
2. Structured Parquet-based intermediate datasets for cold and hot data separation
3. Session-aware orchestration using FastAPI + PostgreSQL
4. A scalable real-sky PV simulation engine based on pvlib + Ray

The system is designed to support:

- Reproducible rooftop PV analysis
- Large-scale batch simulation
- Future integration with energy intelligence platforms
- Research-grade experimentation on solar modeling assumptions

## Architecture

The backend coordinates four systems:
- **Actinia/GRASS** for geospatial processing.
- **PostgreSQL/PostGIS** for users, sessions, jobs, files, and results metadata.
- **Valkey** for short-lived pipeline context caching per user/session.
- **FastAPI** as orchestration and API layer.

High-level flow:
1. Authenticate user against Actinia (`/auth/login`).
2. Run geospatial preprocessing endpoints under `/solar/*`.
3. Persist intermediate/final artifacts as files + job/result metadata.
4. Execute PV simulation using one of two branches:
   - **Batch real-sky**: reuses precomputed clear-sky area means with weather input (faster when many timestamps are needed)
   - **Fast horizon**: centroid-based horizon-aware simulation with merged horizon profiles (lighter-weight per-area approach)

## Architectural Design Principles

The system is designed according to the following principles:

### 1. Separation of Static and Dynamic Data

- Static (cold) data:
  - DSM-derived slope and aspect
  - Horizon angles
  - Clear-sky r.sun radiation outputs
  - Suitable rooftop areas

- Dynamic (hot) data:
  - Weather-dependent DNI, DHI
  - Temperature and wind speed
  - Real-sky time-indexed simulation results

This separation enables:
- Efficient recomputation of weather-dependent layers
- Reduced I/O overhead
- Scalable time-series simulation

### 2. Reproducibility

All intermediate results are persisted as Parquet datasets,
ensuring:

- Columnar storage efficiency
- Deterministic data schema
- Compatibility with scientific Python stack

### 3. Containerized GIS Execution

GRASS commands are executed inside the Actinia container using docker exec,
ensuring:

- Environment consistency
- Controlled filesystem mapping
- Reproducible spatial computation

### 4. Parallel Real-Sky Simulation

The real-sky batch simulation distributes computation across rooftop areas
using Ray tasks, enabling:

- Multi-core utilization
- Horizontal scaling potential
- Efficient large-building datasets processing

## Tech Stack
- Python, FastAPI, Uvicorn
- SQLAlchemy + Alembic
- PostgreSQL/PostGIS
- Actinia + GRASS GIS
- Valkey (Redis-compatible)
- Pandas, GeoPandas, PyArrow
- pvlib
- Ray

## Documentation

User-facing workflow guides are available in [docs/index.md](docs/index.md).

Main guides:

- [docs/setup.md](docs/setup.md)
- [docs/authentication.md](docs/authentication.md)
- [docs/architecture.md](docs/architecture.md)
- [docs/terrain_and_solar_radiation.md](docs/terrain_and_solar_radiation.md)
- [docs/simulation_inputs.md](docs/simulation_inputs.md)
- [docs/simulation_models.md](docs/simulation_models.md)

## Repository Layout

```text
.
├── main.py                     # FastAPI ASGI entrypoint (imports backend.app.*)
├── requirements.txt            # Python dependencies for the backend
├── backend/
│   ├── __init__.py             # Backend package root
│   ├── app/
│   │   ├── api/                 # FastAPI routers (auth, users, actinia services)
│   │   ├── core/                # Actinia client, real-sky core, cache/result helpers
│   │   ├── models/              # SQLAlchemy models
│   │   ├── schemas/             # Pydantic schemas
│   │   ├── services/            # Business logic by domain
│   ├── alembic/                 # DB migrations
│   └── alembic.ini
├── data/                        # Mounted runtime data (actinia, valkey, postgres)
├── docs/                        # Project and pipeline documentation
├── docker-compose.yml
└── README.md
```

## Quick Start

### 1. Prerequisites
- Docker and Docker Compose
- Python 3.10+
- Access to an Actinia image compatible with your pipeline (`actinia:local` in `docker-compose.yml`)

### 2. Configure environment
Create/update the root `.env` file (sample keys are listed below).

### 3. Start infrastructure
From repository root:

```bash
docker compose up -d
```

This starts:
- `actinia` on `http://localhost:8088`
- `postgres` on `localhost:5432`
- `valkey` (internal by default)

### 4. Run the backend locally

From the project root:
```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 5. Run migrations

```bash
alembic -c backend/alembic.ini upgrade head
```

### 6. Start API server

```bash
uvicorn main:app --reload
```

Backend health: `http://localhost:8000/health`
Backend API docs: `http://localhost:8000/docs`

If you are setting up the project on a new machine for the first time, use the full step-by-step guide in [docs/setup.md](docs/setup.md).

## Environment Variables

The app loads settings from the root `.env` file.

### Required
- `ACTINIA_BASE_URL`
- `ACTINIA_USER`
- `ACTINIA_PASSWORD`
- `FILE_STORAGE_ROOT`
- `USERDATA_CONTAINER_ROOT`
- `WORKSPACE_TMP_HOST_ROOT`
- `WORKSPACE_TMP_CONTAINER_ROOT`
- `SQLALCHEMY_DATABASE_URL`
- `JWT_SECRET`

### Common optional overrides
- `JWT_ALG` (default `HS256`)
- `ACCESS_TTL` (default `86400` seconds)
- `REFRESH_TTL` (default `604800` seconds)
- `VALKEY_HOST` (default `localhost`)
- `VALKEY_PORT` (default `6379`)
- `VALKEY_PASSWORD`
- `ACTINIA_CONTAINER_NAME` (required for GRASS commands via `docker exec`)
- `VALKEY_CONTAINER_NAME` (recommended for docker-exec cache fallback)
- `DEBUG`
- `LOG_LEVEL`

Example local values (adjust for your machine):

```env
ACTINIA_BASE_URL=http://localhost:8088
ACTINIA_USER=actinia-gdi
ACTINIA_PASSWORD=actinia-gdi

FILE_STORAGE_ROOT=./data/actinia-data/userdata
USERDATA_CONTAINER_ROOT=/actinia_core/userdata
WORKSPACE_TMP_HOST_ROOT=./data/actinia-data/workspace/tmp
WORKSPACE_TMP_CONTAINER_ROOT=/actinia_core/workspace/tmp

SQLALCHEMY_DATABASE_URL=postgresql://actinia:actinia@localhost:5432/actinia

JWT_SECRET=replace_with_a_long_random_secret
JWT_ALG=HS256
ACCESS_TTL=86400
REFRESH_TTL=604800

VALKEY_HOST=localhost
VALKEY_PORT=6379
VALKEY_PASSWORD=pass

ACTINIA_CONTAINER_NAME=actinia-core
VALKEY_CONTAINER_NAME=valkey-core
```

## API Overview

### Authentication (`/auth`)
- `POST /auth/login`
- `POST /auth/refresh`
- `POST /auth/logout`
- `GET /auth/me`

### Users (`/users`)
- `GET /users/me`
- `PATCH /users/me`
- `GET /users/me/preferences`
- `PATCH /users/me/preferences`
- `GET /users` (admin/superadmin)
- `POST /users/{user_id}` (admin/superadmin)
- `GET /users/{user_id}` (admin/superadmin)
- `DELETE /users/{user_id}` (admin/superadmin)

### Solar Services (`/solar`)
- `POST /solar/upload-and-synthetic-dsm`
- `POST /solar/upload-real-dsm`
- `POST /solar/dsm-smooth-and-slope-aspect`
- `POST /solar/horizon`
- `POST /solar/solar-radiation`
- `POST /solar/points-static-parquet`
- `POST /solar/suitable-areas-parquet`
- `POST /solar/area-clearsky-means-parquet`
- `POST /solar/weather/open-meteo`
- `POST /solar/real-sky-batch`
- `POST /solar/fast-horizon-pv-simulation`

`POST /solar/real-sky-batch` weather inputs:
- Upload workflow only:
  - `weather_file` + `weather_columns_json` are required.
  - `weather_file` can be `.csv`, `.parquet/.pq`, or `.epw`.
  - `timestamp_format` (optional): Python strftime pattern for non-ISO weather time columns.
    Examples: `%Y-%m-%d %H:%M:%S`, `%Y-%m-%d %H:%M`, `%d/%m/%Y %H:%M`, `%m/%d/%Y %H:%M`, `%Y%m%d:%H%M`
  - `timezone` (optional, default `UTC`): IANA timezone used to localize naive timestamps before UTC normalization.
    Examples: `UTC`, `Europe/Rome`, `Asia/Tehran`
  - CSV note:
    Some providers include metadata lines before or after the weather table.
    The batch parser auto-detects the header and trims non-data top or bottom rows when `timestamp_format` is provided.
    It is still recommended to upload a cleaned weather file when possible.

`POST /solar/weather/open-meteo` produces a reusable Parquet weather artifact (15-minute UTC timeline) under:
- `FILE_STORAGE_ROOT/weather_openmeteo/<location>/<mapset>/openmeteo_<start_date>_<end_date>_15min.parquet`

The endpoint returns metadata only (path, query coordinates/source, date range, row count, first/last timestamp), not the full time series JSON.
Batch and Open-Meteo endpoints are independent. `/solar/real-sky-batch` uses uploaded weather files only.

## Pipeline Execution Order

Two entry paths are supported:
- **Synthetic DSM path**: start with `upload-and-synthetic-dsm`
- **Real DSM path**: start with `upload-real-dsm`

Then continue in this order:
1. `dsm-smooth-and-slope-aspect`
2. `horizon`
3. `solar-radiation`
4. `points-static-parquet`
5. `suitable-areas-parquet`
6. `area-clearsky-means-parquet`
7. Choose PV simulation branch: `real-sky-batch` or `fast-horizon-pv-simulation`

Important dependency notes:
- Both PV simulation branches require successful outputs from both:
  - `suitable-areas-parquet`
  - `area-clearsky-means-parquet`
- These dependencies are resolved by user/session context from DB + Valkey.

## Energy Modeling Logic

The energy modeling workflow consists of two stages:

### Stage 1 – Clear-Sky Modeling

Clear-sky radiation is computed using GRASS GIS `r.sun`,
which provides:

- Beam radiation
- Diffuse radiation
- Global radiation

Outputs are aggregated and stored in Parquet format
as baseline radiation potential.

### Stage 2 – Real-Sky Scaling

Real weather conditions are introduced via:

- DNI (Direct Normal Irradiance)
- DHI (Diffuse Horizontal Irradiance)
- Air temperature
- Wind speed

Clear-sky radiation is scaled using weather-derived ratios:

k_dir = DNI_real / DNI_clear
k_diff = DHI_real / DHI_clear

The resulting irradiance is converted to:

- Plane-of-array irradiance
- Cell temperature (SAPM or PVsyst models)
- DC power via pvlib PVWatts
- AC power via inverter efficiency modeling

Parallelization is handled by Ray,
distributing rooftop areas across worker tasks.

Alternatively, the fast horizon-based simulation computes per-area irradiance using centroid horizon profiles and pvlib, providing a lighter-weight approach for individual rooftop analysis. Local horizon rasters are generated by GRASS `r.horizon`, whose directional convention differs from pvlib/PVGIS. Before the fast horizon branch merges local DSM-derived horizons with PVGIS horizons or queries horizon elevation using pvlib solar azimuth, it converts each GRASS direction with `pvlib_azimuth = (90 - grass_angle) % 360`.


## Data and Output Layout

Under `FILE_STORAGE_ROOT` the pipeline writes organized artifacts, including:

- `uploads/<location>/<mapset>/...`
- `points_clearsky/<location>/<mapset>/points_static.parquet`
- `points_clearsky/<location>/<mapset>/points_clearsky_timeseries.parquet/...`
- `suitable_areas/<location>/<mapset>/suitable_areas.parquet`
- `area_clearsky_means/<location>/<mapset>/suitable_area_id=<id>/part-*.parquet`
- `real_sky_results/<location>/<mapset>/timestamp_clear=<...>/part-*.parquet`
- `fast_horizon_pv_results/<location>/<mapset>/suitable_area_id-<id>.parquet`

The database stores related metadata in `models.jobs`, `models.files`, and `models.results`.

The `points_static.parquet` artifact stores `horizon_angles` in the original GRASS `r.horizon` directional order. These values must not be interpreted directly as pvlib/PVGIS azimuth profiles unless the corresponding directions are converted with `pvlib_azimuth = (90 - grass_angle) % 360`.

## High-Level Pipeline Flow

```mermaid
flowchart TD

A[Upload DSM or Generate Synthetic DSM]
B[Slope & Aspect]
C[Horizon Computation]
D[Clear-Sky r.sun]
E[Points Static Parquet]
F[Suitable Areas Parquet]
G[Area Clear-Sky Means]
H[Choose Simulation Branch]
I[Real-Sky Batch Simulation]
J[Fast Horizon Simulation]

A --> B --> C --> D --> E --> F --> G --> H
H --> I
H --> J
```

## Data Layer Concept

The system distinguishes between:

- Geometry Layer
- Radiation Baseline Layer
- Area Aggregation Layer
- Real-Sky Simulation Layer

Each layer produces structured Parquet outputs,
stored under FILE_STORAGE_ROOT with location/mapset isolation.

This layered design allows independent validation,
debugging, and recomputation of each stage.

## Development Notes

- API entrypoint: `/main.py` (imports `backend.app.*` from the repo root)
- OpenAPI docs are served at `/docs`.
- Alembic migrations live in `backend/alembic/versions`.
- The backend uses `docker exec` to run GRASS commands inside Actinia, so container naming in `.env` must match your running containers.
- Co-simulation can be run locally with `python backend/scripts/run_cosim.py`. See `docs/cosim_user_guide.md` for a step-by-step user guide.

## Research Contribution

This backend architecture demonstrates:

- A reproducible containerized GIS-PV simulation pipeline
- A structured Parquet-based intermediate data strategy
- A scalable real-sky rooftop PV simulation engine
- A modular system suitable for integration into energy intelligence platforms

The design can be extended toward:

- Digital twin applications
- Building Energy Management Systems (BEMS)
- Urban-scale PV potential studies

## Troubleshooting

- `401 invalid_session`: access token/session expired or revoked. Login again.
- `owner_missing`: user account does not resolve to an Actinia owner; verify synced user fields.
- GRASS command failures with mapset path errors: check `ACTINIA_CONTAINER_NAME`, storage mounts, and `USERDATA_CONTAINER_ROOT`.
- `suitable_areas_not_found` or `area_clearsky_means_not_found`: required prior pipeline stages were not completed in the same session.
- Valkey cache misses are expected after TTL or restart; services fall back to DB metadata where possible.

---
