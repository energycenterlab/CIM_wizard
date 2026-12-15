CityDB Gateway: polygon clip and EuReCa contracts
=================================================

A web API over the Torino city model (3DCityDB, about 52,000 buildings, plus terrain, roads,
tram and metro lines, 105,000 street trees, 51,000 street lamps, transit stops and routes,
the river). It only reads data. No login is needed.

Server:            http://130.192.238.11:8012
Try it in a browser: http://130.192.238.11:8012/docs
Postman:           https://www.postman.com/workspace/a03f1f90-2ef3-46da-8f54-e78d040030c3
                   (collection "CityDB Gateway API", environment "CityDB Gateway - server")


PART 1. CLIP THE CITY TO A POLYGON
----------------------------------

You send a polygon. You get everything inside it, in the format you name in the URL.

1.1 The two ways to call it

  GET  /api/v1/clip/{format}?polygon=<WKT>
  POST /api/v1/clip/{format}            (the polygon as GeoJSON in the body)

{format} is one of:

  geojson    one file: GeoJSON FeatureCollection, longitude/latitude (EPSG:4326) + height in metres
  cityjson   one file: CityJSON 2.0, EPSG:32632 (UTM 32N metres), vertices in millimetres
  citygml    one file: CityGML 2.0, EPSG:32632, streamed, valid against the CityGML 2.0 schemas
  glb        a small JSON manifest with ONE GLB PER LAYER (buildings, relief, roads, ...), all in
             the same local frame, for three.js and other 3D engines. See 1.6 and 1.8
  webmap     a link that opens the area in the 3DCityDB web map. See 1.7

Example, GET (copy into a browser):

  http://130.192.238.11:8012/api/v1/clip/geojson?polygon=POLYGON((7.697 45.0635, 7.6992 45.0635, 7.6992 45.0651, 7.697 45.0651, 7.697 45.0635))

Example, POST with curl:

  curl -X POST "http://130.192.238.11:8012/api/v1/clip/citygml" \
       -H "Content-Type: application/json" \
       -d '{"type":"Polygon","coordinates":[[[7.697,45.0635],[7.6992,45.0635],[7.6992,45.0651],[7.697,45.0651],[7.697,45.0635]]]}' \
       -o clip.gml

The POST body may be a GeoJSON Polygon or MultiPolygon, a Feature, or a FeatureCollection
(its polygons are merged into one).

1.2 Parameters (query string, for GET and POST)

  polygon  (GET only, required) WKT POLYGON or MULTIPOLYGON, or a GeoJSON geometry as text.
           Longitude first, then latitude.
  srid     4326 (default: longitude/latitude in degrees) or 32632 (UTM 32N metres)
  layers   which layers to include, comma-separated. Default: all of them:
             buildings   buildings, with walls, roofs, grounds, windows and doors
             relief      the terrain (TIN, 20 m grid)
             roads       roads and their traffic-area surfaces
             railways    tram and metro tracks: centre lines and surfaces
             vegetation  street trees
             furniture   street lamps, transit stops, metro entrances
             water       the rivers (water surfaces)
             generic     transit routes (3D lines) and metro station halls
           Example: layers=buildings,relief,roads
  cut      true (default): surfaces and lines are cut at the polygon edge.
           false: every object that touches the polygon is returned whole.
  ade      false (default). true adds the Energy ADE data of the buildings
           (thermal zones, constructions); citygml and cityjson only.
  open     webmap only: true answers with a redirect to the map (for a browser) instead of JSON.

1.3 What is cut and what is kept whole

  Cut at the polygon edge:  terrain triangles, road and rail surfaces, water surfaces,
                            rail centre lines, transit routes.
                            A cut piece keeps the exact height of the original surface or line,
                            and is marked "clipped": true.
  Kept whole:               buildings (when the centre of the building is inside),
                            trees, lamps, stops, metro entrances (when their position is inside).

So an object on the border belongs to exactly one of two neighbouring polygons. Tiling an area
into polygons gives every building and tree once.

1.4 Limits and errors

  - The polygon may cover at most 1 km² (a server setting) and hold at most 2,000 buildings.
    Larger: status 413. Split the area into several polygons.
  - Response headers of the one-file formats: X-Object-Count (all objects), X-Building-Count.

  Status  When
  200     the file, the manifest or the link
  400     a malformed polygon, swapped latitude/longitude, a polygon outside Torino's
          zone, an unknown layer
  404     nothing of the requested layers inside the polygon; an unknown or expired clip id
  413     the polygon is too large
  422     an unknown format in the URL, or a wrong parameter type

  Errors are JSON: {"detail": "<the reason>"}

