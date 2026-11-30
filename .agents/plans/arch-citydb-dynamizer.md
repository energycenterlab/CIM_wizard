# Architecture: Dynamizer ADE on the live 3DCityDB 4.4 (CityGML 2.0 + Energy ADE 3.0 beta 7)

Install the CityGML 2.0 Dynamizer ADE next to the Energy ADE on the live 3DCityDB 4.4.
Then attach time series from simulators and IoT sensors to city objects, starting with the
Energy Center EnergyPlus run `env_info_modeler/core_logic/dani_datasets/EC_IdealLoads.csv`.
The database is not migrated to v5.

## 1. Short answer

- **Install the TUM Dynamizer ADE** (Chaturvedi, Yao, Kolbe; namespace
  `http://www.citygml.org/ade/dynamizer_ade/1.0`).
  - A 3DCityDB 4.x database can hold several ADEs, so it sits beside the Energy ADE.
  - ADE Manager 2.3.3, already installed in `~/3DCityDB-Importer-Exporter/plugins/`, turns the
    XSD into tables and registers it.
- **What you get and what you don't.** The database side (tables and registration) works with
  standard tools. Data goes in by SQL, as the Energy ADE did through FME. The Importer/Exporter
  cannot read or write Dynamizer elements yet. The only extension is a 2017 research prototype
  built against a pre-release impexp 4.0 API, so it needs porting (optional phase 5).
- **Rehearse on a clone first.** When ADE Manager registers an ADE, it regenerates the
  database-wide delete and envelope functions. The 54 `del_ng3_*` functions came from the Energy
  ADE extension's own scripts, not from ADE Manager. Diff all functions before and after.
- **The values do not go into ADE tables.** The ADE's `AtomicTimeseries` stores TimeseriesML XML
  as TEXT, which is about 1–2 MB of XML for one 35,040-step series. The values go into a plain
  table `cim_ts.observation` in the same Postgres. A Dynamizer reaches them through its
  `SensorConnection`.

```
EnergyPlus CSV ─► eplus_to_cim_ts.py ─┐
IoT ─► MQTT ─► bridge ────────────────┼─► cim_ts.observation (same Postgres as 3DCityDB)
ThingsBoard rule chain ─► gateway ────┘          ▲
                                                 │ SensorConnection.linkToObservation
3DCityDB 4.4: Building ─► energy:ThermalZone TZ_LAB ─► dym:Dynamizer (attributeRef, start/end)
                                                 │
citydb_gateway /timeseries/{id}  ◄───────────────┘ ◄── Cesium click on zone TZ_LAB
```

## 2. Facts (measured on 2026-11-27)

**3DCityDB v4 databases on eclab3**

| Port | Container | Version | ADE | SRID | Size | Use |
|---|---|---|---|---|---|---|
| 65432 | `citydb-v4-4.4.0` | **4.4.0** | Energy ADE 3.0 beta 7 (`ng3`, objectclass 11001–11143) | 32632 | 15 GB, 6.55 M city objects | Torino, citydb_gateway, Energy Center |
| 25432 | `citydb-442-energyade3` | 4.4.2 | same | 28992 | 132 MB | Alderaan test data |
| 45432 | `citydb-442-torino` | 4.4.2 | none | 32632 | 906 MB | Torino without ADE |

- The live Torino database with the Energy ADE is **4.4.0, not 4.4.2**. ADE registration works
  the same way in every 4.4.x. This plan targets 65432.
- **How the Energy ADE is registered on 65432:**
  - `citydb.ade` id 1, and one `citydb.schema` row whose `xml_schemafile` is empty. So it was
    registered by the extension's SQL, not by ADE Manager.
  - 73 `schema_to_objectclass` rows and 54 `del_ng3_*` functions. The highest objectclass id is
    11143.
- **ThermalZone** (11081, table `ng3_building_partition`):
  - 56,241 rows, one per Torino building (`b_<id>_zone_0`). `b_42145` and `b_42410` have one
    each.
  - The IFC Energy Center `bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6` has no zones, and the 41
    EnergyPlus zones are not in the database.
