"""EuReCa simulator contract: one JSON per building, paginated.

Spec: `EuReCa contract in JSON.md` (energycenterlab/Buildings_Models_Plugins, project_EuReCa).
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection

from app.api_docs import EXAMPLE_GMLID, errors
from app.citydb import buildings as building_store
from app.citydb import eureca as eureca_store
from app.citydb.buildings import BuildingSelection
from app.citydb.meta import read_building_extent_4326, read_srs
from app.db import get_conn
from app.exporters.eureca_contract import build_contract, build_site
from app.selection import building_selection
from app.settings import get_settings

router = APIRouter(tags=["eureca"])


def _site(request: Request, conn: Connection, srid: int) -> dict[str, Any]:
    """One site for the whole database (the contract asks for the same numbers in every building
    of an area, to share one weather year). Cached for META_CACHE_SECONDS."""
    cached = getattr(request.app.state, "eureca_site_cache", None)
    if cached is not None and time.monotonic() - cached[0] < get_settings().META_CACHE_SECONDS:
        return cached[1]
    extent = read_building_extent_4326(conn, srid)
    if extent is None:
        raise HTTPException(404, detail="The database holds no buildings")
    ring = extent["coordinates"][0]
    longitudes = [point[0] for point in ring]
    latitudes = [point[1] for point in ring]
    site = build_site((min(latitudes) + max(latitudes)) / 2, (min(longitudes) + max(longitudes)) / 2)
    request.app.state.eureca_site_cache = (time.monotonic(), site)
    return site


def _contracts(
    request: Request, conn: Connection, building_ids: list[int]
) -> tuple[list[dict[str, Any]], dict[str, list[str]], list[dict[str, Any]]]:
    """(contracts, warnings by building, refused buildings), in the order of `building_ids`."""
    if not building_ids:
        return [], {}, []
    srid = read_srs(conn)["srid"]
    site = _site(request, conn, srid)
    buildings = building_store.read_buildings(conn, building_ids)
    zones_by_building = eureca_store.read_zones(conn, building_ids)
    weights = eureca_store.read_building_weights(conn, building_ids)
    construction_ids = [
        surface.construction_id
        for zones in zones_by_building.values()
        for zone in zones
        for surface in zone.surfaces
        if surface.construction_id is not None
    ]
    constructions = eureca_store.read_constructions(conn, construction_ids)
    contracts: list[dict[str, Any]] = []
    warnings: dict[str, list[str]] = {}
    refused: list[dict[str, Any]] = []
    for building in buildings:
        contract, building_warnings, refusals = build_contract(
            building, zones_by_building.get(building["id"], []), constructions,
            weights.get(building["id"]), site,
        )
        if contract is None:
            refused.append({"building": building["gmlid"], "reasons": refusals})
            continue
        contracts.append(contract)
        if building_warnings:
            warnings[building["gmlid"]] = building_warnings
    return contracts, warnings, refused


def _page(request: Request, conn: Connection, selection: BuildingSelection, limit: int | None, offset: int,
          post: bool = False) -> dict[str, Any]:
    """One page of contracts for a selection (GET and POST share it)."""
    settings = get_settings()
    if selection.citymodel is not None and not building_store.citymodel_exists(conn, selection.citymodel):
        raise HTTPException(404, detail=f"No city model {selection.citymodel!r}; /api/v1/meta lists them")
    page_limit = limit if limit is not None else settings.EURECA_PAGE_SIZE_DEFAULT
    if page_limit > settings.EURECA_PAGE_SIZE_MAX:
        raise HTTPException(422, detail=f"limit must be <= {settings.EURECA_PAGE_SIZE_MAX}")
    srid = read_srs(conn)["srid"]
    building_ids = building_store.select_building_ids(conn, selection, srid, page_limit, offset)
    matched = building_store.count_buildings(conn, selection, srid)
    contracts, warnings, refused = _contracts(request, conn, building_ids)
    next_offset = offset + len(building_ids)
    url = request.url.include_query_params
    page: dict[str, Any] = {
        "citymodel": selection.citymodel,
        "numberMatched": matched,
        "numberReturned": len(building_ids),
        "limit": page_limit,
        "offset": offset,
        "pagination": {
            "default_limit": settings.EURECA_PAGE_SIZE_DEFAULT,
            "max_limit": settings.EURECA_PAGE_SIZE_MAX,
        },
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
    citymodel: str | None = Field(None, description="Optional: only buildings of this city model count as found")


@router.get("/eureca/contracts", summary="EuReCa contracts, paginated", responses=errors(400, 404, 422))
def list_contracts(
    request: Request,
    selection: BuildingSelection = Depends(building_selection),
    limit: int | None = Query(
        None, ge=1,
        description="Contracts per page. Default and maximum are set by the server "
        "(`pagination.default_limit`, `pagination.max_limit` in the response).",
    ),
    offset: int = Query(0, ge=0, description="Buildings to skip, for paging"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The JSON contracts the EuReCa simulator reads (Path B), one per building, in pages.

    Give `citymodel` (e.g. `torino_dt_v2.5`) to get every building of that city model; narrow it
    with `bbox`, `gmlid` (repeatable) and `function` if needed, then page with
    `limit` and `offset`; `next` and `prev` are ready-made URLs. Each item of `contracts` is
    a complete `<building id>.eureca.json`: `site`, `building`, `zones` with their `surfaces`
    (corners in metres, EPSG:32632, east/north/height; `wwr`; `window`; `construction` as layers
    or a U-value). `plant` is left out: the database holds no devices, so the run's plant applies.

    A page counts buildings of the selection. A building the contract cannot describe correctly
    (no thermal zone, no closed solid, no outer surface) is not emitted; it is listed in `refused`
    with the reason, so `len(contracts) + len(refused)` equals `numberReturned`.
    `warnings` maps a building to values the database does not hold and EuReCa will fill on its
    own (for example a ground floor without a U-value: EuReCa uses 1.0).
    With `gmlid`, `not_found` lists the ids that are not buildings (of the city model, if given).
    """
    return _page(request, conn, selection, limit, offset)


