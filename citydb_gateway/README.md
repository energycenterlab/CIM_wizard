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
| Any consumer (clip) | `GET /api/v1/clip/{format}?polygon=<WKT>` or `POST /api/v1/clip/{format}` (GeoJSON body) | everything inside a polygon (buildings, TIN relief, roads, railways, trees, city furniture, water, generic objects); surfaces and curves cut at the edge with exact heights, buildings and implicit objects kept whole by their centre. `geojson`, `cityjson`, `citygml`: one file. `glb`: a manifest of one GLB per layer in a shared local frame (three.js), `GET /clip/glb/{clip_id}/{layer}.glb`. `webmap`: a 3DCityDB web-map link showing the clip's objects from the VIS tiles (virtual MasterJSON per layer). `layers=`, `cut=`, `srid=`, `ade=`; max `CLIP_MAX_AREA_KM2` (1 km²); stored clips in `CLIP_CACHE_DIR` for `CLIP_KEEP_HOURS` |
| Simulators (EuReCa) | `GET /api/v1/eureca/contracts?citymodel=torino_dt_v2.5&bbox=&gmlid=&function=&limit=&offset=` (`citymodel` = a CityModel stored in 3DCityDB, listed in `/meta`; also accepted by `/buildings` and the exports); `POST /api/v1/eureca/contracts` with `{"buildings": [gml:ids], "citymodel"?}` for a list (≤ `EURECA_LIST_MAX`), with `not_found` | paginated JSON contracts (`<building id>.eureca.json`: site, building, zones, surfaces, constructions); `next`/`prev` links, `warnings`, `refused`. `limit` default/max from `EURECA_PAGE_SIZE_DEFAULT` (50) / `EURECA_PAGE_SIZE_MAX` (500) |
| | `GET /api/v1/eureca/contracts/{gmlid}` | one contract; 422 with the reason when the building cannot be described |
| Simulators (EnergyPlus IDF) | `GET /api/v1/idf/contracts?citymodel=&bbox=&gmlid=&function=&limit=&offset=&mode=fast\|detailed&neighbours=R`; `POST /api/v1/idf/contracts` with `{"buildings": [gml:ids], "citymodel"?}` (≤ `IDF_LIST_MAX`) | paginated `middle_layer_<building id>.json` of the `citygml2idf` converter (crs, building with zones, surfaces, windows and neighbour `shading`, constructions, materials, glazings), ready for its IDF writer; `warnings` (its warnings.txt), `refused`. `limit` default/max `IDF_PAGE_SIZE_DEFAULT` (20) / `IDF_PAGE_SIZE_MAX` (200); `neighbours` ≤ `IDF_NEIGHBOURS_MAX_M` (100 m). See `docs/idf-contracts-api.md` |
| | `GET /api/v1/idf/contracts/{gmlid}?mode=&neighbours=` | one contract; 422 with the reason when the building gets no IDF |
| QA | `POST /api/v1/validate/citygml` (upload; `engine=lxml\|xmlschema`) | XSD report: CityGML 2.0 + GML 3.1.1 + Energy ADE 3.0 beta 7, offline |
| | `POST /api/v1/validate/cityjson` (upload) | CityJSON 2.0 schema + extension + reference checks, offline |
| Time series (Dynamizer ADE) | `GET /api/v1/dynamizer/objects/{gmlid}` | the Dynamizers of a city object: attributeRef, time span, SensorConnection |
| | `GET /api/v1/dynamizer/series/{series_id}?from=&to=&every=` | one cim_ts series (the SensorConnection's `linkToObservation`) |
| | `GET /api/v1/dynamizer/frames?building=&property=&from=&to=&every=` | zones × times matrix for the 3D viewer, resolved zone → Dynamizer → SensorConnection → cim_ts; `/frames/options` lists properties |
| | `GET /api/v1/dynamizer/appearance?lineage=&at=` | appearance Dynamizers (e.g. the 36 tree crown colour classes) with their inline TVP keyframes; `at` adds the interpolated value (yearly cycle) |
| Public transport (GTT) | `GET /api/v1/transit/vehicles/live?mode=&bbox=` | trams and buses now: GTT GTFS-Realtime GPS (fetched at most every 10 s), joined with the GTFS in `cim_transit` and the fleet, snapped to the trip's shape, z from the draped route curve in 3DCityDB |
| | `GET /api/v1/transit/shapes?shape_id=` | the 3D paths the viewer moves vehicles along: GTFS shape + route-curve heights, with distance along the shape per vertex |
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
- **Transit (GTT).** `app/transit/gtfsrt.py` decodes the GTFS-RT protobuf from the wire format (no bindings) and caches the raw feed in the container's temp dir behind an flock, so the two workers ask GTT at most once per 10 s together; on a GTT failure the last feed is served for up to 2 minutes, marked `stale`. `app/transit/shapes.py` densifies each GTFS shape to 10 m, gives it the z of the route curve `route_<shape_id>` (carried along the shape outside the Comune, where the curves are clipped) and snaps fixes within 50 m, choosing between two passes of a loop by the GPS bearing. `app/transit/live.py` drops fixes at 0,0, outside the network, more than 5 km from their shape, or older than 15 minutes. GTT data are for non-commercial use only, with attribution.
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
