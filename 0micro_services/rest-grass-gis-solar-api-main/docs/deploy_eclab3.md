# Deploying on eclab3 (single Docker host)

This guide runs the whole stack, backend included, as containers on one server
(eclab3 = `eclab-cloud3`, 130.192.238.11). It builds on [setup.md](./setup.md), which
covers a local run with the backend in a virtualenv.

## Why the backend runs in a container here

- The backend drives GRASS with `docker exec actinia-core ...` and `docker cp`, and
  shares uploads with Actinia through `./data`. It must run on the same host as
  Actinia, with access to the Docker socket.
- `pandas==3.0.1` needs Python 3.11 or newer; eclab3's system Python is 3.8. The
  `Dockerfile` (python:3.11) avoids touching the host Python.

Files used:

| File | Purpose |
|---|---|
| `docker-compose.yml` | Actinia, PostGIS, Valkey (unchanged) |
| `docker-compose.eclab3.yml` | adds the `backend` service; publishes Actinia and PostGIS on 127.0.0.1 only |
| `.env.eclab3.example` | backend settings using Compose service names |
| `tools/export_project_footprints.py` | exports project building footprints (CSV) as an upload file |

## Steps

Run on eclab3 unless stated otherwise. Use the Compose plugin (`docker compose`,
>= 2.24.4); the standalone `docker-compose` binary on eclab3 is too old for `!override`.

1. Copy the project (from your workstation):

   ```bash
   rsync -av --exclude data --exclude .git --exclude .env ./ eclabuser@130.192.238.11:~/solar-api/
   ```

2. Build the `actinia:local` image from the actinia-core release tag, unmodified:

   ```bash
   cd ~/solar-api
   git clone https://github.com/actinia-org/actinia-core.git actinia-core
   cd actinia-core && git checkout 7.2.2
   docker build -f docker/actinia-core-alpine/Dockerfile -t actinia:local .
   cd ..
   ```

   The Dockerfile edits in step 4 of [setup.md](./setup.md) are not needed with 7.2.2:
   the upstream Dockerfile already rewrites the `grass8x` paths, and the backend calls
   plain `r.sun`, never the `r.sun.hourly` addon.

   This image runs Python 3.14, whose default multiprocessing start method breaks
   actinia-core: every location creation fails with HTTP 400 `'version'`.
   `docker-compose.yml` mounts `docker/actinia/sitecustomize.py`, which restores the
   `fork` start method; keep that mount when rebuilding Actinia.

3. Create the data folders and the Valkey config (setup.md steps 5 and 6):

   ```bash
   cd ~/solar-api
   mkdir -p data/actinia-data/{grassdb,resources,userdata,workspace/temp_db,workspace/tmp} data/valkey_data/config
   cp -r actinia-core/docker/valkey_data/* data/valkey_data/
   printf pass > data/valkey_data/config/.valkey
   ```

4. Create `.env` with a generated `JWT_SECRET`. The template publishes the API on
   localhost only (see [Exposure](#exposure)):

   ```bash
   cp .env.eclab3.example .env
   sed -i "s|^JWT_SECRET=.*|JWT_SECRET=$(openssl rand -hex 32)|" .env
   chmod 600 .env
   ```

5. Start everything and create the database tables:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.eclab3.yml up -d --build
   docker compose -f docker-compose.yml -f docker-compose.eclab3.yml run --rm backend \
       alembic -c backend/alembic.ini upgrade head
   ```

6. Check:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.eclab3.yml ps
   curl http://localhost:8000/health
   ```

   Swagger is at `http://localhost:8000/docs` through the SSH tunnel described under
   [Exposure](#exposure). Log in with an Actinia user and
   use the same access token for every pipeline step: each step finds the previous
   step's output through the login session.

## Exposure

API logins are Actinia accounts, and Actinia's `start.sh` resets `actinia-gdi` to
the password `actinia-gdi` on every container start, so changing that password does
not stick. The eclab3 deployment therefore publishes the API on 127.0.0.1 only
(`SOLAR_API_BIND=127.0.0.1`). Reach it through an SSH tunnel from your workstation:

```bash
ssh -N -L 8000:localhost:8000 eclabuser@130.192.238.11
```

Then `http://localhost:8000/docs` works locally, and so does `solar_webgis.html`,
which calls `http://localhost:8000`. Set `SOLAR_API_BIND=0.0.0.0` only after giving
Actinia credentials that survive restarts.

## Building footprints from the project

The backend never downloads footprints; you upload them. The project's buildings are
in `env_info_modeler/core_logic/buildings_with_addresses.csv` (70 509 buildings,
integer `building_id`, lon/lat footprints) and, with the same footprints and
`gml:id="b_<building_id>"`, in the CityGML `torino_express_v2_urbem_wrw.gml`
(EPSG:32632). Export a district from the CSV with the `webgis` conda env:

```bash
python tools/export_project_footprints.py \
    --csv ../../env_info_modeler/core_logic/buildings_with_addresses.csv \
    --bbox 7.680,45.050,7.690,45.056 -o district.gpkg
```

Select the district with `--bbox` (lon/lat, or another CRS via `--bbox-crs`), `--aoi`
(a polygon file) or `--building-ids` (list or `@file`). The output is a single-layer
GeoPackage in EPSG:32632 with:

- `bid`: the project `building_id`, unchanged (building 0 included)
- `gml_id`: `b_<building_id>`, the CityGML / 3DCityDB id
- `height` (`altezza_edificio`), `ground_z` (`qt_suolo`), `eaves_z` (`qt_gronda`)

The script also prints the extent plus a 500 m buffer, with a `gdalwarp` command to
clip your DSM to it. Pass `building_id_column_in_footprints=bid` to
`/solar/suitable-areas-parquet`; every result then carries your project
`building_id` as `building_id`.

Rules the backend imposes on any footprint file:

- **A CRS in the file.** Footprints in another CRS than the DSM are reprojected on
  import. A file without CRS is assumed to be in the DSM's CRS, and the upload fails
  with `footprints_outside_dsm` if the footprints then miss the DSM.
- **One layer per GeoPackage.** The synthetic-DSM path imports every layer.
- **An integer ID column not named `building_id`.** `/solar/suitable-areas-parquet`
  drops and recreates `building_id` as an integer; pass your column (`bid`) instead.
- **Height in metres above ground** for the synthetic-DSM mode; rows without a height
  are dropped. The script warns when one height value dominates, which usually means
  a fallback value.

## Sizing

- The synthetic-DSM step is slow: on eclab3 it took 19 minutes for 259 buildings
  (0.44 x 0.40 km, 14 roof rings at `step_m=1`), while another heavy job was running.
  Importing a real DSM avoids this step.
- The full DSM extent is the processing region for smoothing, horizon and `r.sun`, so
  clip the DSM to the district plus a buffer.
- Set `maxdistance_m` on `/solar/horizon` to a few hundred metres up to about 1 km.
  The default is 10 000 m.
- `/solar/solar-radiation` runs `r.sun` 876 times (12 days x 73 time steps) and keeps
  1 752 rasters per session; nothing deletes them. eclab3's disk was 85% full in
  November 2026, so remove old `session_<id>` mapset folders (under
  `data/actinia-data/userdata/<user>/<location>/`, or `grassdb/` depending on how
  Actinia created the location).
