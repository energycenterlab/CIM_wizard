# Dynamizer time series on the live 3DCityDB (65432)

The chain from an EnergyPlus (or IoT) time series to a coloured thermal zone in the 3D viewer:

```
EC_IdealLoads.csv ─► load_ec_idealloads.py ─► 3DCityDB 4.4.0 on 65432
                                                ├─ nrg3:ThermalZone TZ_* (41, under the Energy Center)
                                                ├─ dym:Dynamizer (255) ─► dym:SensorConnection (sensorid = series id)
                                                └─ cim_ts.series / cim_ts.observation (8.9 M values, UTC)
citydb_gateway :8012  GET /api/v1/dynamizer/frames   (zone → Dynamizer → SensorConnection → cim_ts)
3DCityDB web client :28000/data/ec-time/  + dynamizer-time.js  (Cesium clock → zone colours)
```

The Dynamizer ADE installation (rehearsal, runbook, rollback) is documented in
`../ade-extensions/dynamizer-ade-1.0/README.md`, and the plan in
`.agents/plans/arch-citydb-dynamizer.md`.

## 1. Data on 65432 (loaded 2026-11-27)

| What | Where | Count |
|---|---|---|
| Energy ADE hook row for the IFC Energy Center | `ng3_building` id 4013252 (`bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6`) | 1 |
| Thermal zones, gml:id = GLB `gmlid` (`TZ_LAB`, …), lineage `ec_zones_eplus_v1` | `cityobject` (11081) + `ng3_building_partition` | 41 (33 heated, 28 cooled) |
| Static values the Dynamizers override (run annual mean) | `cityobject_genericattrib`, `gen:measureAttribute` (`airTemperature`, …) | 255 |
| Dynamizers, lineage `dyn_ec_idealloads_2025` | `cityobject` (12000) + `dym_dynamizer` | 255 |
| Sensor connections (`servicetype` `CIM-TS (PostgreSQL cim_ts)`) | `dym_sensorconnection` | 255 |
| Series and values (UTC, interval end, 15 min) | `cim_ts.series`, `cim_ts.observation` | 255 / 8,935,200 (714 MB) |

**Properties**

| Property | Unit | Zones |
|---|---|---|
| `air_temperature`, `heating_setpoint`, `cooling_setpoint` | °C | 41 |
| `ideal_supply_sensible_heating`, `ideal_supply_total_cooling`, `ideal_zone_sensible_heating`, `ideal_zone_sensible_cooling` | W | 33 (`PR *` systems, mapped to zones through the IDF `ZoneHVAC:EquipmentConnections`) |

**Time**
- The CSV has no year; 2025 is used, since the RunPeriod starts on a Wednesday.
- Times are EnergyPlus standard time UTC+1, stored as UTC.
- The 192 design-day rows are dropped.
- **A setpoint of 0 means "no setpoint".**

**Reload or another run**

```bash
PGPASSWORD=… python cim-database/dynamizer/load_ec_idealloads.py                     # dry run (rolls back)
PGPASSWORD=… python cim-database/dynamizer/load_ec_idealloads.py --replace --commit  # replace this run
```

- `--run`, `--csv` and `--year` select another run.
- Zones are reused by gml:id.
- `--replace` deletes the run's Dynamizers (`del_cityobjects_by_lineage`) and its series (the
  observations cascade).

**Example query: TZ_LAB air temperature through the Dynamizer chain**

```sql
SELECT o.ts, o.value
FROM citydb.cityobject z
JOIN citydb.dym_dynamizer d         ON d.cityobject_dynamizers_id = z.id
JOIN citydb.dym_sensorconnection sc ON sc.id = d.linktosensor_id
JOIN cim_ts.observation o           ON o.series_id = sc.sensorid::int
WHERE z.gmlid = 'TZ_LAB' AND d.attributeref LIKE '%airTemperature%'
  AND o.ts BETWEEN '2025-07-21T10:00Z' AND '2025-07-21T14:00Z';
```

## 2. Gateway endpoints (`citydb_gateway`, deployed on :8012)

