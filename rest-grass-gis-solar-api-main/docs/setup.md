# Setup Guide

This guide explains how to set up the REST Sun Grass backend on a new machine and verify that the system is working end to end.

Use this guide if you cloned the repository from GitHub and want a clean first-time setup.

## Recommended Platform

The most reliable setup is:

- Ubuntu
- WSL Ubuntu on Windows

The project may also work in other environments, but the geospatial Python stack and containerized GIS tooling are easiest to manage on Linux-compatible systems.

## What You Need Before You Start

- access to this GitHub repository
- Docker and Docker Compose
- Python 3.10 or newer
- a compatible Actinia image available locally as `actinia:local`

The last item is important. The project `docker-compose.yml` expects this image name:

```text
actinia:local
```

If that image is missing, the infrastructure will not start correctly.

## Step 1: Clone the Repository

```bash
git clone <REPOSITORY_URL>
cd <PROJECT_ROOT>
```

In the rest of this guide, `<PROJECT_ROOT>` means the root folder of this repository.

## Step 2: Install System Dependencies

On Ubuntu or WSL Ubuntu, install the common system packages first:

```bash
sudo apt update
sudo apt install -y \
  git \
  curl \
  python3 \
  python3-venv \
  python3-dev \
  build-essential \
  gcc \
  g++ \
  pkg-config \
  gdal-bin \
  libgdal-dev \
  libproj-dev \
  proj-bin \
  proj-data \
  libgeos-dev
```

These packages help Python dependencies such as GDAL, Fiona, and GeoPandas build and run correctly.

## Step 3: Create the Root `.env` File

From `<PROJECT_ROOT>`, create the local `.env` file from the example template:

```bash
cp .env.example .env
```

Then review the values and make sure they match the current docker-compose.yml and backend settings:

```env
ACTINIA_BASE_URL=http://localhost:8088
ACTINIA_USER=actinia-gdi
ACTINIA_PASSWORD=actinia-gdi

FILE_STORAGE_ROOT=./data/actinia-data/userdata
USERDATA_CONTAINER_ROOT=/actinia_core/userdata
WORKSPACE_TMP_HOST_ROOT=./data/actinia-data/workspace/tmp
WORKSPACE_TMP_CONTAINER_ROOT=/actinia_core/workspace/tmp

VALKEY_HOST=localhost
VALKEY_PORT=6379
VALKEY_PASSWORD=pass

JWT_SECRET=replace_with_a_long_random_secret
JWT_ALG=HS256
ACCESS_TTL=86400
REFRESH_TTL=604800

SQLALCHEMY_DATABASE_URL=postgresql://actinia:actinia@localhost:5432/actinia

DEBUG=true
LOG_LEVEL=INFO

ACTINIA_CONTAINER_NAME=actinia-core
VALKEY_CONTAINER_NAME=valkey-core
```

## Step 4: Build the Custom `actinia:local` Image

The Compose stack requires a local Docker image tagged as `actinia:local`.

From `<PROJECT_ROOT>`, clone the `actinia-core` repository into the project root:

```bash
git clone https://github.com/actinia-org/actinia-core.git ./actinia-core
cd ./actinia-core
```

Then edit the file `docker/actinia-core-alpine/Dockerfile` and add the following lines at line 24:

```dockerfile
RUN grass --tmp-location EPSG:4326 --exec g.extension -s \
    extension=r.sun.hourly
RUN grass --tmp-location EPSG:4326 --exec g.extension extension=r.sun.hourly
```

On some newer `actinia-core` versions, the build may fail because the GRASS runtime expects the path `/usr/local/grass86`, while after copying the GRASS files only `/usr/local/grass` is available in the build stage.
To preserve the expected path, add the following line immediately after these two lines:

```dockerfile
COPY --from=grass /usr/local/bin/grass /usr/local/bin/grass
COPY --from=grass /usr/local/grass* /usr/local/grass/
```

Add:

```dockerfile
RUN ln -s /usr/local/grass /usr/local/grass86
```

So that the GRASS setup section becomes:

```dockerfile
# GRASS GIS SETUP
COPY --from=grass /usr/local/bin/grass /usr/local/bin/grass
COPY --from=grass /usr/local/grass* /usr/local/grass/
RUN ln -s /usr/local/grass /usr/local/grass86

RUN grass --tmp-location EPSG:4326 --exec g.extension -s \
    extension=r.sun.hourly
RUN grass --tmp-location EPSG:4326 --exec g.extension extension=r.sun.hourly
```

After saving the Dockerfile, build the custom image:

