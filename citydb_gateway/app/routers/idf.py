"""EnergyPlus IDF contracts: the converter's middle-layer JSON, one per building, paginated.

Spec: `INPUT_GUIDE.md` and `citygml2idf` (energycenterlab/Buildings_Models_Plugins,
project_EnergyPlus_IDF). Each contract is the converter's `middle_layer_<building>.json`, built
from the live 3DCityDB instead of a CityGML file; its writer turns it into the IDF.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection

from app.api_docs import EXAMPLE_GMLID, errors
from app.citydb import buildings as building_store
from app.citydb import idf as idf_store
from app.citydb.buildings import BuildingSelection
from app.citydb.meta import read_srs
from app.db import get_conn
from app.idf.contract import build_model, contract
from app.selection import building_selection
from app.settings import get_settings

router = APIRouter(tags=["idf"])

Mode = Literal["fast", "detailed"]

MODE_QUERY = Query(
    "fast",
    description="`fast` (the converter's default): every face between two zones is Adiabatic. "
    "`detailed` (`--detailed-interior`): a face between zones with a partner in another zone becomes a "
    "`Surface` pair, so heat crosses it.",
)


def _neighbours_query() -> Any:
    return Query(
        None, ge=0, le=get_settings().IDF_NEIGHBOURS_MAX_M,
        description="Neighbour distance R in metres (the converter's `--neighbours R`). Each contract then also "
        "holds `shading`: the outside faces of every building of the database whose footprint box is within R "
        "of its own, edge to edge. Omit for no neighbours.",
    )


def _contracts(
    conn: Connection, building_ids: list[int], mode: Mode, neighbours: float | None, citymodel: str | None
) -> tuple[list[dict[str, Any]], dict[str, list[str]], list[dict[str, Any]]]:
    """(contracts, warnings by building, refused buildings), in the order of `building_ids`."""
    if not building_ids:
        return [], {}, []
    srs = read_srs(conn)
    crs = {"srsName": srs["gml_srs_name"], "epsg": srs["srid"], "units": "metre"}
    extra = idf_store.neighbour_building_ids(conn, building_ids, neighbours, citymodel) if neighbours is not None else []
    stored = idf_store.read_buildings(conn, list(building_ids) + extra)
    constructions = idf_store.read_constructions(conn, idf_store.construction_ids(stored.values()))
    targets = [stored[building_id].gmlid for building_id in building_ids if building_id in stored]
    model, log = build_model(
        stored, constructions, crs, order=list(building_ids) + extra, detailed_interior=mode == "detailed",
        receivers=targets, neighbour_distance=neighbours,
    )
    contracts: list[dict[str, Any]] = []
    warnings: dict[str, list[str]] = {}
    refused: list[dict[str, Any]] = []
    for gmlid in targets:
        building = model.building(gmlid)
        lines = log.lines(gmlid)
        if building is None or not building.surfaces:
            reason = building.provenance.get("skipped", "no readable surface") if building else "not readable"
            refused.append({"building": gmlid, "reasons": [reason]})
            continue
        contracts.append(contract(model, gmlid))
        if lines:
            warnings[gmlid] = lines
    return contracts, warnings, refused


def _page(request: Request, conn: Connection, selection: BuildingSelection, limit: int | None, offset: int,
          mode: Mode, neighbours: float | None) -> dict[str, Any]:
    """One page of contracts for a selection (GET and POST share it)."""
    settings = get_settings()
    if selection.citymodel is not None and not building_store.citymodel_exists(conn, selection.citymodel):
        raise HTTPException(404, detail=f"No city model {selection.citymodel!r}; /api/v1/meta lists them")
    page_limit = limit if limit is not None else settings.IDF_PAGE_SIZE_DEFAULT
    if page_limit > settings.IDF_PAGE_SIZE_MAX:
        raise HTTPException(422, detail=f"limit must be <= {settings.IDF_PAGE_SIZE_MAX}")
    srid = read_srs(conn)["srid"]
    building_ids = building_store.select_building_ids(conn, selection, srid, page_limit, offset)
    matched = building_store.count_buildings(conn, selection, srid)
    contracts, warnings, refused = _contracts(conn, building_ids, mode, neighbours, selection.citymodel)
    next_offset = offset + len(building_ids)
    url = request.url.include_query_params
    page: dict[str, Any] = {
        "citymodel": selection.citymodel,
        "mode": mode,
        "neighbours": neighbours,
        "numberMatched": matched,
        "numberReturned": len(building_ids),
        "limit": page_limit,
        "offset": offset,
        "pagination": {"default_limit": settings.IDF_PAGE_SIZE_DEFAULT, "max_limit": settings.IDF_PAGE_SIZE_MAX},
        "next": str(url(limit=page_limit, offset=next_offset)) if next_offset < matched else None,
        "prev": str(url(limit=page_limit, offset=max(offset - page_limit, 0))) if offset > 0 else None,
    }
    if selection.gmlids:
        found = building_store.matched_gmlids(conn, selection, srid)
        page["requested"] = len(selection.gmlids)
        page["not_found"] = [gmlid for gmlid in dict.fromkeys(selection.gmlids) if gmlid not in found]
    page.update({"contracts": contracts, "warnings": warnings, "refused": refused})
    return page


class ContractList(BaseModel):
    buildings: list[str] = Field(..., min_length=1, description="Building gml:ids, e.g. [\"b_83\", \"b_0\"]")
    citymodel: str | None = Field(None, description="Optional: only buildings of this city model count as found "
                                                    "(and, with `neighbours`, only its buildings cast shadow)")


@router.get("/idf/contracts", summary="EnergyPlus IDF contracts, paginated", responses=errors(400, 404, 422))
def list_contracts(
    request: Request,
    selection: BuildingSelection = Depends(building_selection),
    limit: int | None = Query(
        None, ge=1,
        description="Contracts per page. Default and maximum are set by the server "
        "(`pagination.default_limit`, `pagination.max_limit` in the response).",
    ),
    offset: int = Query(0, ge=0, description="Buildings to skip, for paging"),
    mode: Mode = MODE_QUERY,
    neighbours: float | None = _neighbours_query(),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The JSON contracts of the EnergyPlus IDF converter (`citygml2idf`), one per building, in pages.

    Each item of `contracts` is a complete `middle_layer_<building id>.json`, the converter's middle
    layer: `crs`, `buildings` (one building: `zones`, `surfaces` with their corners in metres, EPSG:32632,
    lowered so the lowest point is z = 0, `windows`, and `shading` with `neighbours`), `constructions`,
    `materials`, `window_constructions`. The converter's writer turns it into the IDF as it is.
    Every object carries `provenance`, one readable line per value (`ok`, `absent` or `invalid`).

    Give `citymodel` (e.g. `torino_dt_v2.5`) for every building of that city model; narrow it with
    `bbox`, `gmlid` (repeatable) and `function`, then page with `limit` and `offset`; `next` and `prev`
    are ready-made URLs. A building that gets no IDF (no thermal zone, no readable surface, a surface no
    zone owns) is listed in `refused` with the reason, so `len(contracts) + len(refused)` equals
    `numberReturned`. `warnings` maps a building to the converter's warnings (its `warnings.txt`).
    With `gmlid`, `not_found` lists the ids that are not buildings (of the city model, if given).
    """
    return _page(request, conn, selection, limit, offset, mode, neighbours)