| Endpoint | Returns |
|---|---|
| `GET /api/v1/dynamizer/objects/{gmlid}` | the Dynamizers of a city object (attributeRef, time span, SensorConnection, generic attributes) |
| `GET /api/v1/dynamizer/series/{id}?from=&to=&every=PT1H` | one series; the `linkToObservation` of each SensorConnection points here |
| `GET /api/v1/dynamizer/frames/options?building=…` | properties, runs, units, step and time span for a building's zones |
| `GET /api/v1/dynamizer/frames?building=…&property=…&from=&to=&every=` | `zones` × `times` matrix (`values[i][k]`), `run_range` for a stable legend |

- `every` gives bin means (PostgreSQL 13, so no `date_bin`). Each bin is labelled by its end:
  (end − every, end].
- A frames request is capped at 500,000 values.
- A week of 41 zones takes about 9 ms in the database.
- Tests: `pytest -m live tests/test_live_dynamizer.py`.

## 3. Time-coloured viewer

**Page:** `http://130.192.238.11:28000/data/ec-time/index.html?<the usual viewer parameters>`
- The full Torino scene with the Energy Center layer, opening at 21 July 2025 12:00 (UTC+1):
  `viewer/viewer_link_ec_time.txt`.
- The page is the stock 3DCityDB web client (`<base href="/3dwebclient/">`) plus
  `viewer/dynamizer-time.js`. The client and its container are unchanged.
- Republish with `viewer/publish.sh`.

**What the add-on does**
- It colours each zone feature of the `energy_center` 3D Tiles layer (`feature.color`, blend
  mode REPLACE) with the value at the Cesium clock time.
- It loads one week of frames at a time and fetches the next week when the clock leaves the
  current one.
- Geometry is never re-exported: 3D Tiles already handles view and zoom, and only the colours
  change with time.

**Using it**
- **Time:** use the clock, timeline or calendar. Play runs at 900× (one 15-minute step per
  second), and the time label gives the interval in UTC+1.
- **Property:** pick it from the dropdown. Loads can be shown per m² of zone floor area, using
  `floor_area_m2` from the GLB.
- **Legend range:** whole run (stable across seasons), this week (more contrast), or custom
  min/max.
- **Other controls:** an opacity slider (to see the 7 enclosed zones), and the zone value when
  you hover over it.
- **Zones you select** in the client keep their highlight colour.

**URL parameters:** `dyn_property`, `dyn_range=year|week`, `dyn_min`/`dyn_max`, `dyn_building`,
`dyn_layer`, `dyn_gateway`, `dyn_utc_offset`, plus the client's own `dayTime`.

**Test:** `python viewer/test_headless.py <out_dir>` runs headless Chrome with SwiftShader WebGL
against the deployed page. It checks:
- all 41 features are coloured;
- the colours match the gateway values;
- all 41 zones change colour between 21 July 12:00 and 15 January 04:00.

It also writes screenshots.

## 4. IoT later

- **Sensor values:** they go into the same `cim_ts` tables, with `source = 'sensor'`,
  `ts_meaning = 'instant'` and `run` = device id.
- **Dynamizers:** each sensor gets one, with `servicetype` and `linkToObservation` pointing at
  the series (or at an external store such as InfluxDB or ThingsBoard).
- **Unchanged:** the gateway frames and the viewer.

## 5. Street trees: seasonal crown colours

A second use of the Dynamizer ADE: the 104,969 street trees have 36 crown colour classes by species.
Each class has a Dynamizer that changes the `diffuseColor` of the class's X3DMaterial over the year:
green, then yellow, orange, red or brown, then grey when bare.
- **Values:** inline TimeseriesML keyframes in `dym_atomictimeseries`, not `cim_ts`.
- **Gateway:** `GET /api/v1/dynamizer/appearance`.
- **Viewer:** instanced 3D Tiles tree layer at `:28000/data/tree-time/`.

See `trees/README.md`.

## 6. Fly-over video

`video/torino_video.py` renders a 56-second fly-over of the Torino twin from the live web client (buildings, landmarks, the trees through a year, the Energy Center zones over a July day) with headless Chrome. See `video/README.md`.
