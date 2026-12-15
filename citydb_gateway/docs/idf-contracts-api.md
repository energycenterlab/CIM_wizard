# EnergyPlus IDF contracts API

A web API that gives the EnergyPlus IDF converter (`citygml2idf`) one JSON contract per building of
Torino. The data come from the Torino city model (3DCityDB, about 52,000 buildings, with the
Energy ADE), read live from the database on 130.192.238.11.

The converter is in energycenterlab/Buildings_Models_Plugins, `project_EnergyPlus_IDF`. Its
`INPUT_GUIDE.md` says what it reads from a CityGML 2.0 + Energy ADE 3.0 file. Inside, it turns the
file into a **middle layer** and writes the IDF from that. This API builds the same middle layer
straight from the database. Each contract is exactly a `middle_layer_<building id>.json` of the
converter, and its writer (`write/writer.py`) turns it into the IDF as it is.

- Server: http://130.192.238.11:8012
- Interactive docs (try the calls in the browser): http://130.192.238.11:8012/docs
- No login. The API only reads the data and never changes it.


## 1. The endpoints

| Call | What it gives |
| --- | --- |
| `GET /api/v1/idf/contracts/{building id}` | the contract of one building |
| `GET /api/v1/idf/contracts` | a page of contracts for a selection (a city model, an area, ids, a use) |
| `POST /api/v1/idf/contracts` | a page of contracts for a list of building ids sent in the body |

Two options work on all three. They are the converter's own options.

