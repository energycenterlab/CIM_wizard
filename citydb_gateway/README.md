# CityDB Gateway

A read-only FastAPI gateway over the Torino **3DCityDB 4.4** database (`citydb-v4-4.4.0` on 130.192.238.11:65432, storage CRS EPSG:32632, Energy ADE 3.0 beta 7 registered as `ng3`). It replaces the old backend for 3DCityDB access; `cim_wizard_integrated_2026/` stays frozen.

| Consumer | Endpoint | Format |
|---|---|---|
| Visualizer (3DCityDB web map, Cesium) | `GET /api/v1/vis/layers`, `/vis/viewer-link`, `/vis/objects/{gmlid}`, `/vis/thematic?gmlid=eq.<id>` | catalogue of the impexp VIS tiles on :28000 + per-object attributes |
| Simulators | `GET /api/v1/export/citygml?gmlid=…&bbox=…&ade=true&validate=false` | CityGML 2.0 + Energy ADE 3.0 (`nrg3`), streamed, EPSG:32632 |
| Other services | `GET /api/v1/buildings?bbox=&function=&limit=&offset=` | GeoJSON footprints, EPSG:4326 |
| | `GET /api/v1/buildings/{gmlid}` | JSON: attributes, generic attributes, 3D surface summary (areas, WWR per orientation) |
| | `GET /api/v1/buildings/{gmlid}/surfaces` | GeoJSON MultiPolygon Z per surface / opening, EPSG:4326 |
| | `GET /api/v1/export/cityjson?…&ade=true` | CityJSON 2.0 (+ `EnergyADE3` extension), EPSG:32632 |
| QA | `POST /api/v1/validate/citygml` (upload; `engine=lxml\|xmlschema`) | XSD report: CityGML 2.0 + GML 3.1.1 + Energy ADE 3.0 beta 7, offline |
| | `POST /api/v1/validate/cityjson` (upload) | CityJSON 2.0 schema + extension + reference checks, offline |
| Time series (Dynamizer ADE) | `GET /api/v1/dynamizer/objects/{gmlid}` | the Dynamizers of a city object: attributeRef, time span, SensorConnection |
| | `GET /api/v1/dynamizer/series/{series_id}?from=&to=&every=` | one cim_ts series (the SensorConnection's `linkToObservation`) |
| | `GET /api/v1/dynamizer/frames?building=&property=&from=&to=&every=` | zones × times matrix for the 3D viewer, resolved zone → Dynamizer → SensorConnection → cim_ts; `/frames/options` lists properties |
| | `GET /api/v1/dynamizer/appearance?lineage=&at=` | appearance Dynamizers (e.g. the 36 tree crown colour classes) with their inline TVP keyframes; `at` adds the interpolated value (yearly cycle) |
| Ops | `GET /health`, `GET /api/v1/meta` | status; version, SRS, ADEs, object counts, extent |

Interactive docs: `/docs`.

## API documentation and Postman

`docs/postman/` holds a Postman collection with one request per route and recorded example responses, plus two environments (`local` → `http://localhost:8012`, `server` → `http://130.192.238.11:8012`). `docs/openapi.json` is the same API as OpenAPI 3.1. Import either into Postman (Import → files), pick an environment, and the requests run as they are.

Both are generated from the FastAPI app (route summaries and docstrings, `app/api_docs.py`). Regenerate them after changing a route:

```bash
cd citydb_gateway && /home/matia/anaconda3/envs/webgis/bin/python scripts/build_postman_collection.py --examples
```

`--examples` records the responses from the live database. Without it, only the requests are rebuilt. `tests/test_postman_collection.py` fails when the committed collection no longer matches the routes.

## Run locally

```bash
cp citydb_gateway/.env.example citydb_gateway/.env   # set CITYDB_PASSWORD
/home/matia/anaconda3/envs/webgis/bin/uvicorn main:app --app-dir citydb_gateway --port 8012
```

The `.claude/launch.json` entry `citydb-gateway` starts the same command.

## Tests

```bash
cd citydb_gateway && /home/matia/anaconda3/envs/webgis/bin/python -m pytest          # offline
cd citydb_gateway && /home/matia/anaconda3/envs/webgis/bin/python -m pytest -m live  # needs .env; also uses the Alderaan DB on 25432
```

## Deploy (on 130.192.238.11)

```bash
cd citydb_gateway && cp .env.example .env && docker compose up -d --build
```

- The container reaches the DB through `host.docker.internal:65432`.
- It mounts `webmap-data` read-only to list VIS layers.
- It publishes `GATEWAY_PORT` (default 8012).

## How it works

- **Read-only.** Every session runs with `default_transaction_read_only=on`, a statement timeout and `search_path=citydb`.
- **SQL.** All SQL is parameterised. Table and column names taken from the ADE schema mapping are checked as plain identifiers before use.
- **Selections.** A selection is `bbox` (lon/lat, clipped to the CRS area of use), `gmlid` (repeatable) and `function`. Exports are capped by `EXPORT_MAX_BUILDINGS` (2000); whole-city exports stay with the 3DCityDB Importer/Exporter.
- **Energy ADE.** The writer is generic: it walks the schema mapping stored in `citydb.ade` (`app/citydb/ade_mapping.py`, `ade_ng3.py`, `app/exporters/citygml_ade.py`) and orders elements by the XSD content model (`xsd_order.py`). It works around five defects of the beta-7 mapping, listed in `ade_mapping.py`.
- **Validation.** XSD validation uses the bundle in `schemas/xsd/`, laid out as the OGC/W3C URL tree (`scripts/build_schema_bundle.py`); no network access is used. CityJSON validation uses the official 2.0 schema in `schemas/cityjson/` and the generated extension (`scripts/build_cityjson_extension.py`).

## Status (2026-11-24)

- **Deployed** at http://130.192.238.11:8012 (docs: `/docs`) from `/home/eclabuser/cim/citydb_gateway` on the server, container `citydb-gateway`, `restart: unless-stopped`. To redeploy, rsync this folder there without `.env`, then run `docker compose up -d --build`.

- **Torino (65432):** exports are XSD-valid and polygon counts equal the database. All `ng3_*` tables are empty there, so the Energy ADE output is empty until the ADE data is loaded.
- **At the 2000-building cap:**
  - CityGML streams 100 MB in about 15 s at about 200 MB RSS, and is valid under streaming xmlschema in about 64 s.
  - CityJSON is 20 MB, built in about 11 s, and validated in 0.3 s with jsonschema-rs.
- **Alderaan sample (25432):** the 13 buildings with ng3 data export as valid CityGML + Energy ADE in both lxml and xmlschema, with 0 dangling xlinks and ADE element counts equal to the ng3 rows. They also export as valid CityJSON + extension.
- **Not exported yet:**
  - appearances, addresses and building installations, in CityGML;
  - boundary-surface ADE properties, in CityJSON.
- **3D Tiles:** none. The visualizer uses the existing impexp VIS tiles; see `.agents/plans/arch-citydb-gateway.md` for the pg2b3dm option.

Each slice was built by Claude and reviewed by Gemini (Antigravity CLI, read-only, on a snapshot without `.env`). The reviews and their triage are in `docs/reviews/`.
