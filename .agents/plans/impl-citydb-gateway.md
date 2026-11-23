# Implementation: citydb_gateway

The architecture is in `arch-citydb-gateway.md`.

- **Builder:** Claude.
- **Reviewer:** Gemini, through the Antigravity CLI. One review per slice goes into `citydb_gateway/docs/reviews/S<n>-gemini.md`.

Paths below are relative to `citydb_gateway/` unless stated.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by |
|---|---|---|---|---|---|
| S1 | App skeleton, settings, read-only engine, `/health`, `/api/v1/meta` | `main.py`, `app/settings.py`, `app/db.py`, `app/citydb/meta.py`, `app/routers/meta.py`, `requirements.txt`, `.env.example`, `.gitignore`, `README.md`, `/.claude/launch.json` | development | Live `/api/v1/meta` reports srid 32632, Energy ADE 3.0 beta 7, 52,003 buildings | — |
| S2 | Building read layer, GeoJSON footprints, JSON detail, 3D surfaces | `app/citydb/{buildings,geometry}.py`, `app/exporters/{geojson,json_detail}.py`, `app/routers/buildings.py`, `tests/` | professional design | A small bbox gives an RFC 7946 FeatureCollection; `b_83` detail says "residential building" with wall area > 0 | S1 |
| S3 | Offline XSD validation (lxml + xmlschema) | `schemas/`, `scripts/build_schema_bundle.py`, `app/validation/xsd.py`, `app/routers/validate.py`, `tests/` | professional design | `cim-database/report_house.gml` is valid in both engines with networking off; a broken copy gives an error with its line | S1 |
| S4 | Streamed CityGML 2.0 core export | `app/exporters/citygml.py`, `app/routers/export.py`, `tests/` | professional design | Exporting 10 Torino buildings is XSD-valid, and the polygon count equals the DB count | S2, S3 |
| S5 | Energy ADE 3.0 beta 7 (ng3) read and write | `app/citydb/ade_ng3.py`, `app/exporters/citygml_ade.py`, `tests/` | professional design | On 25432 (Alderaan) the nrg3 export is valid and each element count equals its ng3 row count. On 65432 the export is valid with no nrg3 | S4 |
| S6 | CityJSON 2.0 export with the Energy ADE extension, and cjval | `app/exporters/cityjson.py`, `app/validation/cityjson.py`, `app/routers/{export,validate}.py`, `tests/` | professional design | cjval passes on 10 buildings | S2 |
| S7 | VIS layer catalogue and attribute lookup | `app/vis/layers.py`, `app/routers/vis.py`, `tests/` | development | `/api/v1/vis/layers` lists `torino_v2.*`, and every MasterJSON URL returns 200 | S1 |
| S8 | Dockerfile and compose | `Dockerfile`, `docker-compose.yml` | development | `docker compose config` passes, the image builds, and `/health` works against 65432 | S1–S7 |

Deploying to 130.192.238.11 waits for the user's go-ahead.
