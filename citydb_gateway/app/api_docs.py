"""OpenAPI text shared by the app and the routers.

The same text feeds `/docs` and the Postman collection (`scripts/build_postman_collection.py`),
so keep it written for someone who has never seen 3DCityDB.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

EXAMPLE_GMLID = "b_83"
EXAMPLE_BBOX = "7.7356,45.0474,7.7386,45.0504"
EXAMPLE_FUNCTION = "residential building"
EXAMPLE_CITYMODEL = "torino_dt_v2.5"
EXAMPLE_LAYER = "torino"

API_DESCRIPTION = """\
Read-only HTTP API over the Torino city model stored in **3DCityDB 4.4** with the
**Energy ADE 3.0 (beta 7)**. About 52,000 buildings with LoD2 walls, roofs and grounds,
LoD3 windows, and Energy ADE content (thermal zones, thermal boundaries, constructions).

## Base URL
Every route is under `/api/v1`, except `/health`. Interactive docs are at `/docs`.

## Selecting buildings
`/buildings`, both export routes, `/eureca/contracts` and `/idf/contracts` share four query parameters, combined with AND:

| Parameter | Meaning |
|---|---|
| `bbox` | `minLon,minLat,maxLon,maxLat` in EPSG:4326, e.g. `7.7356,45.0474,7.7386,45.0504` |
| `gmlid` | Building gml:id, e.g. `b_83`. Repeat it for several: `?gmlid=b_83&gmlid=b_6` |
| `function` | Exact building function: `residential building`, `office building`, `building for education and research` |
| `citymodel` | gml:id of a CityModel stored in 3DCityDB, e.g. `torino_dt_v2.5` (all 52,003 buildings); `/meta` lists them |

Exports are capped at **2,000 buildings** (500 with `validate=true`). A larger selection
returns 413; whole-city exports belong to the 3DCityDB Importer/Exporter.

## Coordinates
- GeoJSON and JSON routes (`/buildings…`): **EPSG:4326** longitude/latitude (RFC 7946).
- CityGML and CityJSON exports: the storage CRS **EPSG:32632** (UTM zone 32N), orthometric heights.

## Errors
Errors are JSON: `{"detail": "<message>"}`.

| Status | When |
|---|---|
| 400 | A parameter is malformed (bad `bbox`, empty `gmlid`) |
| 404 | Unknown gml:id, or the selection matches no building |
| 413 | The selection or the upload is too large |
| 422 | A parameter has the wrong type or is out of range |
| 502 | The 3D web map is unreachable (visualizer routes), or the GTT feed (transit routes) |
| 503 | The database is unreachable (`/health`) |

The API needs no authentication and never writes to the database.
"""

TAGS: list[dict[str, str]] = [
    {"name": "meta", "description": "Service health and facts about the database: version, CRS, ADEs, object counts."},
    {"name": "buildings", "description": "Building footprints, details and 3D surfaces as GeoJSON/JSON, for services and web maps."},
    {"name": "export", "description": "CityGML 2.0 + Energy ADE 3.0 and CityJSON 2.0 of a building selection, for simulators."},
    {"name": "validate", "description": "Offline validation of uploaded CityGML (XSD) and CityJSON files."},
    {"name": "visualizer", "description": "The 3DCityDB 3D web map: tile layer catalogue, viewer links and picked-object attributes."},
    {"name": "dynamizer", "description": "Dynamizer ADE time series: a city object's Dynamizers, one series (the SensorConnection target) and zones x times frames for the 3D viewer."},
    {"name": "eureca", "description": "EuReCa simulator contracts: one JSON per building (site, zones, surfaces, constructions), paginated; page size is configurable per request and per deployment."},
    {"name": "idf", "description": "EnergyPlus IDF converter contracts (citygml2idf middle layer): one JSON per building (zones, surfaces, windows, constructions, materials, neighbour shading), paginated, ready for the converter's IDF writer."},
    {"name": "clip", "description": "Cut the whole city model (buildings, terrain, roads, railways, trees, street furniture, water, transit routes) to a polygon, as GeoJSON, CityJSON, CityGML or GLB."},
    {"name": "transit", "description": "GTT public transport (non-commercial open data): live trams and buses from the GTFS-Realtime feed, snapped to their routes with heights from 3DCityDB, and the 3D route paths they move along."},
]


class ErrorDetail(BaseModel):
    detail: str


_ERROR_TEXT = {
    400: "Malformed parameter",
    404: "Not found",
    422: "Out of range, or the building has no valid EuReCa / IDF contract",
    413: "Selection or upload too large",
    502: "Upstream unreachable (3D web map, GTT feed)",
    503: "Database unreachable",
}


def errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    """`responses=` entries for the given error statuses, all shaped `{"detail": ...}`."""
    return {code: {"model": ErrorDetail, "description": _ERROR_TEXT[code]} for code in codes}


def file_response(media_type: str, description: str) -> dict[int | str, dict[str, Any]]:
    """A 200 response whose body is a file in `media_type` rather than JSON."""
    return {200: {"description": description, "content": {media_type: {"schema": {"type": "string", "format": "binary"}}}}}