@router.post("/idf/contracts", summary="EnergyPlus IDF contracts of a list of buildings", responses=errors(400, 404, 422))
def list_contracts_for_buildings(
    request: Request,
    body: ContractList = Body(..., examples=[{"buildings": ["b_83", "b_0", "b_6586"], "citymodel": "torino_dt_v2.5"}]),
    limit: int | None = Query(None, ge=1, description="Contracts per page (default and maximum as for GET)"),
    offset: int = Query(0, ge=0, description="Buildings to skip, for paging"),
    mode: Mode = MODE_QUERY,
    neighbours: float | None = _neighbours_query(),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The contracts of the buildings listed in the body (`buildings`: gml:ids, at most IDF_LIST_MAX,
    10,000 by default), in the same page format as GET. Ids that are not buildings (or not in
    `citymodel`, when given) are listed in `not_found`. Contracts come in database order, a page at a
    time: to get the next page, POST the same body to the `next` URL.
    """
    ids = [gmlid.strip() for gmlid in body.buildings]
    if any(not gmlid for gmlid in ids):
        raise HTTPException(400, detail="buildings must not contain empty ids")
    if len(ids) > get_settings().IDF_LIST_MAX:
        raise HTTPException(422, detail=f"at most {get_settings().IDF_LIST_MAX} buildings per request")
    selection = BuildingSelection(gmlids=tuple(dict.fromkeys(ids)), citymodel=body.citymodel)
    return _page(request, conn, selection, limit, offset, mode, neighbours)


@router.get("/idf/contracts/{gmlid}", summary="One EnergyPlus IDF contract", responses=errors(404, 422))
def get_contract(
    gmlid: str = Path(..., description="Building gml:id; the contract's buildings[0].id", examples=[EXAMPLE_GMLID]),
    mode: Mode = MODE_QUERY,
    neighbours: float | None = _neighbours_query(),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The contract of one building, the content of `middle_layer_<gml:id>.json`.

    422 when the building gets no IDF (the detail gives the reason); 404 for an unknown gml:id. The
    converter's warnings for the building are reported by `/idf/contracts?gmlid=<id>` under `warnings`.
    """
    building_id = building_store.find_building_id(conn, gmlid)
    if building_id is None:
        raise HTTPException(404, detail=f"No building with gml:id {gmlid!r}")
    contracts, _warnings, refused = _contracts(conn, [building_id], mode, neighbours, None)
    if refused:
        raise HTTPException(422, detail="; ".join(refused[0]["reasons"]))
    return contracts[0]
