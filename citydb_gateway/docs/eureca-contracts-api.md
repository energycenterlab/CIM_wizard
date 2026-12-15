# EuReCa contracts API

A web API that gives the EuReCa simulator one JSON contract per building of Torino. The data come from the Torino city model (3DCityDB, about 52,000 buildings, with the Energy ADE).

The contract follows "EuReCa contract in JSON.md"
(https://github.com/energycenterlab/Buildings_Models_Plugins/blob/main/project_EuReCa/EuReCa_CityGML/EuReCa%20contract%20in%20JSON.md).
Each contract can be saved as `<building id>.eureca.json` and given to Path B as it is.

- Server: http://130.192.238.11:8012
- Interactive docs (try the calls in the browser): http://130.192.238.11:8012/docs
- No login. The API only reads the data and never changes it.


## 1. The two endpoints

| Call | What it gives |
| --- | --- |
| `GET /api/v1/eureca/contracts` | a page of contracts, for many buildings |
| `GET /api/v1/eureca/contracts/{building id}` | the contract of one building |


## 2. One building

```
GET http://130.192.238.11:8012/api/v1/eureca/contracts/b_83
```

The answer is the contract itself, ready to save as `b_83.eureca.json`.

| Status | Meaning |
| --- | --- |
| 200 | the contract |
| 404 | no building with this id |
| 422 | the building cannot be described correctly; `detail` gives the reason |


## 3. Many buildings, in pages

```
GET http://130.192.238.11:8012/api/v1/eureca/contracts?bbox=7.7356,45.0474,7.7386,45.0504&limit=50&offset=0
```

### 3.1 Choosing the buildings

All the parameters are optional and combine with AND. With none of them, you get the whole city.

| Parameter | Meaning | Example |
| --- | --- | --- |
| `bbox` | an area: `minLon,minLat,maxLon,maxLat` in degrees (EPSG:4326) | `7.7356,45.0474,7.7386,45.0504` |
| `gmlid` | a building id. Repeat it for several buildings | `?gmlid=b_83&gmlid=b_0` |
| `function` | the exact building use | `residential building`, `office building`, `building for education and research` |

### 3.2 Pagination

| Parameter | Meaning | Default |
| --- | --- | --- |
| `limit` | how many buildings in one page | 50 |
| `offset` | how many buildings to skip | 0 |

- The largest page is **500** buildings. A larger `limit` returns status 422.
- The server administrator can change the default and the maximum. The values in force are in every answer, under `pagination`.
- Buildings always come in the same order, so `offset` pages through them without gaps or repeats.
- To read all the buildings, follow `next` until it is `null`.

### 3.3 The answer

```json
{
  "numberMatched": 52003,
  "numberReturned": 50,
  "limit": 50,
  "offset": 0,
  "pagination": {"default_limit": 50, "max_limit": 500},
  "next": "http://130.192.238.11:8012/api/v1/eureca/contracts?limit=50&offset=50",
  "prev": null,
  "contracts": [ { ...one complete contract... }, ... ],
  "warnings": { "b_83": ["...", "..."] },
  "refused": [ {"building": "b_123", "reasons": ["..."]} ]
}
```

| Key | Meaning |
| --- | --- |
| `numberMatched` | how many buildings match the selection, in total |
| `numberReturned` | how many buildings this page covers |
| `limit`, `offset` | the page you asked for |
| `pagination` | the server's default and maximum `limit` |
| `next`, `prev` | the URL of the next and the previous page, or `null` |
| `contracts` | the contracts of this page. Each one is a complete `<building id>.eureca.json` |
| `warnings` | for each building, the values the database does not have. EuReCa fills them with its own default **without a message** (see 5) |
| `refused` | buildings that cannot be described correctly, with the reason. No contract is given for them |

`len(contracts) + len(refused) = numberReturned`.

### 3.4 Size and time

About 13 KB per building. Measured on the server:

| `limit` | Page size | Time |
| --- | --- | --- |
| 1 | 13 to 22 KB | 0.7 s |
| 10 | 90 to 125 KB | 0.4 to 1 s |
| 50 (default) | 625 to 670 KB | about 1 s |
| 100 | 1.3 to 1.8 MB | about 1.6 s |
| 500 (maximum) | 6.6 to 7 MB | about 5.6 s |

The whole city is about 700 MB, which is about 105 pages of 500.


## 4. What a contract holds

An example, the building `b_83` (a few of its 10 surfaces):

```json
{
  "source_file": "citydb_gateway",
  "site": {"latitude": 45.073575, "longitude": 7.675631},
  "building": {"id": "b_83", "construction_weight": null},
  "zones": [
    {
      "id": "b_83_zone_0",
      "net_floor_area": 63.9373,
      "volume": 328.2485,
      "number_of_units": 1,
      "surfaces": [
        {
          "name": "b_83_wall_700_l0_b_83_zone_0_tz",
          "type": "ExtWall",
          "wwr": 0.2,
          "window": {"u_value": 2.8, "solar_heat_gain_coef": 0.7},
          "construction": {"layers": [], "u_value": 1.08},
          "vertices": [[400553.8345, 4989158.8128, 502.61], [400544.9714, 4989156.1732, 502.61],
                       [400544.9714, 4989156.1732, 506.39], [400553.8345, 4989158.8128, 506.39]]
        },
        {
          "name": "b_83_wall_704_l0_b_83_zone_0_tz",
          "type": "IntWall",
          "wwr": null,
          "area": 28.9123,
          "construction": {"layers": [], "u_value": 1.08}
        }
      ]
    }
  ]
}
```

(The `sources` notes are left out here. Path B never reads them.)

Where each value comes from:

| Contract key | Source in the city model |
| --- | --- |
| `site` | the centre of the whole city. It is **the same for every building**, as the contract asks, so all the buildings share one weather year |
| `building.id` | the building's id (`b_<number>`) |
| `building.construction_weight` | the Energy ADE construction weight. Empty in Torino today, so `null` |
| zone | each thermal zone of the building. Most buildings have one |
| `net_floor_area` | the ground floor area × the number of storeys (one-zone buildings) |
| `volume` | the volume of the zone's closed 3D solid |
| `number_of_units` | the number of dwellings if known, otherwise 1 |
| surface `type` | roof → `Roof`, wall → `ExtWall`, ground → `GroundFloor`, a wall shared with the next building → `IntWall` (with `area`, no `vertices`) |
| `vertices` | the corners in metres, EPSG:32632 (UTM 32N): east, north, height. Counter-clockwise seen from outside; the first corner is not repeated |
| `wwr` | the window-to-wall ratio of the surface, at most 0.999 |
| `window` | written only when `wwr` is above 0. The city model has no glass data, so it holds Path A's defaults: U 2.8, g-value 0.7 |
| `construction` | the U-value of the wall or roof type for that building use and age (for example `RES_APPBLOCK_1971-1980` walls: 0.67). Layers are used instead when the database has them |
| `plant` | not written: the database has no heating or cooling systems. The run's plant is used |


## 5. Gaps in the data

Each of these is listed in `warnings` for the buildings concerned.

- **Ground floors have no construction.** They are written with `"layers": [], "u_value": null`, and EuReCa then uses **U = 1.0 W/(m²K)**.
- **`construction_weight` is `null` for every building.** EuReCa then uses `"Medium"`.
- **Buildings without a party wall have no internal surface.** Run them with the 1C model, because 2C stops.
- **The windows are defaults.** Their U-value 2.8 and g-value 0.7 are Path A's defaults, not measured values.


## 6. Download everything into one folder (Python)

```python
import json, pathlib, requests

url = "http://130.192.238.11:8012/api/v1/eureca/contracts?limit=500"
folder = pathlib.Path("contracts"); folder.mkdir(exist_ok=True)
refused = []

while url:
    page = requests.get(url, timeout=120).json()
    for contract in page["contracts"]:
        path = folder / f"{contract['building']['id']}.eureca.json"
        path.write_text(json.dumps(contract), encoding="utf-8")   # UTF-8, no BOM
    refused += page["refused"]
    print(page["offset"] + page["numberReturned"], "/", page["numberMatched"])
    url = page["next"]

(folder / "_refused.json").write_text(json.dumps(refused, indent=1), encoding="utf-8")
```

Add `&bbox=...` or `&gmlid=...` to the first URL to download only part of the city.

With curl, one building:

```
curl -o b_83.eureca.json http://130.192.238.11:8012/api/v1/eureca/contracts/b_83
```
