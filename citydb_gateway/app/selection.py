"""Query-parameter parsing shared by the building and export routers."""

from __future__ import annotations

from fastapi import HTTPException, Query

from app.api_docs import EXAMPLE_BBOX, EXAMPLE_CITYMODEL, EXAMPLE_FUNCTION, EXAMPLE_GMLID
from app.citydb.buildings import BuildingSelection
from app.settings import get_settings

BBox = tuple[float, float, float, float]


def parse_bbox(raw: str | None) -> BBox | None:
    """`minLon,minLat,maxLon,maxLat` in EPSG:4326, or None."""
    if raw is None:
        return None
    parts = raw.split(",")
    if len(parts) != 4:
        raise HTTPException(400, detail="bbox must be 'minLon,minLat,maxLon,maxLat' in EPSG:4326")
    try:
        min_lon, min_lat, max_lon, max_lat = (float(part) for part in parts)
    except ValueError as error:
        raise HTTPException(400, detail=f"bbox has a non-numeric value: {raw!r}") from error
    inside_world = -180 <= min_lon <= 180 and -180 <= max_lon <= 180 and -90 <= min_lat <= 90 and -90 <= max_lat <= 90
    if not inside_world or min_lon >= max_lon or min_lat >= max_lat:
        raise HTTPException(400, detail="bbox must be lon/lat in EPSG:4326 with min < max")
    return (min_lon, min_lat, max_lon, max_lat)


def clamp_bbox(bbox: BBox, area_of_use: BBox) -> BBox | None:
    """Intersect a request bbox with the storage CRS's area of use.

    A bbox far outside a UTM zone projects to a meaningless rectangle (a world bbox
    matched 0 Torino buildings), so it is cut to the zone first. None = no overlap.
    """
    min_lon = max(bbox[0], area_of_use[0])
    min_lat = max(bbox[1], area_of_use[1])
    max_lon = min(bbox[2], area_of_use[2])
    max_lat = min(bbox[3], area_of_use[3])
    if min_lon >= max_lon or min_lat >= max_lat:
        return None
    return (min_lon, min_lat, max_lon, max_lat)


def public_url(request, route_name: str, **path_params: str) -> str:  # noqa: ANN001 - fastapi Request
    """Absolute URL of a gateway route, from GATEWAY_PUBLIC_BASE_URL when it is set."""
    base = get_settings().GATEWAY_PUBLIC_BASE_URL.rstrip("/")
    if not base:
        return str(request.url_for(route_name, **path_params))
    return base + str(request.app.url_path_for(route_name, **path_params))


def _non_empty(values: list[str] | None, name: str) -> tuple[str, ...] | None:
    if values is None:
        return None
    if any(not value.strip() for value in values):
        raise HTTPException(400, detail=f"{name} must not be empty")
    return tuple(values)


def building_selection(
    bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat in EPSG:4326", examples=[EXAMPLE_BBOX]),
    gmlid: list[str] | None = Query(None, description="Building gml:id; repeat or comma-separate for several", examples=[[EXAMPLE_GMLID]]),
    function: str | None = Query(None, description="Exact building function, e.g. 'residential building'",
                                 examples=[EXAMPLE_FUNCTION]),
    citymodel: str | None = Query(None, description="gml:id of a CityModel: only its buildings (list in /meta)",
                                  examples=[EXAMPLE_CITYMODEL]),
) -> BuildingSelection:
    """FastAPI dependency turning query parameters into a BuildingSelection."""
    # gmlid may be repeated and/or comma-separated: ?gmlid=b_1,b_2&gmlid=b_3
    gmlids = _non_empty([part.strip() for value in gmlid for part in value.split(",")] if gmlid else None, "gmlid")
    functions = _non_empty([function] if function is not None else None, "function")
    citymodels = _non_empty([citymodel] if citymodel is not None else None, "citymodel")
    parsed = parse_bbox(bbox)
    clamped = clamp_bbox(parsed, get_settings().CRS_AREA_OF_USE_4326) if parsed is not None else None
    return BuildingSelection(
        gmlids=gmlids,
        bbox_4326=clamped,
        function=functions[0] if functions else None,
        citymodel=citymodels[0] if citymodels else None,
        matches_nothing=parsed is not None and clamped is None,
    )
