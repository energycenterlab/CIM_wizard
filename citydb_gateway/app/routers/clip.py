"""Clip the whole city model to a polygon: buildings, relief, roads, railways, trees, city
furniture, water and generic objects.

- geojson, cityjson, citygml: one file with everything, in the response.
- glb: a stored clip with one GLB per layer, all in one local frame (for three.js and other
  3D engines); the response is a manifest with the layer URLs.
- webmap: a 3DCityDB web-map link that shows the clip's objects from the Importer/Exporter tiles.
glb and webmap of the same request share one clip id.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from enum import Enum
from typing import Any

import shapely
import shapely.ops
from fastapi import APIRouter, Body, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from shapely.geometry.base import BaseGeometry
from sqlalchemy import Connection, Engine

from app.api_docs import errors
from app.citydb.meta import read_srs
from app.clip import session as clip_store
from app.clip.out_citygml import iter_citygml
from app.clip.out_cityjson import build_cityjson
from app.clip.out_geojson import build_geojson
from app.clip.out_glb import build_glb, clip_origin
from app.clip.region import Region, build_region, parse_polygon_body, parse_polygon_text, transformer
from app.clip.session import ClipSession
from app.clip.store import LAYERS, ClipResult, clip, clip_envelope, parse_layers, top_level_gmlids
from app.exporters.cityjson import EXTENSION_FILE
from app.routers.export import ade_writer
from app.routers.vis import _layers as vis_catalogue
from app.selection import public_url
from app.settings import get_settings
from app.vis import clip_layer
from app.vis.layers import VisLayer, viewer_url

router = APIRouter(tags=["clip"])

# About 170 x 180 m by the Po (Murazzi): 9 buildings and every other layer.
EXAMPLE_POLYGON_WKT = "POLYGON((7.697 45.0635, 7.6992 45.0635, 7.6992 45.0651, 7.697 45.0651, 7.697 45.0635))"
EXAMPLE_POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[7.697, 45.0635], [7.6992, 45.0635], [7.6992, 45.0651], [7.697, 45.0651], [7.697, 45.0635]]],
}
# The clip id of EXAMPLE_POLYGON_WKT with every layer and cut=true (tests check it).
EXAMPLE_CLIP_ID = "9f715e60f9a564259920"
GLB_AXES = "glTF y-up, metres from origin: x = east, y = up, z = south (origin = EPSG:32632 easting, northing, height)"


class ClipFormat(str, Enum):
    geojson = "geojson"
    cityjson = "cityjson"
    citygml = "citygml"
    glb = "glb"
    webmap = "webmap"


FILE_TYPES = {
    ClipFormat.geojson: ("application/geo+json", "geojson"),
    ClipFormat.cityjson: ("application/city+json", "city.json"),
    ClipFormat.citygml: ("application/gml+xml", "gml"),
}
_RESPONSES = {
    200: {
        "description": "geojson, cityjson, citygml: the clipped city model. glb: the manifest of the per-layer GLBs. "
                       "webmap: the web-map link.",
        "content": {
            "application/geo+json": {"schema": {"type": "object"}},
            "application/city+json": {"schema": {"type": "object"}},
            "application/gml+xml": {"schema": {"type": "string"}},
            "application/json": {"schema": {"type": "object"}},
        },
    },
} | errors(400, 404, 413, 422)

_FORMAT = Path(..., description="geojson, cityjson, citygml (one file); glb (manifest of one GLB per layer); "
               "webmap (3DCityDB web-map link)", examples=["geojson"])
_LAYERS = Query(None, description=f"Comma-separated layers to include, default all: {', '.join(LAYERS)}",
                examples=["buildings,relief,roads"])
_CUT = Query(True, description="Cut relief, roads, railways, water and curves at the polygon edge. "
             "false: keep every object that touches the polygon whole")
_SRID = Query(4326, description="CRS of the polygon: 4326 (longitude, latitude; default) or 32632 (UTM 32N metres)")
_ADE = Query(False, description="Add the buildings' Energy ADE content (citygml and cityjson only)")
_OPEN = Query(False, description="webmap only: answer with a redirect to the web map instead of JSON (for browsers)")
_CLIP_ID = Path(..., description="Clip id from /clip/glb or /clip/webmap", examples=[EXAMPLE_CLIP_ID])


def _counts(result: ClipResult) -> dict[str, int]:
    counts = Counter(item.cls for item in result.objects.values())
    if result.building_ids:
        counts["Building"] = len(result.building_ids)
    return dict(sorted(counts.items()))


def _summary(result: ClipResult, layers: set[str], cut: bool) -> dict[str, Any]:
    return {
        "polygon_area_m2": round(result.region.area_m2, 1),
        "layers": [layer for layer in LAYERS if layer in layers],
        "cut": cut,
        "counts": _counts(result),
    }


def _bbox_4326(region: Region) -> list[float]:
    projected = shapely.ops.transform(transformer(region.srid, 4326).transform, region.storage)
    return [round(value, 7) for value in projected.bounds]


def _region(conn: Connection, geometry: BaseGeometry, srid: int) -> tuple[Region, dict[str, Any]]:
    srs = read_srs(conn)
    if srid not in (4326, srs["srid"]):
        raise HTTPException(400, detail=f"srid must be 4326 or {srs['srid']}")
    return build_region(geometry, srid, srs["srid"]), srs


def _session(conn: Connection, region: Region, layers: set[str], cut: bool) -> ClipSession:
    """The stored clip for this request: reused when it exists, else selected and saved."""
    identifier = clip_store.clip_id(region.wkt, cut, sorted(layers))
    if clip_store.exists(identifier):
        return clip_store.load(identifier)
    clip_store.cleanup()
    result = clip(conn, region, layers, cut)
    if result.object_count == 0:
        raise HTTPException(404, detail="The polygon holds no city object of the requested layers")
    per_layer = Counter(item.layer for item in result.objects.values())
    if result.building_ids:
        per_layer["buildings"] = len(result.building_ids)
    session = ClipSession(
        id=identifier,
        created=time.time(),
        srid=region.srid,
        polygon_wkt=region.wkt,
        cut=cut,
        layers=[layer for layer in LAYERS if layer in layers],
        origin=clip_origin(result, clip_envelope(conn, result)),
        area_m2=region.area_m2,
        counts=_counts(result),
        objects_per_layer={layer: per_layer[layer] for layer in LAYERS if per_layer.get(layer)},
        bbox_4326=_bbox_4326(region),
        gmlids=top_level_gmlids(conn, result),
    )
    clip_store.save(session)
    return session


def _glb_manifest(request: Request, session: ClipSession) -> dict[str, Any]:
    return {
        **clip_store.manifest_base(session),
        "crs": f"EPSG:{session.srid}",
        "origin": session.origin,
        "axes": GLB_AXES,
        "glb": [
            {"layer": layer, "objects": count, "url": public_url(request, "get_clip_glb", clip_id=session.id, layer=layer)}
            for layer, count in session.objects_per_layer.items()
        ],
        "web_map": public_url(request, "get_clip_webmap", clip_id=session.id),
    }


def _vis_layers(request: Request) -> dict[str, VisLayer]:
    return {layer.name: layer for layer in vis_catalogue(request) if layer.display_form == "collada"}


def _webmap(request: Request, session: ClipSession) -> dict[str, Any]:
    catalogue = _vis_layers(request)
    layers, shown = [], []
    for clip_layer_name, vis_name in clip_layer.webmap_layers():
        if clip_layer_name not in session.gmlids or vis_name not in catalogue:
            continue
        folder = clip_layer.VisFolder.of(catalogue[vis_name])
        master_url = public_url(request, "get_clip_webmap_master", clip_id=session.id, vis_layer=vis_name,
                                file_name=folder.master_file)
        layers.append(VisLayer(name=vis_name, display_form="collada", master_json_url=master_url,
                               file_extension=".kml", bbox_4326=None, tiles=None))
        shown.append({"vis_layer": vis_name, "clip_layer": clip_layer_name, "objects": len(session.gmlids[clip_layer_name]),
                      "exported": clip_layer.export_time(folder.relative(folder.master_file)), "master_json": master_url})
    if not layers:
        raise HTTPException(404, detail="None of the web-map layers covers the objects of this clip")
    min_lon, min_lat, max_lon, max_lat = session.bbox_4326
    centre_lat, centre_lon = (min_lat + max_lat) / 2, (min_lon + max_lon) / 2
    extent_m = max((max_lon - min_lon) * 111_320 * 0.707, (max_lat - min_lat) * 111_320)
    above_ground = max(250.0, 1.3 * extent_m)
    camera_lat = centre_lat - 1.43 * above_ground / 111_320  # the camera looks north, 35 degrees down
    # The viewer's height is above the ellipsoid and the models sit at their real heights (no terrain
    # in the web map), so the camera goes above the clip's lowest point, not above 0.
    height = session.origin[2] + above_ground
    url = viewer_url(get_settings().VIS_PUBLIC_BASE_URL, layers, public_url(request, "get_thematic"),
                     title="CityDB Gateway clip", camera=(round(camera_lat, 6), round(centre_lon, 6), round(height, 1)))
    return {
        **clip_store.manifest_base(session),
        "url": url,
        "layers_shown": shown,
        "glb_manifest": public_url(request, "get_clip_manifest", clip_id=session.id),
        "note": "The web map shows the Importer/Exporter tiles (last export) of the clip's objects. "
                "Relief, roads and water appear as whole exported objects, not cut at the polygon.",
    }


def _run(request: Request, output: ClipFormat, geometry: BaseGeometry, srid: int, layers_raw: str | None,
         cut: bool, ade: bool, open_map: bool = False) -> Response:
    engine: Engine = request.app.state.engine
    layers = parse_layers(layers_raw)
    if output in (ClipFormat.glb, ClipFormat.webmap):
        with engine.connect() as conn:
            region, _ = _region(conn, geometry, srid)
            session = _session(conn, region, layers, cut)
        if output is ClipFormat.glb:
            return JSONResponse(_glb_manifest(request, session))
        body = _webmap(request, session)
        return RedirectResponse(body["url"], status_code=307) if open_map else JSONResponse(body)
    with engine.connect() as conn:
        region, srs = _region(conn, geometry, srid)
        result = clip(conn, region, layers, cut)
        if result.object_count == 0:
            raise HTTPException(404, detail="The polygon holds no city object of the requested layers")
        envelope = clip_envelope(conn, result)
        media_type, extension = FILE_TYPES[output]
        headers = {
            "Content-Disposition": f'attachment; filename="citydb_clip.{extension}"',
            "X-Object-Count": str(result.object_count),
            "X-Building-Count": str(len(result.building_ids)),
        }
        if output is ClipFormat.geojson:
            return JSONResponse(build_geojson(conn, result, _summary(result, layers, cut)), media_type=media_type, headers=headers)
    writer = ade_writer(ade, result.building_ids)
    if output is ClipFormat.cityjson:
        extension_url = public_url(request, "get_cityjson_schema", file_name=EXTENSION_FILE)
        document = build_cityjson(engine, result, srs["srid"], envelope, writer, extension_url)
        return JSONResponse(document, media_type=media_type, headers=headers)
    chunks = iter_citygml(engine, result, srs["gml_srs_name"], envelope, writer)
    return StreamingResponse(chunks, media_type=media_type, headers=headers)


_DESCRIPTION = """
Everything inside the polygon: buildings (with windows and doors), terrain (TIN relief), roads
and their traffic areas, railways (tram and metro tracks), street trees, city furniture (street
lamps, transit stops, metro entrances), water bodies and generic objects (transit routes,
metro station halls).