1.5 Sizes and times (measured on the server)

  Polygon                                   geojson  cityjson  citygml  all GLBs  time
  0.03 km², by the Po (the example above)   0.3 MB   0.1 MB    0.7 MB   0.2 MB    under 1 s
  0.2 km², centre + river, 199 buildings    5.6 MB   1.9 MB    10 MB    2.9 MB    3 to 6 s
  1 km², dense centre, 1,110 buildings      32 MB    12 MB     68 MB    18 MB     12 to 22 s

  For glb the time is spread: the manifest takes 0.5 to 4 s, then each layer GLB is built on its
  first request (for 1 km²: buildings 15 MB in about 18 s, every other layer under 1.5 s) and is
  then served from the cache at once.

1.6 What each format holds

geojson
  - One Feature per city object. "properties" hold id (the gml:id), object_class (Building,
    TINRelief, TrafficArea, ...), layer, lineage, lod, parent (e.g. the road of a traffic area),
    clipped, and the object's own attributes (class, function, species, height, ...).
  - The geometry types are:
      buildings        MultiPolygon Z of the walls, roofs and grounds
      windows, doors   separate features (object_class Window or Door, parent = the building)
      terrain, road surfaces, water   MultiPolygon Z
      rail lines, transit routes      MultiLineString Z
      trees, lamps, stops   the 3D model placed in the world (MultiPolygon Z), plus "reference_point"
      Road, ReliefFeature, WaterBody  geometry null; their surfaces are separate child features
  - The root has "clip": the polygon area, the layers, and the count of each class.

cityjson
  - Standard CityJSON 2.0 types: Building, TINRelief, Road, Railway, SolitaryVegetationObject,
    CityFurniture, WaterBody, GenericCityObject.
  - Traffic areas are semantic surfaces of their Road or Railway (type TrafficArea, with id,
    function, surfaceMaterial).
  - Trees and lamps use "geometry-templates": one model each, placed by a point and a 4x4 matrix.

citygml
  - CityGML 2.0 modules: bldg, dem (TINRelief), tran (Road, Railway, TrafficArea), veg, frn,
    wtr, gen.
  - Trees and lamps are ImplicitGeometry: the model is written once, then referenced by xlink.

glb (the manifest)
  {
    "clip_id": "9f715e60f9a564259920",
    "polygon_area_m2": 30792.8, "cut": true, "layers": [...], "counts": {...},
    "crs": "EPSG:32632",
    "origin": [397505.203, 4990917.752, 212.0],      easting, northing, height of the local frame
    "axes": "glTF y-up, metres from origin: x = east, y = up, z = south ...",
    "glb": [
      {"layer": "buildings", "objects": 9,  "url": ".../api/v1/clip/glb/9f715e60f9a564259920/buildings.glb"},
      {"layer": "relief",    "objects": 5,  "url": ".../relief.glb"},
      ...                                    (only the layers that hold objects)
    ],
    "web_map": ".../api/v1/clip/webmap/9f715e60f9a564259920"
  }
  - Every GLB of a clip uses the SAME origin, so the layers line up when loaded together.
    Real coordinates: easting = origin[0] + x, northing = origin[1] - z, height = origin[2] + y.
  - Each GLB: one node per city object, named with its gml:id; node "extras" (userData in
    three.js) hold object_class, layer and the attributes. Trees and lamps share one mesh per
    model. Flat colours per class: roofs red, walls white, terrain green, roads grey, water blue.
    Rail lines and transit routes are LINES.
  - The same area asked again gives the same clip_id and reuses the GLBs already built.
  - A clip is kept 7 days after its last use (a server setting). After that its URLs answer
    404: ask /clip/glb again.
  - GET /api/v1/clip/glb/{clip_id} gives the manifest again.

