from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy import Connection

from app.api_docs import EXAMPLE_GMLID, errors
from app.citydb import buildings as building_store
from app.citydb.buildings import BuildingSelection
from app.citydb.geometry import read_openings, read_surfaces
from app.citydb.meta import read_srs
from app.db import get_conn
from app.exporters.geojson import building_collection, surface_collection
from app.exporters.json_detail import building_detail
from app.selection import building_selection
from app.settings import get_settings

router = APIRouter(tags=["buildings"])


def _require_building(conn: Connection, gmlid: str) -> int:
    building_id = building_store.find_building_id(conn, gmlid)
    if building_id is None:
        raise HTTPException(404, detail=f"No building with gml:id {gmlid!r}")
    return building_id


@router.get("/buildings", summary="List building footprints", responses=errors(400))
def list_buildings(
    selection: BuildingSelection = Depends(building_selection),
    limit: int = Query(100, ge=1, description="Page size, at most 5000"),
    offset: int = Query(0, ge=0, description="Number of buildings to skip, for paging"),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Building footprints (union of GroundSurfaces) as a GeoJSON FeatureCollection in EPSG:4326.

    Each feature carries gml:id, function, measured height and year of construction.
    `numberMatched` is the total for the selection; page with `limit` and `offset`.
    """
    max_limit = get_settings().LIST_MAX_LIMIT
    if limit > max_limit:
        raise HTTPException(422, detail=f"limit must be <= {max_limit}")
    srid = read_srs(conn)["srid"]
    building_ids = building_store.select_building_ids(conn, selection, srid, limit, offset)
    buildings = building_store.read_buildings(conn, building_ids)
    footprints = building_store.read_footprints_4326(conn, building_ids)
    matched = building_store.count_buildings(conn, selection, srid)
    collection = building_collection(buildings, footprints, number_matched=matched)
    collection["limit"] = limit
    collection["offset"] = offset
    return collection


@router.get("/buildings/{gmlid}", summary="Building details", responses=errors(404))
def get_building(
    gmlid: str = Path(..., description="Building gml:id", examples=[EXAMPLE_GMLID]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Attributes, generic attributes, addresses and a 3D surface summary of one building.

    The surface summary gives roof, wall and ground areas, window area, and the window-to-wall
    ratio (WWR) per orientation (N, NE, E, ...), computed from the LoD2/LoD3 geometry.
    """
    building_id = _require_building(conn, gmlid)
    srid = read_srs(conn)["srid"]
    building = building_store.read_buildings(conn, [building_id])[0]
    footprint = building_store.read_footprints_4326(conn, [building_id]).get(building_id)
    generic = building_store.read_generic_attributes(conn, [building_id]).get(building_id, [])
    addresses = building_store.read_addresses(conn, [building_id]).get(building_id, [])
    surfaces = read_surfaces(conn, [building_id])
    openings = read_openings(conn, [building_id])
    return building_detail(building, footprint, generic, addresses, surfaces, openings, srid)


@router.get("/buildings/{gmlid}/surfaces", summary="Building surfaces in 3D", responses=errors(404))
def get_building_surfaces(
    gmlid: str = Path(..., description="Building gml:id", examples=[EXAMPLE_GMLID]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Every wall, roof and ground surface and every window and door as a MultiPolygon Z
    GeoJSON feature in EPSG:4326, with its class and LoD. Feature ids are `<gml:id>/lod<n>`.
    """
    building_id = _require_building(conn, gmlid)
    surfaces = read_surfaces(conn, [building_id], target_srid=4326)
    openings = read_openings(conn, [building_id], target_srid=4326)
    return surface_collection(surfaces, openings)
