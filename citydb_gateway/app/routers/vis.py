from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import Connection

from app.api_docs import EXAMPLE_GMLID, EXAMPLE_LAYER, errors
from app.citydb.objects import read_object_summary
from app.db import get_conn
from app.selection import public_url
from app.settings import get_settings
from app.vis.layers import VisLayer, scan_directory, scan_http, viewer_url

router = APIRouter(tags=["visualizer"])


def _layers(request: Request) -> list[VisLayer]:
    """VIS layers, cached for META_CACHE_SECONDS."""
    settings = get_settings()
    cached = getattr(request.app.state, "vis_layers", None)
    if cached is not None and time.monotonic() - cached[0] < settings.META_CACHE_SECONDS:
        return cached[1]
    if settings.VIS_DATA_DIR is not None and settings.VIS_DATA_DIR.is_dir():
        layers = scan_directory(settings.VIS_DATA_DIR, settings.VIS_PUBLIC_BASE_URL)
    else:
        try:
            layers = scan_http(settings.VIS_PUBLIC_BASE_URL)
        except Exception as error:  # noqa: BLE001 - any network failure means "web map unreachable"
            raise HTTPException(502, detail=f"VIS web map at {settings.VIS_PUBLIC_BASE_URL} is unreachable: {error}") from error
    request.app.state.vis_layers = (time.monotonic(), layers)
    return layers


@router.get("/vis/layers", summary="List 3D tile layers", responses=errors(502))
def list_layers(
    request: Request,
    display_form: str | None = Query(None, description="collada | extruded | footprint | geometry"),
) -> dict[str, Any]:
    """The 3D tile layers exported by the 3DCityDB Importer/Exporter (KML/COLLADA/glTF tiles with a
    MasterJSON index) and served by the 3D web map on port 28000. Each layer gives its MasterJSON URL,
    which the 3DCityDB web client loads.
    """
    layers = [layer for layer in _layers(request) if display_form is None or layer.display_form == display_form]
    return {
        "viewer": f"{get_settings().VIS_PUBLIC_BASE_URL.rstrip('/')}/3dwebclient/",
        "layers": [layer.as_dict() for layer in layers],
    }


@router.get("/vis/viewer-link", summary="3D viewer link", responses=errors(404, 502))
def get_viewer_link(
    request: Request,
    layer: list[str] = Query(..., description="Layer name from /vis/layers; repeat for several",
                             examples=[[EXAMPLE_LAYER]]),
    display_form: str = Query("collada", description="collada | extruded | footprint | geometry"),
    thematic: bool = Query(True, description="Point the viewer's info panel at /vis/thematic"),
) -> dict[str, str]:
    """A 3DCityDB web client URL that opens the named layers, with the info panel wired to this API."""
    by_name = {(item.name, item.display_form): item for item in _layers(request)}
    missing = [name for name in layer if (name, display_form) not in by_name]
    if missing:
        raise HTTPException(404, detail=f"Unknown layer(s) for display form {display_form!r}: {missing}")
    thematic_url = public_url(request, "get_thematic") if thematic else None
    chosen = [by_name[(name, display_form)] for name in layer]
    return {"url": viewer_url(get_settings().VIS_PUBLIC_BASE_URL, chosen, thematic_url)}


@router.get("/vis/objects/{gmlid}", summary="Picked object attributes", responses=errors(404))
def get_object(
    gmlid: str = Path(..., description="gml:id of any city object: building, wall, window, tree, ...",
                      examples=[EXAMPLE_GMLID]),
    conn: Connection = Depends(get_conn),
) -> dict[str, Any]:
    """Flat attributes of one city object (building, wall, window, tree, ...), as shown in the viewer's
    info panel when the object is clicked.
    """
    summary = read_object_summary(conn, gmlid)
    if summary is None:
        raise HTTPException(404, detail=f"No city object with gml:id {gmlid!r}")
    return summary


@router.get("/vis/thematic", name="get_thematic", summary="Thematic lookup for the viewer")
def get_thematic(
    gmlid: str = Query(..., description="PostgREST style: eq.<gml:id> (a plain id also works)"),
    conn: Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    """PostgREST-shaped lookup (`?gmlid=eq.<id>` -> [row]) for the web client's thematic data source."""
    identifier = gmlid[3:] if gmlid.startswith("eq.") else gmlid
    summary = read_object_summary(conn, identifier)
    return [summary] if summary is not None else []