How an object is taken:
- **Cut at the polygon edge** (`cut=true`, default): terrain triangles, road and rail surfaces,
  water surfaces, rail networks and transit routes. Cut pieces keep their exact height (the
  height of the original plane or segment) and carry `clipped: true`.
- **Whole, when its centre is inside**: buildings (centre of the envelope), trees, lamps, stops
  and other implicit objects (reference point). An object on the edge belongs to exactly one of
  two neighbouring polygons.
- With `cut=false`, everything that touches the polygon is returned whole.

Formats (`{format}` in the path):
- `geojson`: RFC 7946 FeatureCollection, longitude/latitude (EPSG:4326) + height in metres.
- `cityjson`: CityJSON 2.0, EPSG:32632, millimetre vertices; trees and lamps as geometry templates.
- `citygml`: CityGML 2.0, EPSG:32632, streamed; trees and lamps as implicit geometries.
- `glb`: a JSON manifest. It lists one GLB per layer (`/clip/glb/{clip_id}/{layer}.glb`), all in
  one local frame (glTF y-up, metres: x = east, y = up, z = south) around the manifest's
  `origin`, so the layers line up when loaded together (e.g. in three.js). Each GLB is built on
  first request and cached.
- `webmap`: a 3DCityDB web-map link that shows the clip's objects, taken from the
  Importer/Exporter tiles of the last export (relief, roads and water as whole objects).
  With `open=true` the answer is a redirect to the map.