1.7 Web-map link (webmap)

  GET /api/v1/clip/webmap?polygon=<WKT>            (or POST with the GeoJSON body)
  GET /api/v1/clip/webmap?polygon=<WKT>&open=true  (a browser goes straight to the map)

  The answer:
  {
    "clip_id": "...",
    "url": "http://130.192.238.11:28000/3dwebclient/index.html?...",   open this in a browser
    "layers_shown": [{"vis_layer": "torino_v2.5", "clip_layer": "buildings", "objects": 9,
                      "exported": "2026-11-26T15:26:16+00:00", ...}, ...],
    "glb_manifest": ".../api/v1/clip/glb/<clip_id>",
    "note": "..."
  }

  - The map shows only the clip's objects, taken from the 3D web map's own tiles (made by the
    3DCityDB Importer/Exporter): buildings, windows, trees, relief, roads and water. Clicking
    an object shows its attributes.
  - The tiles are the last export ("exported" gives its date), not the live database.
  - Relief, roads and water appear as whole exported pieces: they are not cut at the polygon.
    Tram and metro tracks, lamps, stops and transit routes are not in the map's tiles.
  - The same clip_id as glb for the same request.

1.8 three.js

  import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

  const api = 'http://130.192.238.11:8012/api/v1';
  const polygon = {type: 'Polygon', coordinates: [[[7.697, 45.0635], [7.6992, 45.0635],
                   [7.6992, 45.0651], [7.697, 45.0651], [7.697, 45.0635]]]};

  const manifest = await (await fetch(`${api}/clip/glb`, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(polygon),
  })).json();

  const loader = new GLTFLoader();
  for (const entry of manifest.glb) {          // load the layers in parallel if you prefer
    const gltf = await loader.loadAsync(entry.url);
    gltf.scene.name = entry.layer;             // one group per layer: toggle with .visible
    scene.add(gltf.scene);
  }

  - Picking: raycast, then walk up the hit object's parents to the first one with userData.id
    (the gml:id); its userData has object_class, layer and the attributes.
  - y is the height above origin[2], the lowest point of the clip, so the scene starts near y = 0.
  - CORS is open: the API can be called from any web page.

1.9 Not included

  Appearances (textures, colours) from the database, time series (Dynamizers), groups
  (transit-line groups) and the Energy ADE libraries.


PART 2. EURECA CONTRACTS
------------------------

One JSON "contract" per building, as the EuReCa simulator (Path B) reads it, following
"EuReCa contract in JSON.md" (energycenterlab/Buildings_Models_Plugins, project_EuReCa).
Each contract can be saved as <building id>.eureca.json and given to the simulator as it is.

2.1 The calls

  GET  /api/v1/eureca/contracts?citymodel=torino_dt_v2.5   every building of a city model, in pages
  POST /api/v1/eureca/contracts                            the buildings of a list (JSON body), in pages
  GET  /api/v1/eureca/contracts/{building id}              one contract, e.g. /api/v1/eureca/contracts/b_83

  The city models are listed in GET /api/v1/meta ("citymodels"). Today there is one:
  torino_dt_v2.5, with all 52,003 buildings of Torino.

2.2 A whole city model (GET)

  citymodel the city model's name (gml:id), e.g. torino_dt_v2.5. Unknown name: 404
  bbox      optional: minLon,minLat,maxLon,maxLat, e.g. 7.7356,45.0474,7.7386,45.0504
  gmlid     optional: building ids, comma-separated or repeated: ?gmlid=b_83,b_0
  function  optional: residential building | office building | building for education and research

  All are combined with AND. With none of them you get every building of the database.

  Example:
    http://130.192.238.11:8012/api/v1/eureca/contracts?citymodel=torino_dt_v2.5&limit=50

2.3 A list of buildings (POST)

  POST /api/v1/eureca/contracts
  Content-Type: application/json

  {
    "buildings": ["b_83", "b_0", "b_1"],      the building ids (gml:id), at most 10,000
    "citymodel": "torino_dt_v2.5"             optional: only buildings of this city model count
  }

  curl -X POST "http://130.192.238.11:8012/api/v1/eureca/contracts?limit=500" \
       -H "Content-Type: application/json" \
       -d '{"buildings": ["b_83", "b_0", "b_1"]}'

  - The answer is the same page as for GET (2.5), plus:
      "requested": 3            how many different ids you sent
      "not_found": ["b_999"]    ids that are not buildings (or not in the city model you gave)
  - An id sent twice counts once. Contracts come in database order, not in your order.
  - More than one page: POST the same body to the "next" URL.
  - An empty list: 422. More than 10,000 ids: 422. Unknown city model: 404.

