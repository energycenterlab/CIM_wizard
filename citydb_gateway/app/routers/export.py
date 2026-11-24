from __future__ import annotations

from dataclasses import asdict, dataclass

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from sqlalchemy import Engine

from app.api_docs import errors, file_response
from app.citydb import buildings as building_store
from app.citydb.buildings import BuildingSelection
from app.citydb.meta import read_srs
from app.exporters.citygml import AdeWriter, iter_citygml
from app.exporters.cityjson import EXTENSION_FILE, build_cityjson
from app.selection import building_selection, public_url
from app.settings import get_settings
from app.validation.cityjson import validate_cityjson
from app.validation.xsd import validate_citygml

router = APIRouter(tags=["export"])

VALIDATE_MAX_BUILDINGS = 500
CITYJSON_SCHEMA_FILES = {EXTENSION_FILE, "energy-ade3-v2.0.source.ext.json"}


@dataclass(frozen=True)
class ResolvedSelection:
    building_ids: list[int]
    srid: int
    srs_name: str
    envelope: tuple[float, ...] | None


def resolve_selection(engine: Engine, selection: BuildingSelection, cap: int) -> ResolvedSelection:
    """Count, cap and list the selected buildings with a short-lived connection, so that
    HTTP errors are raised before any streaming starts."""
    with engine.connect() as conn:
        srs = read_srs(conn)
        matched = building_store.count_buildings(conn, selection, srs["srid"])
        if matched == 0:
            raise HTTPException(404, detail="The selection matches no building")
        if matched > cap:
            raise HTTPException(
                413,
                detail=(
                    f"The selection matches {matched} buildings; the export cap is {cap}. "
                    "Narrow it with bbox/gmlid/function, or use the 3DCityDB Importer/Exporter for whole-city exports."
                ),
            )
        building_ids = building_store.select_building_ids(conn, selection, srs["srid"], limit=cap)
        envelope = building_store.read_envelope_3d(conn, building_ids)
    return ResolvedSelection(building_ids, srs["srid"], srs["gml_srs_name"], envelope)


def ade_writer(enabled: bool, building_ids: list[int]) -> AdeWriter | None:
    if not enabled:
        return None
    from app.exporters.citygml_ade import EnergyAdeWriter

    return EnergyAdeWriter(exported_building_ids=building_ids)


@router.get(
    "/export/citygml",
    summary="Export CityGML 2.0 + Energy ADE",
    response_class=Response,
    responses=file_response("application/gml+xml", "CityGML 2.0 document (streamed)") | errors(400, 404, 413),
)
def export_citygml(
    request: Request,
    selection: BuildingSelection = Depends(building_selection),
    ade: bool = Query(True, description="Include Energy ADE 3.0 (nrg3) content where ng3 rows exist"),
    validate: bool = Query(False, description=f"XSD-validate before sending (max {VALIDATE_MAX_BUILDINGS} buildings)"),
):
    """CityGML 2.0 of the selected buildings in EPSG:32632, with Energy ADE 3.0 beta 7 (`nrg3`) content.

    Buildings carry their LoD2 boundary surfaces and LoD3 windows and doors. With `ade=true` they also
    carry thermal zones, thermal boundaries, constructions and the other Energy ADE objects stored
    for them. The response streams; `X-Building-Count` gives the number of buildings.
    With `validate=true` the document is checked against the XSDs first (slower, max 500 buildings).
    """
    engine: Engine = request.app.state.engine
    cap = get_settings().EXPORT_MAX_BUILDINGS
    if validate:
        cap = min(cap, VALIDATE_MAX_BUILDINGS)
    resolved = resolve_selection(engine, selection, cap)
    chunks = iter_citygml(engine, resolved.building_ids, resolved.srs_name, resolved.envelope, ade=ade_writer(ade, resolved.building_ids))
    headers = {
        "Content-Disposition": 'attachment; filename="citydb_export.gml"',
        "X-Building-Count": str(len(resolved.building_ids)),
    }
    if not validate:
        return StreamingResponse(chunks, media_type="application/gml+xml", headers=headers)

    document = b"".join(chunks)
    report = validate_citygml(document, engine="lxml", max_errors=50)
    if not report.valid:
        return JSONResponse({"detail": "The exported document failed XSD validation", "report": asdict(report)}, 500)
    return Response(document, media_type="application/gml+xml", headers=headers | {"X-XSD-Valid": "true"})


@router.get(
    "/export/cityjson",
    summary="Export CityJSON 2.0",
    response_class=JSONResponse,
    responses=file_response("application/city+json", "CityJSON 2.0 document") | errors(400, 404, 413),
)
def export_cityjson(
    request: Request,
    selection: BuildingSelection = Depends(building_selection),
    ade: bool = Query(True, description="Include Energy ADE content as the EnergyADE3 extension"),
    validate: bool = Query(False, description="Validate (schema, extension, references) before sending"),
):
    """CityJSON 2.0 of the selected buildings in EPSG:32632, with vertices quantised to millimetres.

    With `ade=true` the Energy ADE content uses the `EnergyADE3` extension, served by
    `/schemas/cityjson/energy-ade3-gateway.ext.json`: thermal zones become child city objects and
    building-level attributes get the `+Energy-` prefix.
    """
    engine: Engine = request.app.state.engine
    cap = get_settings().EXPORT_MAX_BUILDINGS
    if validate:
        cap = min(cap, VALIDATE_MAX_BUILDINGS)
    resolved = resolve_selection(engine, selection, cap)
    extension_url = public_url(request, "get_cityjson_schema", file_name=EXTENSION_FILE)
    document = build_cityjson(
        engine, resolved.building_ids, resolved.srid, resolved.envelope, ade=ade_writer(ade, resolved.building_ids), extension_url=extension_url
    )
    headers = {
        "Content-Disposition": 'attachment; filename="citydb_export.city.json"',
        "X-Building-Count": str(len(resolved.building_ids)),
    }
    if validate:
        report = validate_cityjson(document, max_errors=50)
        if not report.valid:
            return JSONResponse({"detail": "The exported document failed CityJSON validation", "report": asdict(report)}, 500)
        headers["X-CityJSON-Valid"] = "true"
    return JSONResponse(document, media_type="application/city+json", headers=headers)


@router.get("/schemas/cityjson/{file_name}", name="get_cityjson_schema", summary="CityJSON extension schema", responses=errors(404))
def get_cityjson_schema(
    file_name: str = Path(..., description="energy-ade3-gateway.ext.json or energy-ade3-v2.0.source.ext.json",
                          examples=[EXTENSION_FILE]),
) -> FileResponse:
    """The CityJSON extension and schema files the exports reference (local files only)."""
    if file_name not in CITYJSON_SCHEMA_FILES:
        raise HTTPException(404, detail=f"No schema file {file_name!r}")
    return FileResponse(get_settings().SCHEMA_DIR / "cityjson" / file_name, media_type="application/json")