`glb` and `webmap` store the clip under an id (the same request gives the same id); it is kept
for CLIP_KEEP_HOURS after its last use. The polygon may be at most CLIP_MAX_AREA_KM2 (1 km² by
default) and hold at most 2,000 buildings; a larger one returns 413.
"""


@router.get("/clip/{format}", summary="Clip the city model to a polygon (WKT in the URL)",
            response_class=Response, responses=_RESPONSES, description=_DESCRIPTION)
def clip_get(
    request: Request,
    format: ClipFormat = _FORMAT,  # noqa: A002 - the URL segment is called format
    polygon: str = Query(..., description="The polygon as WKT (POLYGON or MULTIPOLYGON) or as a GeoJSON geometry string",
                         examples=[EXAMPLE_POLYGON_WKT]),
    srid: int = _SRID,
    layers: str | None = _LAYERS,
    cut: bool = _CUT,
    ade: bool = _ADE,
    open: bool = _OPEN,  # noqa: A002
) -> Response:
    return _run(request, format, parse_polygon_text(polygon), srid, layers, cut, ade, open)


@router.post("/clip/{format}", summary="Clip the city model to a polygon (GeoJSON body)",
             response_class=Response, responses=_RESPONSES,
             description=_DESCRIPTION + "\nThe body is a GeoJSON Polygon or MultiPolygon, a Feature, or a "
             "FeatureCollection (its polygons are merged).")
def clip_post(
    request: Request,
    format: ClipFormat = _FORMAT,  # noqa: A002
    body: dict[str, Any] = Body(..., examples=[EXAMPLE_POLYGON_GEOJSON]),
    srid: int = _SRID,
    layers: str | None = _LAYERS,
    cut: bool = _CUT,
    ade: bool = _ADE,
) -> Response:
    return _run(request, format, parse_polygon_body(body), srid, layers, cut, ade)


@router.get("/clip/glb/{clip_id}", name="get_clip_manifest", summary="GLB manifest of a stored clip",
            responses=errors(404))
def get_clip_manifest(request: Request, clip_id: str = _CLIP_ID) -> dict[str, Any]:
    """The manifest `/clip/glb` returned: origin, axes and one GLB URL per layer."""
    return _glb_manifest(request, clip_store.load(clip_id))


@router.get("/clip/glb/{clip_id}/{layer}.glb", name="get_clip_glb", summary="One layer of a stored clip as GLB",
            response_class=FileResponse, responses={200: {"content": {"model/gltf-binary": {}}, "description": "GLB"}}
            | errors(404))
def get_clip_glb(
    request: Request,
    clip_id: str = _CLIP_ID,
    layer: str = Path(..., description=f"One of {', '.join(LAYERS)} (those listed in the manifest)", examples=["buildings"]),
) -> FileResponse:
    """The GLB of one layer, in the clip's local frame (`X-Origin`, `asset.extras.origin`).
    Every node is one city object, named with its gml:id; `extras` hold its class and attributes."""
    session = clip_store.load(clip_id)
    if not session.objects_per_layer.get(layer):
        raise HTTPException(404, detail=f"Layer {layer!r} is empty in this clip; layers: {list(session.objects_per_layer)}")
    path = clip_store.glb_path(session.id, layer)
    if not path.is_file():
        engine: Engine = request.app.state.engine
        region = Region(storage=shapely.from_wkt(session.polygon_wkt), srid=session.srid, area_m2=session.area_m2)
        with engine.connect() as conn:
            result = clip(conn, region, {layer}, session.cut)
            data = build_glb(conn, result, session.origin, {"clip_id": session.id, "layer": layer})
        clip_store.write_atomic(path, data)
    clip_store.touch(path)
    return FileResponse(path, media_type="model/gltf-binary", headers={
        "Content-Disposition": f'attachment; filename="{layer}.glb"',
        "X-Origin": ",".join(str(value) for value in session.origin),
        "X-CRS": f"EPSG:{session.srid}",
        "Cache-Control": "public, max-age=3600",
    })


@router.get("/clip/webmap/{clip_id}", name="get_clip_webmap", summary="Web-map link of a stored clip",
            responses=errors(404))
def get_clip_webmap(request: Request, clip_id: str = _CLIP_ID, open: bool = _OPEN) -> Response:  # noqa: A002
    """The 3DCityDB web-map link of a clip (the same answer as `/clip/webmap`)."""
    body = _webmap(request, clip_store.load(clip_id))
    return RedirectResponse(body["url"], status_code=307) if open else JSONResponse(body)


# -- the virtual web-map layer: MasterJSON, tiles and models, fetched by the 3D web client -------


def _vis_folder(request: Request, session: ClipSession, vis_layer: str) -> tuple[clip_layer.VisFolder, set[str]]:
    pairs = [clip_name for clip_name, vis_name in clip_layer.webmap_layers() if vis_name == vis_layer]
    layer = _vis_layers(request).get(vis_layer)
    if not pairs or layer is None:
        raise HTTPException(404, detail=f"No web-map layer {vis_layer!r}")
    keep = {gmlid for clip_name in pairs for gmlid in session.gmlids.get(clip_name, [])}
    return clip_layer.VisFolder.of(layer), keep


def _master_and_window(folder: clip_layer.VisFolder, session: ClipSession) -> tuple[dict[str, Any], clip_layer.Window]:
    raw = clip_layer.read_bytes(folder.relative(folder.master_file))
    if raw is None:
        raise HTTPException(404, detail="MasterJSON not found")
    master = json.loads(raw)
    window = clip_layer.grid_window(master, session.bbox_4326)
    if window is None:
        raise HTTPException(404, detail="The clip is outside this layer")
    return master, window


@router.get("/clip/webmap/{clip_id}/{vis_layer}/{file_name}", name="get_clip_webmap_master", include_in_schema=False)
def get_clip_webmap_master(request: Request, clip_id: str, vis_layer: str, file_name: str) -> JSONResponse:
    session = clip_store.load(clip_id)
    folder, _ = _vis_folder(request, session, vis_layer)
    if file_name != folder.master_file:
        raise HTTPException(404, detail="Not found")
    master, window = _master_and_window(folder, session)
    return JSONResponse(clip_layer.virtual_master(master, window), headers={"Cache-Control": "public, max-age=3600"})


@router.get("/clip/webmap/{clip_id}/{vis_layer}/Tiles/{row}/{col}/{rest:path}", include_in_schema=False)
def get_clip_webmap_tile(request: Request, clip_id: str, vis_layer: str, row: int, col: int, rest: str) -> Response:
    session = clip_store.load(clip_id)
    folder, keep = _vis_folder(request, session, vis_layer)
    master, window = _master_and_window(folder, session)
    original = clip_layer.original_tile(window, row, col)
    if original is None:
        raise HTTPException(404, detail="Tile outside the clip")
    tile_dir = folder.relative("Tiles", str(original[0]), str(original[1]))
    cache = {"Cache-Control": "public, max-age=3600"}
    if clip_layer.TILE_KML.match(rest):
        name = rest.replace(f"_Tile_{row}_{col}_", f"_Tile_{original[0]}_{original[1]}_")
        raw = clip_layer.read_bytes(f"{tile_dir}/{name}")
        if raw is None:
            raise HTTPException(404, detail="Tile not found")
        kml, _ = clip_layer.filter_placemarks(raw, keep)
        return Response(kml, media_type="application/vnd.google-earth.kml+xml", headers=cache)
    if not clip_layer.MODEL_FILE.match(rest):
        raise HTTPException(404, detail="Not found")
    local = clip_layer.local_path(f"{tile_dir}/{rest}")
    if local is not None:
        if not local.is_file():
            raise HTTPException(404, detail="Not found")
        return FileResponse(local, headers=cache)
    raw = clip_layer.read_bytes(f"{tile_dir}/{rest}")
    if raw is None:
        raise HTTPException(404, detail="Not found")
    media = "model/gltf-binary" if rest.endswith(".glb") else "application/octet-stream"
    return Response(raw, media_type=media, headers=cache)