@router.post("/eureca/contracts", summary="EuReCa contracts of a list of buildings", responses=errors(400, 404, 422))
def list_contracts_for_buildings(
    request: Request,
    body: ContractList = Body(..., examples=[{"buildings": ["b_83", "b_0", "b_1"], "citymodel": "torino_dt_v2.5"}]),
    limit: int | None = Query(None, ge=1, description="Contracts per page (default and maximum as for GET)"),
    offset: int = Query(0, ge=0, description="Buildings to skip, for paging"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The contracts of the buildings listed in the body (`buildings`: gml:ids, at most EURECA_LIST_MAX,
    10,000 by default), in the same page format as GET. Ids that are not buildings (or not in
    `citymodel`, when given) are listed in `not_found`. Contracts come in database order, a page at a
    time: to get the next page, POST the same body to the `next` URL.
    """
    ids = [gmlid.strip() for gmlid in body.buildings]
    if any(not gmlid for gmlid in ids):
        raise HTTPException(400, detail="buildings must not contain empty ids")
    if len(ids) > get_settings().EURECA_LIST_MAX:
        raise HTTPException(422, detail=f"at most {get_settings().EURECA_LIST_MAX} buildings per request")
    selection = BuildingSelection(gmlids=tuple(dict.fromkeys(ids)), citymodel=body.citymodel)
    return _page(request, conn, selection, limit, offset)


@router.get("/eureca/contracts/{gmlid}", summary="One EuReCa contract", responses=errors(404, 422))
def get_contract(
    request: Request,
    gmlid: str = Path(..., description="Building gml:id; the contract's building.id", examples=[EXAMPLE_GMLID]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """The contract of one building, the content of `<gml:id>.eureca.json`.

    422 when the building cannot be described correctly (the detail gives the reason);
    404 for an unknown gml:id. The values EuReCa fills on its own are reported by
    `/eureca/contracts?gmlid=<id>` under `warnings`.
    """
    building_id = building_store.find_building_id(conn, gmlid)
    if building_id is None:
        raise HTTPException(404, detail=f"No building with gml:id {gmlid!r}")
    contracts, _warnings, refused = _contracts(request, conn, [building_id])
    if refused:
        raise HTTPException(422, detail="; ".join(refused[0]["reasons"]))
    return contracts[0]