```bash
docker build -f ./docker/actinia-core-alpine/Dockerfile --tag actinia:local .
cd ..
```

To verify that the image was created successfully, run:

```bash
docker image ls | grep actinia
```

You should see an image tagged as `actinia:local`.

When the build completes successfully, continue to the next step.

## Step 5: Create the Project Structure and Required Data Directories

From `<PROJECT_ROOT>`, create the local directory structure required by the Docker Compose stack:

```bash
mkdir -p data/actinia-data/grassdb
mkdir -p data/actinia-data/resources
mkdir -p data/actinia-data/userdata
mkdir -p data/actinia-data/workspace/temp_db
mkdir -p data/actinia-data/workspace/tmp
mkdir -p data/valkey_data/config
```

These directories are used as persistent bind mounts for Actinia, workspace files, and Valkey configuration and runtime data.

## Step 6: Copy and Configure Valkey Data

The Docker Compose stack expects the Valkey configuration files to be available under `data/valkey_data`.

From `<PROJECT_ROOT>`, copy the contents of the `valkey_data` directory from the cloned `actinia-core` repository into the local project directory:

```bash
cp -r ./actinia-core/docker/valkey_data/* ./data/valkey_data/
```

Then open the password file:

```bash
nano ./data/valkey_data/config/.valkey
```

Make sure the file contains only the password value required by the Compose setup:

```text
pass
```

Save the file and close the editor before continuing.

## Step 7: Start the Infrastructure

From `<PROJECT_ROOT>`:

```bash
docker compose up -d
```

This should start:

- `actinia-core`
- `postgres-core`
- `valkey-core`

## Step 8: Check Container Status

```bash
docker ps
```

You should see the three containers above running.

You can also test the Actinia container directly:

```bash
curl http://localhost:8088/api/v3/version
```

If this returns version information, the Actinia service is reachable.

## Step 9: Create and Activate a Python Virtual Environment

From `<PROJECT_ROOT>`, create and activate the local Python virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

## Step 10: Install Python Dependencies

With the virtual environment activated, install the required Python packages:

```bash
python -m pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

## Step 11: Run Database Migrations

Make sure the virtual environment is activated and that you are running the command from `<PROJECT_ROOT>`.

```bash
python -m alembic -c backend/alembic.ini upgrade head
```

This should complete without errors.

## Step 12: Start the FastAPI Backend

From `<PROJECT_ROOT>`, start the backend server:

```bash
uvicorn main:app --reload
```

After the server starts successfully, open a browser and go to:

```text
http://127.0.0.1:8000
```

If the backend is running correctly, the browser should open the REST Sun Grass Backend API landing page.

On this page, you should see three main links:

- `Swagger Docs`
- `ReDoc`
- `Health`

Use them as follows:

- `Swagger Docs` opens the interactive API documentation and lets you test endpoints directly.
- `ReDoc` opens the API reference in a structured documentation view.
- `Health` opens the health check endpoint and confirms that the backend is responding.

You can also verify the following direct URLs:

- `http://127.0.0.1:8000/docs`
- `http://127.0.0.1:8000/redoc`
- `http://127.0.0.1:8000/health`

The backend is ready for the next steps if the landing page opens and these links respond correctly.

## Step 13: Log In Through Swagger Docs

Open the Swagger Docs page:

```text
http://127.0.0.1:8000/docs
```

In the `Authentication` section, open the `POST /auth/login` endpoint and click `Try it out`.

Use the same credentials defined in the root `.env` file:

```text
username: actinia-gdi
password: actinia-gdi
```

Then click `Execute`.

> **Important**
> To avoid an authentication error, use the same Actinia username and password configured in `.env`.
> For the default local setup, these values are:
>
> - `ACTINIA_USER=actinia-gdi`
> - `ACTINIA_PASSWORD=actinia-gdi`

If the login is successful, the response should return:

- `access_token`
- `refresh_token`
- user information

If you get an `Invalid credentials` error, first re-check the values in `.env` and make sure they match the credentials entered in Swagger.

## Step 14: Verify the Authenticated User with `/auth/me`

After a successful login in Swagger Docs, copy the returned `access_token`.

Then open the `GET /auth/me` endpoint in the `Authentication` section and click `Try it out`.

In the `Authorization` field, enter the token in this format:

```text
Bearer <ACCESS_TOKEN>
```

Then click `Execute`.

If the authentication flow is working correctly, the response should return the current authenticated user information.

This confirms that:

- login is working correctly
- the backend is validating tokens
- the authenticated session is available to protected endpoints