2.4 Pages

  limit   buildings per page (query string). Default 50, at most 500 (both set on the server).
          Above: 422
  offset  buildings to skip. Default 0

  Follow "next" until it is null to read everything. The order never changes.

2.5 The page

  {
    "citymodel": "torino_dt_v2.5",
    "numberMatched": 52003,      buildings in the selection
    "numberReturned": 50,        buildings in this page
    "limit": 50, "offset": 0,
    "pagination": {"default_limit": 50, "max_limit": 500},
    "next": "http://130.192.238.11:8012/api/v1/eureca/contracts?citymodel=torino_dt_v2.5&limit=50&offset=50",
    "prev": null,
    "requested": ..., "not_found": [...],      only when you give building ids
    "contracts": [ ...complete contracts... ],
    "warnings": {"b_83": ["..."]},     values missing in the database that EuReCa fills by itself
    "refused": [{"building": "...", "reasons": ["..."]}]   buildings with no contract
  }

  contracts + refused = numberReturned.

  One building (GET /api/v1/eureca/contracts/b_83) answers with the contract itself.
  Status: 200, 404 (unknown id), 422 (the building cannot be described; "detail" says why).

2.6 What a contract holds

  site           latitude, longitude: the centre of the city, the same for every building
                 (so all buildings share one weather year)
  building       id; construction_weight (null today, EuReCa then uses "Medium")
  zones          one per thermal zone: net_floor_area (ground area x storeys), volume (from the
                 3D solid), number_of_units
  surfaces       Roof, ExtWall, GroundFloor with "vertices" in metres (EPSG:32632: east, north,
                 height; counter-clockwise seen from outside). A wall shared with the next
                 building is an IntWall with "area".
                 wwr = window-to-wall ratio. "window" = U 2.8, g 0.7 (defaults; no glass data)
                 construction = U-value by building type and age (e.g. 0.67 for 1971-1980
                 apartment blocks)
  plant          not written: there are no heating or cooling systems in the database, so the
                 run's plant is used

  A short example (one zone, two of its surfaces):

  {
    "source_file": "citydb_gateway",
    "site": {"latitude": 45.073575, "longitude": 7.675631},
    "building": {"id": "b_83", "construction_weight": null},
    "zones": [{
      "id": "b_83_zone_0", "net_floor_area": 63.9373, "volume": 328.2485, "number_of_units": 1,
      "surfaces": [
        {"name": "b_83_wall_700_l0_b_83_zone_0_tz", "type": "ExtWall", "wwr": 0.2,
         "window": {"u_value": 2.8, "solar_heat_gain_coef": 0.7},
         "construction": {"layers": [], "u_value": 1.08},
         "vertices": [[400553.8345, 4989158.8128, 502.61], [400544.9714, 4989156.1732, 502.61],
                      [400544.9714, 4989156.1732, 506.39], [400553.8345, 4989158.8128, 506.39]]},
        {"name": "b_83_wall_704_l0_b_83_zone_0_tz", "type": "IntWall", "wwr": null,
         "area": 28.9123, "construction": {"layers": [], "u_value": 1.08}}
      ]
    }]
  }

2.7 Known gaps (also listed per building in "warnings")

  - Ground floors have no U-value. EuReCa uses 1.0 W/(m²K).
  - construction_weight is unknown everywhere. EuReCa uses "Medium".
  - Buildings without a shared wall have no internal surface: run them with the 1C model.

2.8 Sizes

  About 13 KB per building. A page of 50 is about 650 KB (1 s), and a page of 500 about 7 MB
  (6 s). The whole city is about 700 MB.

2.9 Download into a folder (Python)

  import json, pathlib, requests
  api = "http://130.192.238.11:8012/api/v1/eureca/contracts"
  folder = pathlib.Path("contracts"); folder.mkdir(exist_ok=True)

  def save(page):
      for contract in page["contracts"]:
          (folder / f"{contract['building']['id']}.eureca.json").write_text(json.dumps(contract), encoding="utf-8")

  # a whole city model
  url = api + "?citymodel=torino_dt_v2.5&limit=500"
  while url:
      page = requests.get(url, timeout=120).json(); save(page); url = page["next"]

  # a list of buildings
  body = {"buildings": ["b_83", "b_0", "b_1"]}
  url = api + "?limit=500"
  while url:
      page = requests.post(url, json=body, timeout=120).json(); save(page); url = page["next"]
      print("not found:", page["not_found"])