- **The Energy ADE 3.0 already has time series.**
  - `ng3_time_series` holds RegularTimeSeries(File), TypicalValuesTimeSeries(File) and
    `SensorConnection` (11025). Its columns match CityGML 3.0: `connection_type`, `base_url`,
    `datastream_id`, `mqtt_server`, `mqtt_topic`, `observation_property`, `sensor_id`, ...
  - Only a Schedule, a Resource or a WeatherData can own one, and all three tables are empty.
  - It cannot say "this series is the value of attribute X of object Y". That is what the
    Dynamizer adds.
- **Laptop:** Importer/Exporter 5.5.3, ADE Manager 2.3.3 (with delete and envelope script
  generators) and the `energy-ade3` extension.
- **eclab3 disk:** 113 GB free (55 % used).

**Dynamizer ADE sources**

| Source | Licence | Content |
|---|---|---|
| [yaozhihang/3dcitydb-Extensions-for-CityGML-ADEs](https://github.com/yaozhihang/3dcitydb-Extensions-for-CityGML-ADEs) `Dynamizer-ADE-1.0/` (2016) | Apache-2.0 | `xml-schema.xsd`, SQL for 3DCityDB 3.3 (too old to use) |
| [yaozhihang/module-dynamizer-ade](https://github.com/yaozhihang/module-dynamizer-ade) (2017) | none stated | XSD v2 (same namespace and classes), ADE Manager SQL from 2017 (`dym_` prefix), schema mapping, a citygml4j module and an impexp extension (56 Java files), 4 sample files |
| [Chaturvedi, Yao, Kolbe 2019](https://isprs-archives.copernicus.org/articles/XLII-4-W17/7/2019/) | — | the paper describing the 3DCityDB storage and impexp extension |

- The 2017 extension was built against citygml4j 2.5.0-rc.1 and the impexp 4.0 ADE API
  (`org.citydb.ade.ADEExtension`). impexp 5.5.3 loads `org.citydb.core.ade.ADEExtension`, as the
  HFT `energy-ade-3` jar shows, so the old extension does not load.

**The ADE model**

- `Dynamizer` is a `core:_CityObject`: it has a gml:id and generic attributes. It is either
  top-level (`cityObjectMember`) or nested in any city object through the `dynamizers` hook
  (`_GenericApplicationPropertyOfCityObject`).
- A Dynamizer has `attributeRef` (XPath), `startTime`, `endTime`, `dynamicData`
  (`AtomicTimeseries` | `CompositeTimeseries` of `TimeseriesComponent`s) and `linkToSensor`
  (`SensorConnection`).
- `SensorConnection` has `sensorID`, `serviceType`, `linkToObservation`, `linkToSensorML` and
  `sensorLocation`. That is fewer fields than CityGML 3.0, which also has `datastreamID`,
  `observationProperty`, `uom` and the MQTT fields. These go in as generic attributes on the
  Dynamizer, which is allowed because a Dynamizer is a city object.

**EC_IdealLoads.csv**

- 35,232 rows. The first 192 rows are the two design days, so drop them. The step is 15 minutes,
  and each timestamp marks the end of its interval.
- Dates look like `MM/DD HH:MM:SS` with no year; `24:00` means 00:00 of the next day.
  - The year is 2025: the RunPeriod starts on Wednesday 1 January, which fits 2025.
  - The times are local standard time (UTC+1 all year). Check this once against `eplusout.sql`.
- 255 series:
  - 41 `TZ` zones × 3 series in °C: air temperature, heating setpoint and cooling setpoint. A
    setpoint of 0.0 means the zone has none.
  - 33 `PR` ideal-load systems × 4 series in W. Each `PR` maps to its zone through
    `ZoneHVAC:EquipmentList` in `landmarks/dani/EC_IdealLoads.idf`; for example, `PR AUD` serves
    `TZ AUDITORIUM`.
- The zone ids (`TZ_LAB`, ...) are the same as the gbXML zone ids and the `gmlid` of each
  clickable zone in the `energy_center` 3D Tiles layer.

## 3. Data model on 65432

```
bldg:Building  bldg_a7cc5b1b-…  (IFC Energy Center, already in the DB)
 └─ energy:ThermalZone  TZ_LAB                       (41 new zones, gml:id = GLB gmlid)
      ├─ gen:measureAttribute airTemperature = 21.4 Cel    (static value = annual mean)
      ├─ ... heatingSetpoint, coolingSetpoint, idealZoneSensibleHeating, ...
      └─ dym:dynamizers ─► dym:Dynamizer  dyn_TZ_LAB_air_temperature_ec2025
            attributeRef   //energy:ThermalZone[@gml:id='TZ_LAB']/gen:measureAttribute[@name='airTemperature']/gen:value
            startTime      2025-01-01T00:00:00+01:00
            endTime        2026-01-01T00:00:00+01:00
            generic attrs  observationProperty=air_temperature, uom=Cel,
                           run=ec_idealloads_2025, source=EnergyPlus
            linkToSensor ─► SensorConnection
                 sensorID           cim_ts series id
                 serviceType        CIM-TS (simulated) | MQTT (IoT) | OGC SensorThings API 1.1
                 linkToObservation  http://130.192.238.11:8012/timeseries/<series id>
                 sensorLocation     → TZ_LAB

cim_ts.series      (id, dynamizer_id → cityobject.id, feature_gmlid, property, uom, run, source, step)
cim_ts.observation (series_id, ts timestamptz, value float8, PRIMARY KEY (series_id, ts))
```

- There are 255 Dynamizers: 41×3 + 33×4. Every new row gets the lineage
  `dyn_ec_idealloads_2025`, so `del_cityobject` on that lineage removes one run.
- **Why ThermalZone.** It is the Energy ADE's own zone class, its zones map 1:1 to the gbXML
  zones, and its gml:ids are the GLB ids. The zones are written by SQL (`cityobject` +
  `ng3_building_partition`, `building_id` = the Energy Center, `is_heated`/`is_cooled` taken from
  the IDF). They could also come from the FME Energy ADE workspace.
- **Why `cim_ts` in the same Postgres.**
  - One run is 8.9 M rows, which is plain SQL work, and there is no new service.
  - It joins with citydb, the gateway already reads this database, and citydb_assist can query it.
  - If IoT traffic grows, move `cim_ts` to TimescaleDB or InfluxDB. Only `serviceType` and the
    link change.
- Weather-station data (outdoor) can use the Energy ADE's own `WeatherData` + `ng3`
  `SensorConnection` instead.

## 4. Phases

### Phase 0: rehearsal on a clone (half a day to a day)

**Status (2026-11-27): steps 1–3 are done.**
- The clone `citydb-v4-dynclone` runs on eclab3 at 127.0.0.1:65433. Snapshot A shows 0
  differences from live in DDL, functions and registry data.
- The XSD is prepared and checked in `cim-database/ade-extensions/dynamizer-ade-1.0/`.
- The GUI steps for 4–5 are in that folder's README.

**Status update (2026-11-27): step 4 is done and reviewed.**
- It had to run headless (`dynamizer/rehearsal/transform_headless.sh`): on Java 21 the GUI
  Transform fails silently unless three `--add-exports` flags are set (`IMPEXP_OPTS`).
- Object classes are 12000–12005.
- `schema-mapping.xml` was edited to `composition` for `dynamizers`, `dynamicData` and
  `component`.
- **Next:** Register on the clone (step 5), then diff.

**Status update (2026-11-27): steps 5 and 6 pass on the clone.**
- Registration works once the clone carries live's sequence values.
- Energy ADE functions: only `del_ng3_building_partition`, `del_opening` and
  `del_bridge_opening` were regenerated, and only their block order changed. `del_cityobject`
  and `env_cityobject` only gained `dym` branches.
- Every delete path cascades, with no orphans.
- **Still open:** the Remove ADE test, and an impexp export of a real building.
- Results are in the ADE package README.
- **Later the same day: Remove ADE passed.** The registry, tables and `del_cityobject` are back
  to the baseline; only the three reordered functions and some sequence values remain changed.
- **Phase 0 exit criterion is met.** The live runbook is in the ADE package README.

1. **Clone.** On eclab3, start a throwaway `3dcitydb/3dcitydb-pg:13-3.2-4.4.0` (the image 65432
   uses) on a free port. Load into it:
   - `pg_dump --schema-only` of 65432;
   - the data of the metadata tables `ade`, `schema`, `schema_to_objectclass`,
     `schema_referencing`, `objectclass`, `aggregation_info`, `database_srs` and `index_table`.
2. **Snapshot A:** `pg_get_functiondef` of every function in `citydb` and `citydb_pkg`.
3. **XSD.** Take the Apache-2.0 2016 XSD and point its imports at the CityGML 2.0 and GML 3.1.1
   schemas on schemas.opengis.net.
4. **Transformation** (ADE Manager in the laptop GUI, over an ssh tunnel to the clone):
   - settings: name `Dynamizer ADE`, version `1.0`, DB prefix `dym`, initial objectclass id
     `12000` (the Energy ADE uses 11001–11143);
   - output: `CREATE_ADE_DB.sql`, `DROP_ADE_DB.sql` and `schema-mapping.xml`, committed under
     `cim-database/ade-extensions/dynamizer-ade-1.0/`.
5. **Registration.** Register into the clone, take snapshot B and diff A against B.
   - Expected: new `del_dym_*` functions, plus changes to `del_cityobject` and the envelope hook.
   - **Not acceptable:** any change to `del_ng3_*`. If that happens, register by hand instead:
     run `CREATE_ADE_DB.sql`, the metadata inserts and only the `dym` delete functions in one
     transaction, as `migrations/register_energy_ade_objectclasses.sql` did for Energy ADE 2.
6. **Tests on the clone:**
   - insert one zone, one Dynamizer and one SensorConnection;
   - `citydb.del_cityobject(array[<zone id>])` must remove the Dynamizer too;
   - impexp 5.5.3 must only warn about the unsupported ADE and still export a building;
   - ADE Manager "Remove ADE" must give snapshot C = A.

**Exit criterion:** reviewed SQL scripts plus a function diff report.

### Phase 1: install on 65432

**Status (2026-11-27): done.** The Dynamizer ADE is registered on 65432 (`ade` id 2, prefix
`dym`, objectclass 12000–12005).
- The backup is `~/cim/cim-database/backups/citydb65432_pre_dynamizer_20261127T162344Z.dump`.
- Only `del_cityobject` and `env_cityobject` changed (they gained `dym` branches).
- The rolled-back delete test passed, and the impexp export of `b_42145` works.
- The clone is removed.
- Details are in `cim-database/ade-extensions/dynamizer-ade-1.0/README.md`.

1. Back up first: `pg_dump -Fc` of 65432 (15 GB; see `scripts/backup-db.sh`).
2. Apply exactly the scripts reviewed in phase 0, through ADE Manager's Register or with
   `psql -1 -f`.
3. **Checks:**
   - `citydb.ade` has 2 rows and objectclass 12000+ is present;
   - the function diff on live equals the clone's;
   - citydb_gateway and impexp still work.

### Phase 2: Energy Center zones, values and Dynamizers (`cim-database/dynamizer/`, Python in `webgis`)

**Status (2026-11-27): done on 65432** by `load_ec_idealloads.py` (dry run, then `--commit`,
84 s).
- 41 zones (33 heated, 28 cooled), 255 Dynamizers, 255 series and 8,935,200 observations
  (`cim_ts`, 714 MB).
- The probe value through the full Dynamizer chain equals the CSV.
- Phase 3 is done as well: the gateway `/dynamizer/*` endpoints are deployed, and the
  time-coloured viewer page is at `:28000/data/ec-time/`, tested in headless Chrome.
- See `cim-database/dynamizer/README.md`.

| Script | Does |
|---|---|
| `ec_zones.py` | Creates 41 ThermalZones under `bldg_a7cc5b1b-…` from the gbXML and IDF, with their static measure attributes. |
| `eplus_to_cim_ts.py` | Fills `cim_ts.series` and COPYs `cim_ts.observation`. It drops the design days and turns `MM/DD HH:MM` (including 24:00) into UTC for 2025. |
| `make_dynamizers.py` | Writes 255 Dynamizer + SensorConnection rows (`cityobject`, `dym_*` tables, generic attributes, lineage). |

**Checks:**
- `cim_ts.observation` holds 255 × 35,040 rows, and 255 Dynamizers exist.
- `TZ_LAB air_temperature` at `2025-07-21T13:00Z` equals the CSV row `07/21 14:00`.
- `del_cityobject` on a test zone leaves no orphan `dym_` rows.

### Phase 3: read path

- **citydb_gateway** (it already reads 65432):
  - `GET /cityobjects/{gmlid}/dynamizers` and `GET /timeseries/{series_id}?from=&to=&every=`;
  - Dynamizer ADE XML inside the existing CityGML 2.0 + Energy ADE export.
- **Grafana** with a Postgres datasource on `cim_ts`.
- **Viewer:** `gbxml_to_glb.py` puts the gateway link into each zone's metadata.
- **Time colouring in the TUM 3DCityDB web client** (decided 2026-11-27). The geometry is static
  and only the colour changes, so there is **no glTF export per time, view or zoom**: 3D Tiles
  already handles view and LoD, and the Energy Center is a single 286 KB GLB.
  - **Facts:**
    - The client (`tumgis/3dcitydb-web-map`, Cesium) already runs the Cesium clock with the
      `animation` and `timeline` widgets and a flatpickr date picker.
    - Its `Cesium3DTilesDataLayer` keeps the tileset in `layer._tileset`, finds features by
      `gmlid` and highlights them by setting `feature.color`.
    - `energy_center.glb` has a `thermal_zones` property table: 41 features, `gmlid` = `TZ_*`.
  - **Gateway:** `GET /dynamizer/frames?building=<gmlid>&property=air_temperature&run=…&from=…&to=…&step=PT15M`
    resolves the zones' Dynamizers (`dym_dynamizer` → SensorConnection → `cim_ts`). It returns
    `{zones:[gmlid…], times:[…], values:[[…]], uom, min, max}`.
  - **Client add-on `dynamizer-time.js`:**
    - It is loaded through a patched `index.html`, bind-mounted into `citydb-442-webmap`.
    - It fetches a window of frames (e.g. one week) and listens to `clock.onTick`. When the time
      step changes, it sets `feature.color` from a colour map for every loaded feature,
      skipping highlighted ones.
    - It adds a legend and a dropdown for the property (air temperature, heating or cooling
      load).
    - It fetches the next window when the clock leaves the current one.
  - **Store:** Postgres `cim_ts` is enough for simulation results. InfluxDB is optional, for
    high-rate IoT later; only `serviceType` and the gateway resolver differ.

### Phase 4: IoT

- **Bridge:** Mosquitto plus a bridge into `cim_ts.observation`, either Telegraf (`mqtt_consumer`
  → `outputs.postgresql`) or Node-RED (the image is already local).
  - Topic: `cim/<gmlid>/<property>`.
  - Payload: `{"ts", "value", "device"}`.
- **ThingsBoard** (local, `~/Desktop/ali/DT/iot-platform/thingsboard`): a rule-chain REST node
  → gateway `POST /timeseries/{series_id}`.
- **One Dynamizer per sensor:**
  - `serviceType = MQTT`;
  - `sensorID` = topic;
  - generic attribute `mqttServer`;
  - `endTime` left open.

### Phase 5 (optional): Importer/Exporter support

- **When it's needed:** only to import and export Dynamizers in CityGML files with impexp. The
  SQL loaders and the gateway do not need it.
- **How:** port module-dynamizer-ade to impexp 5.5.3 and citygml4j 2.13.1, using the HFT
  `energy-ade-3` extension (`de.stuttgart.hft`) as the pattern. Estimate 2–4 days.
- **Licence:** the repo states none. Ask the author (Zhihang Yao, TUM) or reimplement from the
  Apache-2.0 XSD.

## 5. Risks

| Risk | Covered by |
|---|---|
| ADE Manager rewrites the Energy ADE delete/envelope functions | phase 0 function diff, manual registration as the fallback |
| impexp refuses a database with an ADE it has no extension for | phase 0 test 6 |
| objectclass id clash | Dynamizer range starts at 12000 |
| Removing the ADE later | `DROP_ADE_DB.sql` from phase 0, tested on the clone |

## 6. Open questions

1. Is 65432 (4.4.0, Torino) the target? 25432 is the 4.4.2 database with the Energy ADE, but it
   holds Alderaan test data.
2. Should Dynamizers go on 41 new ThermalZones under the IFC Energy Center (recommended), or on
   the existing `b_42145_zone_0`?
3. Are there real sensors in the Energy Center, and do they already report to ThingsBoard?
4. Is a full `pg_dump` of 65432 before the install acceptable, or is there a backup routine
   already?