| Parameter | Meaning | Default |
| --- | --- | --- |
| `mode` | `fast`: every face between two zones is Adiabatic. `detailed` (the converter's `--detailed-interior`): a face between zones that has a partner in the other zone becomes a `Surface` pair, so heat crosses it | `fast` |
| `neighbours` | a distance R in metres (the converter's `--neighbours R`). Each contract also gets `shading`: the outside faces of every building of the database within R, measured edge to edge between footprint boxes | none |

`neighbours` is at most 100 m. A larger value returns 422.


## 2. One building

```
GET http://130.192.238.11:8012/api/v1/idf/contracts/b_83
GET http://130.192.238.11:8012/api/v1/idf/contracts/b_6586?mode=detailed&neighbours=30
```

The answer is the contract itself, ready to save as `middle_layer_b_83.json`.

| Status | Meaning |
| --- | --- |
| 200 | the contract |
| 404 | no building with this id |
| 422 | the building gets no IDF; `detail` gives the reason (for example, a building whose zones have no thermal boundary) |


## 3. Many buildings, in pages

### 3.1 Choosing the buildings with GET

```
GET http://130.192.238.11:8012/api/v1/idf/contracts?citymodel=torino_dt_v2.5&limit=20&offset=0
```

All the parameters are optional and combine with AND. With none of them, you get the whole city.

| Parameter | Meaning | Example |
| --- | --- | --- |
| `citymodel` | a city model stored in 3DCityDB (`/api/v1/meta` lists them) | `torino_dt_v2.5` (all 52,003 buildings) |
| `bbox` | an area: `minLon,minLat,maxLon,maxLat` in degrees (EPSG:4326) | `7.7356,45.0474,7.7386,45.0504` |
| `gmlid` | a building id. Repeat it, or separate with commas, for several buildings | `?gmlid=b_83&gmlid=b_0` |
| `function` | the exact building use | `residential building` |

### 3.2 A list of buildings with POST

```
POST http://130.192.238.11:8012/api/v1/idf/contracts?limit=20&mode=fast
Content-Type: application/json

{"buildings": ["b_83", "b_0", "b_6586"], "citymodel": "torino_dt_v2.5"}
```

- `buildings`: up to 10,000 building ids.
- `citymodel` is optional. With it, only buildings of that city model count as found, and with
  `neighbours` only its buildings cast shadow.
- Ids that are not buildings are listed in `not_found`.
- To get the next page, POST the same body to the `next` URL.

### 3.3 Pagination

| Parameter | Meaning | Default |
| --- | --- | --- |
| `limit` | how many buildings in one page | 20 |
| `offset` | how many buildings to skip | 0 |

- The largest page is **200** buildings. A larger `limit` returns 422.
- The server administrator can change the default and the maximum (`IDF_PAGE_SIZE_DEFAULT`,
  `IDF_PAGE_SIZE_MAX`). The values in force are in every answer, under `pagination`.
- Buildings always come in the same order, so `offset` pages through them without gaps or repeats.
- To read all the buildings, follow `next` until it is `null`.

### 3.4 The answer

```json
{
  "citymodel": "torino_dt_v2.5",
  "mode": "fast",
  "neighbours": null,
  "numberMatched": 52003,
  "numberReturned": 20,
  "limit": 20,
  "offset": 0,
  "pagination": {"default_limit": 20, "max_limit": 200},
  "next": "http://130.192.238.11:8012/api/v1/idf/contracts?citymodel=torino_dt_v2.5&limit=20&offset=20",
  "prev": null,
  "contracts": [ { ...one complete middle_layer JSON... }, ... ],
  "warnings": { "b_21": ["...", "..."] },
  "refused": [ {"building": "bldg_a7cc5b1b-...", "reasons": ["no readable surface (surface_path=none)"]} ]
}
```

| Key | Meaning |
| --- | --- |
| `numberMatched` | how many buildings match the selection, in total |
| `numberReturned` | how many buildings this page covers |
| `contracts` | the contracts of this page; each one is a complete `middle_layer_<building id>.json` |
| `warnings` | for each building, the converter's warnings (what its `warnings.txt` would say), each once, with `(N times)` when repeated |
| `refused` | buildings that get no IDF, with the reason. No contract is given for them |
| `requested`, `not_found` | only when ids are given: how many, and the ids that are not buildings |

`len(contracts) + len(refused) = numberReturned`.

### 3.5 Size and time

45 to 70 KB per building; most of it is the `provenance` text. Measured on a local run against
the server's database:

| Request | Page size | Time |
| --- | --- | --- |
| `limit=20` (default) | 0.9 MB | about 1 s |
| `limit=200` (maximum) | 14 MB | about 5 s |
| `limit=20&neighbours=30` | 3.5 MB | about 4 s |

The whole city is about 3.5 GB, which is 261 pages of 200.


## 4. What a contract holds

The converter's middle layer, one building. An excerpt of `b_83` (one of its 10 surfaces; numbers and
`provenance` notes shortened):

```json
{
  "crs": {"srsName": "urn:ogc:def:crs:EPSG::32632", "epsg": 32632, "units": "metre"},
  "buildings": [{
    "id": "b_83",
    "zones": [{"name": "b_83_zone_0", "provenance": {"infiltration_ach": {"status": "absent", "note": "..."}}}],
    "surfaces": [{
      "source_id": "b_83_wall_700_l0_b_83_zone_0_tz",
      "type_name": "WallSurface", "role": "wall",
      "surface_type": "Wall", "boundary": "Outdoors",
      "points": [[400553.8345, 4989158.8128, 0.0], [400544.9714, 4989156.1732, 0.0],
                 [400544.9714, 4989156.1732, 3.78], [400553.8345, 4989158.8128, 3.78]],
      "area": 34.957,
      "construction": "RES_SINGLE_-1930_E_PIE_wall",
      "zone": "b_83_zone_0", "boundary_object": "", "is_adiabatic": false, "adjacent_ids": [],
      "windows": [{"source_id": "b_83_wall_700_l0_b_83_zone_0_tz_win", "points": [[...]], "area": 6.991,
                   "source": "wwr", "construction": "DEFAULT_WINDOW", "wwr": 0.2}],
      "construction_context_ids": ["b_83_wall_700_l0_b_83_zone_0_tz", "b_83_zone_0", "b_83"],
      "provenance": {"points": "3DCityDB surface_geometry (EPSG:32632, metres) -> stored winding kept -> lowered by the ground height 502.61 m", "...": "..."}
    }],
    "lod": 2, "surface_path": "energy_ade_boundaries", "ground_height": 502.61,
    "provenance": {}
  }],
  "constructions": {
    "RES_SINGLE_-1930_E_PIE_wall": {"name": "RES_SINGLE_-1930_E_PIE_wall", "layers": ["RES_SINGLE_-1930_E_PIE_wall"],
                                    "source": "citygml_uvalue", "source_context_id": "b_83_gable_end_2_b_83_zone_0_tz"},
    "DEFAULT_CONSTRUCTION": {"name": "DEFAULT_CONSTRUCTION", "layers": ["DEFAULT_OPAQUE"], "source": "default"}
  },
  "materials": {
    "RES_SINGLE_-1930_E_PIE_wall": {"name": "RES_SINGLE_-1930_E_PIE_wall", "eplus": "Material:NoMass",
                                    "roughness": "MediumRough", "thermal_resistance": 0.9259},
    "DEFAULT_OPAQUE": {"name": "DEFAULT_OPAQUE", "eplus": "Material", "roughness": "MediumRough",
                       "thickness": 0.1, "conductivity": 1.0, "density": 1000.0, "specific_heat": 900.0}
  },
  "window_constructions": {"DEFAULT_WINDOW": {"name": "DEFAULT_WINDOW", "u_factor": 2.8, "shgc": 0.7}}
}
```

As in the converter, a field with no value is left out (for example `infiltration_ach`, `piece_name`,
`shading` without `neighbours`). Every object has `provenance`: one readable line per value, and
for each value that could be a default, a status: `ok` (from the database), `absent` (not there:
the converter's default) or `invalid` (unusable: the default and a warning). The writer ignores it.

Where each value comes from (the rules of `INPUT_GUIDE.md`, Part A and C):

| Contract value | Source in the database |
| --- | --- |
| building `id` | the building's gml:id |
| `lod` | 3 or 2: a hull flag on a zone, else the highest LoD every thermal boundary has; 1: the building's LoD1 solid. Torino: 2 |
| `surface_path` | `energy_ade_boundaries` (each zone's thermal boundaries), `citygml_building_shell` (a zone with `coincidesWithLod2Hull`/`Lod3Hull`), `raw_solid_fallback` (LoD1) |
| zone `name` | each ThermalZone's gml:id (`ng3_building_partition`) |
| `infiltration_ach` | the zone's `infiltrationRate`, in 1/h. Empty in Torino, so no infiltration object |
| surfaces | one per polygon of each thermal boundary (`<id>_part<n>` when a boundary has several polygons) |
| `surface_type`, `boundary` | the surface class (Wall, Roof, Ground, Floor ...; table "Surface types" of the guide), then the zones: `is_adiabatic` → Adiabatic, a face between zones → Adiabatic (`fast`) or a `Surface` pair (`detailed`) |
| `points` | the corners in metres, EPSG:32632 (east, north), counter-clockwise seen from outside, **lowered** so the building's lowest point is z = 0. `ground_height` keeps the drop |
| `construction` | the surface's own construction, else its zone's, else the building's. Layers become `Material` / `Material:AirGap`; a construction with only a U-value becomes one `Material:NoMass` with R = 1/U; none: `DEFAULT_CONSTRUCTION` |
| `windows` | LoD2: one window per outside wall or roof with an opening ratio, the surface shrunk about its centre to ratio × area (at most 0.95). LoD3: the `bldg:Window` polygons of the surface, with their own glazing |
| `window_constructions` | the glazing of LoD3 windows (U-value, g-value or solar transmittance, visible transmittance); every LoD2 window uses `DEFAULT_WINDOW` (U 2.8, SHGC 0.7) |
| `shading` | with `neighbours`: the outside (`Outdoors`) faces of the buildings within R, moved to this building's ground; the part below it is cut off |


## 5. Where this API differs from running the converter on an export

Exported as CityGML (`/api/v1/export/citygml`) and run through the converter, the buildings give
the same middle layer, value for value (checked on single-zone, two-zone, `detailed` and
`neighbours=30` buildings). There are two exceptions. Both are cases where the converter would
write a wrong IDF or none.

1. **The slab between two stacked zones.** The guide says each zone's copy of the slab must point
   out of its zone (A4 "Winding", A7). Torino stores both copies pointing up. The converter trusts
   the winding, so the upper zone would get two ceilings and no floor. Here the copy that points
   into its zone is turned round. Then the lower zone has a `Ceiling` and the upper zone has a
   `Floor`, and with `detailed` the two copies pair as `Surface`. That is about 8% of the buildings
   (the ones with two zones). Each case is listed in `warnings`: *"stored winding points into zone
   …; re-wound to point out of it"*.
2. **Convex pieces.** EnergyPlus casts shadow only with convex faces, so the converter cuts every
   dented outside face into convex pieces. On about 12% of Torino buildings, the converter's cut
   never finishes. These are flat roofs with 20 to 30 corners, some of them almost on a straight
   line, and the converter hangs on them. In other cases the cut leaves slivers of zero area,
   which EnergyPlus refuses. Here the converter's cut is used when it finishes cleanly. When it
   does not, the face is triangulated with its own corners, and the triangles are merged back
   while the result stays convex. The pieces cover the face exactly. The warning reads *"… cut
   into N convex pieces by triangulation instead"*.


## 6. Gaps in the data

These come from the database, not from the API. The converter fills them with its defaults.

- **Ground floors have no construction.** They get `DEFAULT_CONSTRUCTION`: one layer of 0.10 m,
  1.0 W/(m·K), 1000 kg/m³, 900 J/(kg·K). The converter gives no warning when a surface has no
  construction at all.
- **Walls and roofs have a U-value, not layers.** Each becomes one `Material:NoMass` (R = 1/U):
  the walls have no thermal mass in EnergyPlus.
- **No infiltration** (`infiltrationRate` is empty), so the zones float with no air leak.
- **Windows use the default glass** (U 2.8, SHGC 0.7), because LoD2 windows come from the
  opening ratio. The database's LoD3 window objects hang on the LoD2 shell, not on the thermal
  boundaries, so a LoD2 building does not use them (`INPUT_GUIDE.md` C3).
- **The building with 41 zones** (`bldg_a7cc5b1b-…`, the IFC Energy Center) has zones without
  thermal boundaries. It is in `refused`, and it casts no shadow on its neighbours.


## 7. From a contract to the IDF (the converter's writer)

```python
import json, requests
from citygml2idf.model.model import (Building, Construction, Material, ShadingFace, Surface, Window,
                                     WindowConstruction, Zone)
from citygml2idf.write import writer

doc = requests.get("http://130.192.238.11:8012/api/v1/idf/contracts/b_83", timeout=60).json()
b = doc["buildings"][0]
building = Building(
    id=b["id"], lod=b.get("lod"), surface_path=b["surface_path"], ground_height=b.get("ground_height"),
    provenance=b["provenance"], zones=[Zone(**z) for z in b["zones"]],
    surfaces=[Surface(**{**s, "windows": [Window(**w) for w in s["windows"]]}) for s in b["surfaces"]],
    shading=[ShadingFace(**f) for f in b["shading"]] if "shading" in b else None)
writer.build_idf(building,
                 {k: Construction(**v) for k, v in doc["constructions"].items()},
                 {k: Material(**v) for k, v in doc["materials"].items()},
                 {k: WindowConstruction(**v) for k, v in doc["window_constructions"].items()},
                 out_dir="idf")                                  # writes idf/b_83.idf
```

Then run EnergyPlus as the converter does: `python -m citygml2idf.tools.energyplus idf/b_83.idf --weather <file.epw>`.


## 8. Download everything into one folder (Python)

```python
import json, pathlib, requests

url = "http://130.192.238.11:8012/api/v1/idf/contracts?citymodel=torino_dt_v2.5&limit=200"
folder = pathlib.Path("middle_layer"); folder.mkdir(exist_ok=True)
refused, warnings = [], {}

while url:
    page = requests.get(url, timeout=300).json()
    for contract in page["contracts"]:
        building_id = contract["buildings"][0]["id"]
        (folder / f"middle_layer_{building_id}.json").write_text(json.dumps(contract), encoding="utf-8")
    refused += page["refused"]
    warnings.update(page["warnings"])
    print(page["offset"] + page["numberReturned"], "/", page["numberMatched"])
    url = page["next"]

(folder / "_refused.json").write_text(json.dumps(refused, indent=1), encoding="utf-8")
(folder / "_warnings.json").write_text(json.dumps(warnings, indent=1), encoding="utf-8")
```

With curl, one building:

```
curl -o middle_layer_b_83.json http://130.192.238.11:8012/api/v1/idf/contracts/b_83
```
