# Architecture: cim_wizard_2

A FastAPI service that turns the `env_info_modeler/core_logic` notebook functions into
stateless **feature calculators**, chains them with **Snakemake** from a user-written YAML,
reads buildings from **citydb_gateway** and writes the computed attributes back through it.

Decisions taken with the user on 2026-11-25:

| Question | Decision |
|---|---|
| How results reach the 3DCityDB | One new API-key-protected attribute write route in `citydb_gateway`. Generic attributes keyed by gmlid, with method and run id. No geometry writes in v1. |
| What a method order in the YAML means | **Fallback chain.** Method 1 runs on every building, method 2 only on the buildings method 1 left null, and so on. Each value records the method that produced it. No constant defaults. |
| Which buildings a run works on | **Gateway buildings, keyed by gmlid**, selected by bbox or gmlid list. |
| Where the code lives | `env_info_modeler/app1/` (user's choice). |
| Orchestrator | Snakemake 9.27.2, pinned (user's choice). It is the one new framework; nothing else is added. Its drawbacks were tested on 2026-11-26, and the fixes were adopted the same day: an executor plugin that sends jobs to one warm worker pool, a logger plugin, a static chunk list cut by the planner, manifests after the commit, upserts and a reconcile step. §23. |
| Run queue (L1) | Supervisor process + Postgres queue, not Celery + Redis. Reasons in §16. |
| Run state store | Schema `cim_wizard_process` in the CIM Wizard database (port 15432). Reasons in §16. |
| UI home | `ui/cim_wizard_2/` in a new `ui/` folder at the repo root (user's choice). Reasons in §16. |
| Input files | CSV, shapefiles and workbooks are uploaded to the datalake; cim_wizard_2 reads them through the datalake gateway, never from local paths (user's choice). §17. |
| City objects and pipelines | Every calculator declares an object type (`Building` in v1) and a family (geometric, energetic, demographic). Named pipelines in `config/pipelines/` are reusable goal sets (user's request of 2026-11-26). §18. |
| Batch format | A batch lists several pipeline × scope entries. The scope is cut into chunks of whole census sections; every step runs per chunk (user's request of 2026-11-26). §19. |
| Scan, then plan | Before a batch runs, cim_wizard_2 scans the server (cores, RAM, cgroup limits, gateway speed), the workload and each method's cost, and drafts an execution plan (chunk size, vectorised or split per step, workers, `mem_mb`). The user edits the plan; a check refuses an impossible one (user's request of 2026-11-26). §20–§21. |
| Task scan and preview | Before a batch runs, every job gets a fingerprint; cached and shared jobs are skipped, cheap jobs of a chunk are grouped, and the user sees the preview, then approves (user's request of 2026-12-02). §24.4. |
| Coverage, objects, events | Each method declares where its data exist; the task scan gives every chunk the chain its coverage allows; constants only as a labelled last method; chunks at two nested levels; trees, lamps and relief beside buildings; Kafka as the event bus (user's request of 2026-12-02). §25. |
| Queues and cache | Queues stay in Postgres, hardened with leases, retries, dead letters, fair share and I/O lanes; a content-addressed step store caches every result; chunks are fixed per city so work is shared across batches; data contracts, lineage and crash tests (user's request of 2026-12-02). §24. |

## 1. Owner and read-only folders

- **Owner:** `env_info_modeler/app1/`, Python package `cim_wizard_2`.
  The repo rule puts `core/` at `env_info_modeler/core/`. Here `core/` sits inside `app1/`
  with the same contract (stateless, frozen dataclasses, no I/O), so the service builds and
  deploys from one folder. If a second app needs the calculators, the package moves up a level
  unchanged.
- **Second owner, one slice only:** `citydb_gateway/`, for the write route (section 6).
  Its architecture note gets a short amendment: "writes: one attribute route, API key".
- **Third owner:** `ui/cim_wizard_2/`, the React Flow editor and monitor, in a new root `ui/`
  folder that will also hold the Cesium visualizer. AGENTS.md says no new project at the root;
  `ui/` is the user's decision of 2026-11-25 and the repo map needs that line.
- **Fourth owner, two slices:** `datalake/api/` (and its `mongo_api/` mirror), for paging and a
  bbox filter on `/features` (§17).
- **Read-only:**
  - `env_info_modeler/core_logic/*.ipynb` and `*.py` are the source of the functions. They are
    copied out once (section 5), never imported at runtime.
  - `cim_wizard_integrated_2026/` is frozen. Its `app/calculators/` and `core/configuration.json`
    are the earlier version of this idea and are read for reference only.
  - `cim-database/` is untouched. The CIM Wizard database gets one new schema,
    `cim_wizard_process`, created by cim_wizard_2's own migrations; no other schema is altered.

## 2. Data facts (measured on 2026-11-25)

**One building**

- One building is one 3DCityDB `building` row behind the gateway, keyed by `gmlid` (`b_<id>`).
  The gateway serves 52,003 of them (`GET /api/v1/meta`).
- `building_uuid = uuid5(NAMESPACE, "citydb_torino:" + gmlid)` is added as a column to satisfy
  the repo id rule. `gmlid` stays the join key, because the gateway reads and writes by it.
- `b_<id>` is the `building_id` of `core_logic/buildings_with_addresses.csv` (70,509 rows), which
  is the row number of one DBGT download. The join between the gateway and that CSV is valid
  for this database load only. A CSV row with no gmlid in the DB is outside the run.

**What the gateway publishes per building** (`GET /api/v1/buildings`, checked on `b_0`, `b_1`)

- `footprint_4326`, `class`, `function` ("residential building"), `measured_height` (m),
  `storeys_above_ground`, `roof_type`, `year_of_construction` (filled for 1,759 buildings).
- `GET /buildings/{gmlid}` adds surfaces (wall, roof, ground areas, windows by orientation)
  and `generic_attributes`, which is where written results will appear.

**What only the project files publish** (joined on `gmlid = "b_" + building_id`; read from the
datalake once they are uploaded, §17)

- `buildings_with_addresses.csv`: `categoria_uso`, `epoca_costruzione`, `numero_piani` (raw
  floor string), `altezza_edificio`, `qt_suolo`, `qt_gronda`, `addresses`.
- `census_zones.csv`: ISTAT 2011 sections (`SEZ2011`, `P1` people, `PF1` families, …).
  A2, A3, A5, E1 and E27 are null in every section (torino report §3), so no calculator
  may use them.

**CRS**

- Stored and payload geometry: EPSG:4326. Area, length, volume and storey extrusion are
  measured in EPSG:32632 through one `core/geometry.py` helper.

**Fields that stay null**

- A building no method in its chain can fill keeps null for that feature, and the write rule
  skips it. There is no 12 m height, no default storey count, no invented use.
- Methods that are estimates (e.g. storeys from height) are allowed only when the user lists
  them; their method name is stored with every value they produce.

## 3. Options for the Snakemake graph

Superseded on 2026-11-26 by §19: still one job per fallback step, but now per chunk
(`chunks/{chunk}/features/{feature}@{chain}/{step}_{method}.parquet`).

- **A. One job per fallback step:** `features/{feature}/{step}_{method}.parquet`, each step
  reading the previous step and filling only its nulls. **Recommended.** Changing the order or
  the params of one feature reruns only that feature and what depends on it, a failed run
  resumes from the last finished step, and the DAG shows every method. It refuses fast tiny
  runs (each job costs about a second of Snakemake overhead; about 20 ms in the warm pool of
  §23) and a small run folder.
- **B. One job per feature:** the job runs the methods in order in one process. It refuses
  per-method caching, per-method resume and per-method visibility in the DAG.

## 4. Building blocks

### 4.1 The calculator contract (`cim_wizard_2/core/calculators/`)

- `base_calculator.py`: `BaseCalculator`, a `@dataclass(frozen=True)` holding only its
  settings (method params merged from `config/calculators.yaml` and the run YAML).
  Unlike the frozen backend's `BaseCalculator`, it holds no pipeline, data manager, logger or
  results. Class attributes declare `feature`, `columns` (name → dtype) and `writable`.
- A method is a plain method marked `@calculator_method(requires=(...), params=(...))`.
  `requires` names features (`"height"`) and sources (`"source:project_csv"`).
  It takes the buildings still missing a value plus the required frames, calls the extracted
  notebook functions, and returns a frame indexed by gmlid with exactly the declared columns,
  null where it has no answer. No file, network or DB access inside a method.
- `registry.py`: an explicit tuple of calculator classes (no import scanning). From it come
  the catalogue route and the resolver.

### 4.2 Calculator catalogue

v1 writes attributes only. Footprint is read, not written (the DB already has it).

Every calculator also declares `object_type = "Building"` and a `family` (§18).

| Calculator | Family | Feature → columns | Methods, default order | Notebook source (cell) |
|---|---|---|---|---|
| `FootprintCalculator` | geometric | `footprint` → geometry, `area_m2`, `perimeter_m`, `n_corners` | `from_gateway` | `add_n_corners` env_gdf 147; areas via `core/geometry.py` |
| `HeightCalculator` | geometric | `height` → `height_m` | `from_dsm_10cm`, `from_dsm_50cm` (§25.4), `from_gateway_measured_height`, `from_dbgt_altezza` (the municipality's heights), `from_eave_minus_ground`, `constant_12m` (estimate, last; §25.3) | `buildings_with_height` env_gdf 135 |
| `StoreysCalculator` | geometric | `n_floors` | `from_gateway_storeys`, `from_dbgt_floor_string`, `from_height` (estimate, needs `storey_height_m`) | one of four parsers, see 5.2 |
| `VolumeCalculator` | geometric | `gross_floor_area_m2`, `volume_m3` | `from_footprint_height_storeys` | new, two lines over `core/geometry.py` |
| `UseCalculator` | energetic | `building_use` | `from_gateway_function`, `from_dbgt_landuse` | `building_type` env_gdf 162, `bdtre_use` env_gdf 191, `dbgt_use` address 24 |
| `PeriodCalculator` | energetic | `construction_period` | `from_gateway_year`, `from_dbgt_epoch` | `construction_period` address 24, `bdtre_years` env_gdf 162 |
| `SizeClassCalculator` | energetic | `tabula_size_class` | `from_storeys_and_use` | `assign_tabula_size_class` env_gdf 49 |
| `ArchetypeCalculator` | energetic | `archetype_code`, `building_subtype`, `catalogue_period` | `from_urbem_rules` (param `seed`) | `assign_archetypes` 163, `building_type`, `leading_floor_count`, `period_weights` (`distribute_catalogue.py`) |
| `EnergyProfileCalculator` | energetic | U-values (wall, roof, window), `w2f`, `air_exchange_rate`, occupancy, lighting and equipment densities, heating and cooling hours and power | `from_catalogue_quartiles`, `from_catalogue_mean` | `distribute_catalogue` 165, `catalogue_metrics` (40 archetypes in `urbem_catalogue.csv`) |
| `CensusZoneCalculator` | demographic | `census_section` | `from_census_polygons` | `assign_polygons_to_zones` address 24 |
| `PeopleCalculator` | demographic | `n_people` | `from_census_by_floor_area` | **no notebook function**; new logic: section `P1` split over its residential buildings by gross floor area |
| `FamiliesCalculator` | demographic | `n_families` | `from_census_by_floor_area` | same, with `PF1` |
| `AddressCalculator` | demographic | `address`, `address_confidence` | `from_civic_points` | `assign_buildings_to_addresses` address 10, `confidence_from_building_distance` address 26 |

The archetype step is split from the catalogue values (2026-11-26): the archetype code is a
rule plus a seeded period split; the energy values are a separate draw per metric, so a user
can keep the code and switch the values between quartile sampling and the mean.

Later, geometry features (not writable until the geometry import exists): `RoofCalculator`
(`add_schematic_roofs` 122, `planar_roof` 116, `roofprint_roof` 120, `lod22_roof` 110),
`WallCalculator` and `OpeningCalculator` (`wall.ipynb`), `ScheduleCalculator`
(`load_schedules` 201).

### 4.3 The run YAML (written by the user, or drafted by the API)

```yaml
run: {name: san_salvario_people}
scope: {bbox: [7.674, 45.049, 7.690, 45.060]}   # EPSG:4326, or gmlids: [b_0, b_1]
goals: [n_people, n_floors]
features:                       # optional; unlisted features use config/calculators.yaml order
  height:   {methods: [from_gateway_measured_height, from_dbgt_altezza]}
  n_floors: {methods: [from_gateway_storeys, from_dbgt_floor_string, from_height],
             params: {from_height: {storey_height_m: 3.0}}}
write: {target: citydb_gateway, features: [n_people, n_floors], mode: dry_run}  # or upsert, or off
```

The resolver walks `goals` through each method's `requires`, so `n_people` pulls
`census_section`, `gross_floor_area_m2`, `building_use`, `footprint`. It refuses an unknown
feature or method, a goal whose chain cannot be satisfied, and a cycle (for example a
future `height.from_storeys` listed together with `n_floors.from_height`).

### 4.4 The pipeline (`cim_wizard_2/pipeline/Snakefile`)

The Snakefile calls the same `resolve(config)` the API uses, at parse time, so
`snakemake --configfile run.yaml` works without the API.

| Rule | Output (inside `runs/<run_id>/`) | Does |
|---|---|---|
| `read_gateway_buildings` | `sources/gateway_buildings.parquet` | **read rule.** Pages `GET /api/v1/buildings` by bbox or gmlid. |
| `read_datalake` | `sources/{source}.parquet` | Pages `project_csv`, `census_zones`, `civic_addresses`, `urbem_catalogue` from the datalake gateway by the dataset ids in `config/sources.yaml`, clipped to scope; records each `dataset_id` and `manifest_id` read. |
| `run_step` | `features/{feature}/{step}_{method}.parquet` | Loads required features/sources and the previous step, runs one method on the still-null rows, sets `<feature>__method` on new values. Method params are rule `params`, so a param change reruns it. |
| `resolve_feature` | `features/{feature}.parquet` | Copies the last step of the chain. |
| `write_gateway` | `published/{feature}.json` | **write rule.** Sends non-null values in chunks to `PUT /api/v1/buildings/attributes` (dry run or upsert) and keeps the gateway's receipt. |
| `all` | goals' receipts, or goal features when `write: off` | |

`--cores` comes from `app1/config/compute.yaml` (same profile shape as
`env_info_modeler/config/compute.yaml`). Splitting a city-wide run by tile is later.

Since 2026-11-26 (§19, §23): every rule body calls the same step runner, which raises
exceptions and never calls `sys.exit`; `wildcard_constraints` are generated from the
catalogue; with the service, jobs go to the warm pool through `--executor cimw`, and without
it `--executor local` runs the same rules.

Since 2026-12-02 (§24.3): every rule's inputs and outputs are manifests; the data sits in the
step store, addressed by fingerprint.

### 4.5 The application layer (`cim_wizard_2/api/`, FastAPI)

| Route | Does |
|---|---|
| `GET /health` | |
| `GET /api/v1/calculators` | Catalogue: features, methods, requires, params, default order, writable. |
| `POST /api/v1/runs/draft` | `{goals, scope}` → a complete YAML with the default chains filled in (the "generate the YAML" step). |
| `POST /api/v1/runs/validate` | YAML → resolved steps in execution order, or the resolver's errors. |
| `POST /api/v1/runs` | YAML → `run_id`; writes `runs/<run_id>/run.yaml` and a queued run row. The supervisor (§9) starts it; the API never runs Snakemake itself. |
| `GET /api/v1/runs/{run_id}` | Status (queued, running, succeeded, failed, cancelled), finished steps, values filled per method. |
| `POST /api/v1/runs/{run_id}/cancel`, `/resume`, `/steps/{step}/retry`, `/steps/{step}/kill` | Task control (§9). |
| `GET /api/v1/runs/{run_id}/events` | Server-Sent Events: job states and metrics (§10). |
| `GET /api/v1/runs/{run_id}/dag` | The job graph (`snakemake --dag`) as JSON. |
| `GET /api/v1/runs/{run_id}/features/{feature}` | Results as GeoJSON (with footprint) or JSON, with the method column. |
| `GET /api/v1/runs/{run_id}/log` | Snakemake log. |
| `POST /api/v1/runs/{run_id}/publish` | Runs only the write rule, after a dry run was checked. |
| `GET /api/v1/object-types`, `GET /api/v1/pipelines` | Object types with their features by family; the pipeline library (§18). |
| `POST /api/v1/batches/validate` | Batch YAML → resolved entries, shared chains, or the errors (§19). |
| `POST /api/v1/scans` | Batch YAML → `scan_id`; a queued scan the supervisor runs (§20). `GET /api/v1/scans/{id}` returns capacity, workload and method profiles. |
| `POST /api/v1/plans` | `{batch, scan_id}` → a drafted plan with estimates and the reason for every choice (§21). |
| `PUT /api/v1/plans/{id}` · `POST /api/v1/plans/{id}/check` | Save the user's edit; check it and recompute the estimates. |
| `POST /api/v1/plans/{id}/preview` · `GET /api/v1/plans/{id}/preview` | Queue the task scan; read the preview: jobs cached, shared, new and grouped, with reasons and the estimate (§24.4). |
| `POST /api/v1/plans/{id}/approve` | Freeze the plan, its chunk list and the preview (hashes stored) and queue the batch run. Takes an `Idempotency-Key`. |
| `GET /api/v1/cache` · `GET /api/v1/jobs/dead` | Step store size and hit rates per method; dead jobs with their input keys, and a replay action (§24.5–§24.6). |
| `GET /api/v1/pool` · `PUT /api/v1/pool` · `POST /api/v1/pool/pause`, `/resume` | The shared worker pool (§9, §23): budget in use, queued and running jobs, I/O lanes and their breaker state; resize slots and MB; pause and resume claiming. |
| `POST /api/v1/runs/{run_id}/jobs/{job_id}/kill` | Cancel one queued or running job; the others go on. |

Data lives in the run folder (immutable Parquet per step). Run, job, event and metric rows
live in the service's own Postgres (§9, §10); the cimw executor plugin writes the job rows,
the cimw logger plugin writes Snakemake's events, and the pool records each job's cost (§23).

## 5. Getting the functions out of the notebooks

### 5.1 The extractor (`app1/tools/extract_notebook_functions.py`)

stdlib `ast` + `json`, one-time copy. For each notebook it collects top-level `def`s,
keeps the **last** definition of a name (what the kernel ran last), and writes them into
`cim_wizard_2/core/functions/<domain>.py` (`footprint`, `height`, `storeys`, `use`, `census`,
`address`, `archetype`, `roof`, `wall`) with `# source: <notebook> cell <n>` above each.
It reports, without fixing:

- shadowed definitions,
- free global names a function uses but does not define (`SNAP_M`, `BASEMENT_HEIGHT_M`,
  `engine`, …) — constants become method params from `config/calculators.yaml`,
- functions it skipped: `view_*`, `plot_*`, `*_figure` (they stay in notebooks),
- functions that read a DB or a file (`load_dsm_mosaic`, `connect_cim_database`,
  `read_cim_census`, `load_dtm`): their job becomes a read rule, not core.

After the copy is curated, the `.py` module is the source of truth and the notebooks import
from it. A later `--check` mode may flag a notebook function that has drifted.

### 5.2 Duplicates found (to be settled during curation)

- Inside `env_gdf.ipynb`: `reproject_footprints` (77, 80), `roof_mesh_from_dsm`
  (94, 100, 103), `roofprint_roof` (117, 120), `bdtre_use` (188, 191).
- Across notebooks: `get_dbgt_buildings`, `read_geojson_bbox`, `retrieve_torino_addresses`
  (env_gdf and address); `cuts`, `vertical_bands` (wall and torino_express).
- Four floor-string parsers: `_parsed_floor_count` (env_gdf 137), `leading_floor_count`
  (env_gdf 162), `storeys_from_raw` (torino_express 4), `story_count` (wall 39). Run all four on
  `numero_piani` of the project CSV; keep one, or keep two as separate methods only if they
  disagree on real rows.

## 6. The gateway write route (change in `citydb_gateway/`)

- `PUT /api/v1/buildings/attributes?dry_run=true|false`, header `X-API-Key` (value in the
  server `.env`, never in the repo). Body:
  `{run_id, attributes: [{gmlid, name, value, method}]}`, at most 5,000 rows per call.
- `name` must start with `cimw2_` and be in a list in gateway settings; SQL is
  parameterised, never built from the request.
- A second engine without `default_transaction_read_only`; the existing read engine stays
  read-only. One transaction per call: for each (building, name) delete the old
  `cityobject_genericattrib` rows, insert the value plus `<name>__method` and `<name>__run`.
- Response: rows written, gmlids not found. Dry run returns the same without committing.
- Delete-then-insert makes a repeated call safe: a job that crashed after the commit and runs
  again writes the same rows, never duplicates (the §23 test of a plain INSERT failed here).
- `POST /api/v1/buildings/attributes/count`, same key: `{run_id, name, gmlids}` → how many of
  those gmlids hold `name` from that run. One SQL count; the reconcile step (§19, §23) uses it
  to find receipts the 3DCityDB no longer backs.
- The DB role should be a writer limited to `cityobject_genericattrib` and its sequence.
- 3DCityDB v5 (`docker-compose.citydb5-torino.yml`) stores generic attributes in `property`.
  If the gateway moves to v5, only the gateway's SQL changes; cim_wizard_2 talks HTTP and
  does not.

## 7. What went wrong in cim_wizard_integrated_2026, and the answer here

Read from the frozen code on 2026-11-25.

| # | Problem in the frozen service | Where | Answer in cim_wizard_2 |
|---|---|---|---|
| P1 | Heavy pipelines run inside `async def` routes, blocking the event loop; 4 uvicorn workers each keep their own state | `app/api/pipeline_routes.py` (`/execute`, `/calculate_feature`) | The API never computes. It writes a run row and returns; a separate supervisor process runs it. |
| P2 | One mutable `DataManager` holds every feature, one DB session and the services, shared by a `ThreadPoolExecutor(max_workers=4)` | `core/data_manager.py`, `core/pipeline_executor.py:516` | Calculators are frozen dataclasses; steps exchange immutable Parquet files; no shared session. |
| P3 | Calculators hold the executor (`self.pipeline`, `self.data_manager`), so they cannot be pickled, sent to a process or tested alone | `calculators/base_calculator.py` | A calculator holds settings only; data in, data out. |
| P4 | 94 `except Exception` blocks in calculators log and return None; the pipeline goes on | `app/calculators/*.py` | A method either returns a frame (null where it has no answer) or raises. A raise fails that step, visibly. |
| P5 | Invented values: `DEFAULT_HEIGHT = 12.0`, OSM height guesses | `building_height_calculator.py`, `building_geo_calculator.py` | No constants. A fallback is an explicit method in the chain; every value carries its method. |
| P6 | One Celery task runs the whole chain; a crash restarts from zero; progress is "step n/total" | `tasks/heavy.py`, `jobs/service.py` | One Snakemake job per fallback step; outputs are cached; resume with `--rerun-incomplete`. |
| P7 | No cancel, no timeout, one worker (`-c 1`), no resource view | `docker-compose*.yml`, `celery_app.py` | Cancel, kill, retry and resume routes; per-step timeouts; CPU and memory sampled every 2 s. |
| P8 | Calculators imported by string from `configuration.json` (with a path-rewrite hack); `ALTER TABLE … ADD COLUMN` at startup | `core/pipeline_executor.py:146`, `core/config_sync.py` | An explicit registry tuple, checked by tests; no schema change at boot; writes only through the gateway route. |
| P9 | Hard-coded pool sizes; the whole scenario in RAM; OOM kills | `pipeline_executor.py:516`, memory note | Pool sizes from `config/compute.yaml`; Snakemake `mem_mb` scheduling; a memory watchdog cancels before the kernel kills. |

Added on 2026-11-26, from the user's critique, each checked in the frozen code:

| # | Problem in the frozen service | Where | Answer in cim_wizard_2 |
|---|---|---|---|
| P10 | Not based on CityGML. The working model is `cim_vector.cim_wizard_building` plus `cim_wizard_building_properties`, one column per feature (height, area, volume, n_people, …). The 3DCityDB is reached only at the end, by ORM inserts per building straight into its v4 tables. | `models/vector.py`, `calculators/citydb_mapper_calculator.py` | The 3DCityDB is the model. Buildings are read from it and results are written to it as generic attributes, both through citydb_gateway, keyed by gmlid. |
| P11 | No DB gateway. `CimWizardDataManager` (1,177 lines) mixes configuration, request context, the feature cache, ORM CRUD and raster SQL built with `text(f"… FROM {table_name}")`. Service URLs are hard-coded: `localhost:8002` and `localhost:8004` in `configuration.json`, `localhost:8000` in a route. | `core/data_manager.py`, `core/configuration.json`, `api/pipeline_routes.py:555` | Only adapters do I/O, over two gateways (citydb_gateway, datalake gateway), with URLs from the environment. |
| P12 | Orchestration only by POST. Six start routes (`/execute`, `/execute_explicit`, `/execute_predefined`, `/calculate_feature`, `/execute_complete_chain`, `/chainable`) take untyped `dict` bodies. The complete chain's order is a docstring inside a route. `/execute` returns values in the HTTP body; its "save to database" branch is `pass`. The predefined pipeline `milestone4_demographic` names `building_families`, which is not a configured feature (`building_n_families`), and nothing checks it before a run. | `api/pipeline_routes.py`, `core/configuration.json` | The pipeline is a YAML file. The same file runs from the UI, the API or `snakemake --configfile`. `validate` refuses an unknown name before anything is queued. |
| P13 | No batch processing. One request is one project boundary and one new scenario. One Celery worker (`-c 1`) on queue `heavy`. The whole scenario is held in memory. Several pipelines or areas cannot be submitted together. | `api/pipeline_routes.py`, `docker-compose.yml`, `tasks/heavy.py` | Batches of pipeline × scope entries, cut into chunks of whole census sections (§19). |
| P14 | Neither vectorised nor parallel. Height is two raster SQL queries per building, at the average of its vertices: 52,003 buildings make 104,006 round trips. The calculators have 14 `iterrows` loops. `ThreadPoolExecutor(max_workers=4)` over features is held back by the GIL on Python loops and shares one DB session. | `calculators/building_height_calculator.py:60`, `core/data_manager.py` (`query_raster_value`), `core/pipeline_executor.py:516` | Vectorised methods (pandas, shapely 2 arrays). Snakemake runs chunk jobs side by side. A loop-bound method splits over processes as its `@parallelizable` allows. The planner picks the mode per step (§21). |
| P15 | DB reads and writes are mandatory and slow. `upsert_building_properties_batch` runs one SELECT per building per property and writes one column per call. Five calculators write to the DB after their own step, so every pipeline does DB I/O between steps. | `core/data_manager.py:895`, `calculators/building_{area,volume,n_floors}_calculator.py`, `envelope_efficiency_calculator.py`, `fmu_assign_calculator.py` | The DB is touched only at the two ends of a chunk: one paged read, then one chunked attribute write per feature (≤ 5,000 rows per call, one transaction). Between steps, data stays in Parquet on local disk. |

## 8. Object model

Hexagonal: pure `core/` in the middle, I/O in `adapters/`, orchestration around them.

- **`BaseCalculator`** (`@dataclass(frozen=True)`), the template every calculator inherits:
  - class declarations: `feature`, `columns` (name → dtype and unit), `valid_range` per
    column, `writable`, `gateway_name` (`cimw2_<feature>`), `version`;
  - `settings`: method params merged from `config/calculators.yaml` and the run YAML,
    validated by pydantic at resolve time;
  - `methods()` and `describe()`: the catalogue entry and the JSON schema of the params, which
    the API and the React Flow palette read;
  - `run(method, todo, inputs) → StepResult`, final (the template method):
    1. keep the rows the previous step left null (`todo`);
    2. project the inputs to the columns the method `requires`;
    3. call the method directly, or through `parallel.Runner` when its declaration allows
       a split and the rows exceed `compute.yaml`'s minimum;
    4. check the output: exact columns and dtypes; a value outside `valid_range` becomes null
       and is counted, never clamped;
    5. add provenance: `<feature>__method`, `__run`, `__version`;
    6. return the frame and a `StepReport` (rows in, filled, still null, rejected, seconds).
  - `apply_step(previous, result)`: the fallback merge, fill nulls only.
- **`@calculator_method(requires, params, estimate=False)`** plus the repo's
  **`@parallelizable(split, merge, workload, split_arg, dedup_on)`** on each method. A
  subclass writes only its methods; it never logs, reads files or catches broad exceptions.
- **`Source`** (`read(scope) → frame`) and **`Sink`** (`write(frame, mode) → receipt`) in
  `adapters/`: citydb_gateway buildings; datalake datasets (project CSV, census zones, civic
  points, URBEM catalogue); gateway attributes, GeoParquet export. Only these do I/O, and only
  over HTTP: no local input path.
- **`Registry`** (explicit tuple of classes) → **`Resolver`** (run YAML → `Plan` of ordered
  `Step`s) → used by the API, the Snakefile and the UI alike.

## 9. Execution: Snakemake per batch, one shared pool (revised 2026-11-26, §23)

Until 2026-11-26 each batch had its own Snakemake scheduler and budget (L1 runs, L2 jobs). The
tests of §23 showed two schedulers that do not know each other, a new process per job and no
pause, so L1 and L2 now share one pool.

| Level | What runs in parallel | Who decides | Sized by |
|---|---|---|---|
| L1 batch | Several batches | `supervisor`: claims queued batches from Postgres (`FOR UPDATE SKIP LOCKED`), starts one Snakemake per batch in its own process group, with `--executor cimw --logger cimw`. Snakemake keeps the DAG and decides which jobs are ready; `--jobs` only caps how many it has queued at once. | `compute.yaml: max_runs` (Snakemake processes, about 100–300 MB each) |
| L2 job | Ready jobs of every batch | The **warm pool**: one server-wide budget of slots and MB. It claims a ready job only if its `threads` and `mem_mb` fit what is free, highest priority first, and forks a child per job. A job whose fingerprint is already stored is never queued; one whose fingerprint is queued or running for another batch is attached to that job (§24). Leases, retries, fair share and I/O lanes: §24.5. | `pool_control` (slots, MB), set from the scan of the supervisor container; resizable live |
| L3 data | Row batches or tiles of one step | `parallel.Runner` (ProcessPool for cpu, threads for io) per the method's `@parallelizable` | the job's `threads` |

**The pool** is its own single-threaded process in the supervisor container, started and
watched by the supervisor (the supervisor has threads; forking from a threaded process is not
safe). It imports geopandas, shapely and pyarrow once; each child inherits them, calls
`setsid()` and runs the step runner. A child never uses the parent's DB connection; the parent
records the job's state and cost (wall time, CPU time, max RSS from `wait4`).

Task control, all through the API, the supervisor and the pool:

- **cancel batch**: SIGINT to the Snakemake process group (tested: a signal to the Snakemake
  PID alone leaves its jobs running), and the batch's queued and running jobs are set to
  `cancel`; SIGKILL after a grace period; state `cancelled`.
- **kill one job**: its queue row is set to `cancel`; the pool kills that child's process group
  (its `parallel.Runner` workers included) and Snakemake sees the job fail; with
  `--keep-going` the other jobs finish.
- **pause, resume, resize the pool**: the `pool_control` row. Paused, no new job starts and
  running jobs finish; a new budget applies at the next claim.
- **retry a step**: delete that step's output and resume; I/O rules also get `retries: 2`.
- **resume**: reconcile (§23), then Snakemake on the same run folder with
  `--rerun-incomplete`; finished steps are not recomputed.
- **timeouts**: per job from the plan, enforced by the pool (it kills the child's process
  group; the job fails with reason `timeout`); per batch by the supervisor.
- **restart safety**: the supervisor heartbeats each batch. On a restart, a job left `running`
  whose child is gone is set `failed`, so Snakemake reports it; a batch whose Snakemake is gone
  is resumed or failed.

## 10. Monitoring

- **Live**: the supervisor samples with psutil every 2 s, per job process tree (the child pid
  from the queue row; summed per batch) and for the host (CPU, free RAM, load, free disk on
  `runs/`), into `cim_wizard_process.metrics`, a TimescaleDB hypertable with a retention
  policy (the CIM Wizard image is PostgreSQL 15 + PostGIS + TimescaleDB).
- **Per job**: the pool records wall time, CPU time and max RSS when the child ends, with the
  step report (rows in, filled, null). Snakemake's `benchmark:` is not run by an executor
  plugin, so the pool takes its place.
- **Events**: the cimw logger plugin writes Snakemake's own events (job info, started,
  finished, error, progress) into `events`; nothing parses log files.
- **Calibration**: the next run's `mem_mb` for a rule is its measured max RSS per 1,000 rows ×
  rows + 30 %, so the pool stops placing two big steps together.
- **Watchdog**: a job above 1.5 × its `mem_mb` is killed by the pool and fails with reason
  `memory`; when the host's free RAM falls below a floor, the pool stops claiming. The
  supervisor container's `mem_limit` is the hard stop.
- **Out**: Server-Sent Events `/api/v1/runs/{id}/events` (state + metrics) for the UI, and a
  Prometheus `/metrics` endpoint so Grafana can attach later.

## 11. React Flow UI

Possible, and the graph is not taken from Snakemake: the UI and Snakemake both read the same
`resolve()` output.

- **Editor**: palette from `GET /calculators`; one node per feature holding its ordered method
  chips (drag to reorder, toggle, params form from the JSON schema); edges are derived from
  `requires` and cannot be drawn by hand, so the user cannot build an impossible graph; goal
  and write flags per node; `validate` paints errors on nodes; YAML import/export round-trips.
- **Monitor**: the same graph expanded to steps; node colour = job state from SSE; badges for
  filled rows, seconds and max RSS; CPU/RAM chart; cancel, kill, retry and resume buttons;
  the pool's budget in use, with pause and resize.
- **Stack**: React 19 + Vite + TypeScript like `coesi-frontend-main_2026`, `@xyflow/react`
  with an ELK/dagre layout, in `ui/cim_wizard_2/`.

## 12. Parallel and vectorised, per method

| Method | Vectorised now | Split | Workload | Note |
|---|---|---|---|---|
| footprint `from_gateway` | – | spatial tiles, dedup on gmlid | io (threads) | paged HTTP per tile |
| area, perimeter, corners | yes (shapely 2 arrays) | none needed | cpu | |
| height, storeys, use, period, size class, volume | yes (column ops, regex, map) | none | cpu | microseconds per row |
| census zone (largest overlap) | yes (sjoin + overlay) | spatial blocks with whole sections | cpu | |
| people, families | yes (groupby per section) | none, or by section | cpu | shares need whole sections |
| address (nearest ≤ 30 m) | yes (sjoin_nearest) | spatial blocks, 30 m halo | cpu | |
| archetype (seeded sampling) | per archetype group | by archetype, seed per group | cpu | a split must not change the draws |
| wall classes (`cuts`, `vertical_bands`) | no (Python loop per edge) | spatial blocks, 0.5 m halo | cpu (processes) | the heaviest step |
| windows | yes (numpy repeat) | row batches | cpu | |
| gabled roofs, `planar_area` | no (loop per building) | row batches | cpu (processes) | can be vectorised later |
| CityGML writing | no (string per building) | row batches → part files, ordered concat | cpu + io | |
| DSM roofs (later) | no | spatial tiles, few workers | cpu, high RAM | RAM per worker in compute.yaml |

## 13. Options for the run queue (L1)

- **A. Supervisor + Postgres queue.** **Chosen.** One small process, the same image as
  the API, owns runs, process groups, sampling and the watchdog. It refuses multi-host
  workers out of the box (more supervisors on more hosts need shared storage) and a ready
  admin UI.
- **B. Celery + Redis, one task per run** (as before). It refuses clean cancellation of the
  Snakemake process tree (`revoke(terminate=True)` kills the worker child, not its children),
  and with `acks_late` a task longer than Redis's visibility timeout is delivered again.

## 14. Layout

```
env_info_modeler/app1/
  cim_wizard_2/
    core/        geometry.py  functions/<domain>.py  calculators/*.py  registry.py  resolver.py
    parallel/    contracts.py (@parallelizable)  runner.py (Runner)
    adapters/    sources/*.py  sinks/*.py  gateway_client.py  datalake_client.py
                 services/solar_client.py   # the only I/O
    pipeline/    Snakefile  step_runner.py (every rule body calls it)  manifests.py  reconcile.py
    cache/       fingerprint.py  stepstore.py  eviction.py  contracts.py (pandera schemas)
    planning/    batch.py (batch model, chains)  stage0.py  chunks.py  scanner.py  profiles.py
                 planner.py  plan_check.py  taskscan.py (dry run, classes, grouping, preview)
    supervisor/  queue.py  launcher.py  sampler.py  main.py
    pool/        main.py (warm parent, fork per job)  budget.py  lanes.py (I/O lanes, breaker)
                 leases.py  retry.py  watchdog.py
    plugins/     snakemake_executor_plugin_cimw/  snakemake_logger_plugin_cimw/   # installed with pip -e
    store/       models.py  migrations/   # schema cim_wizard_process: batches, scans, plans, runs,
                                          # jobs, pool_control, events, metrics, step_stats,
                                          # method_profiles
    api/         main.py  routers/{catalogue,batches,scans,plans,runs,control,pool,events,metrics}.py
  config/        calculators.yaml  sources.yaml  compute.yaml  runs/example_n_people.yaml
                 pipelines/{building_geometry,building_energy,building_demography}.yaml
                 batches/example_torino.yaml
  tools/         extract_notebook_functions.py
  tests/
  runs/  cache/  (gitignored; volumes in compose)
  Dockerfile  docker-compose.yml  requirements.txt  README.md
```

```
ui/                       # repo root, new
  cim_wizard_2/           # React 19 + Vite + @xyflow/react: editor and monitor
  (visualizer/ later)     # the Cesium client
```

Containers on eclab3: `cimw2-api` (port 8013), `cimw2-supervisor` (same image, other
command, `mem_limit`; it also runs the pool process), `cimw2-ui` (static build of `ui/cim_wizard_2/`) and the `runs/` volume.
They use the existing CIM Wizard database (schema `cim_wizard_process`), `citydb_gateway`
(:8012) and the datalake gateway (`datalake/api`, :8008).

## 15. Out of scope

- Writing geometry (roofs, walls, windows, new buildings) into the 3DCityDB, and the CityGML
  import job it needs.
- Buildings that are not in the 3DCityDB (DBGT WFS downloads, CSV rows without a gmlid).
- A cluster executor and multi-host supervisors.
- Auth, users and quotas on cim_wizard_2's own routes.
- Timeseries (schedules) and the 3DCityDB v5 dynamizer.
- Re-running the extractor over curated modules.

## 16. Decisions taken, and why (2026-11-25)

**Run queue: supervisor + Postgres, not Celery + Redis.**

| | Celery + Redis | Supervisor + Postgres queue |
|---|---|---|
| Moving parts | Celery workers, a Redis broker and a result backend | the Postgres that already runs and is backed up |
| Source of truth | task state in Redis and a job table in Postgres: the old service kept both (`celery_app.py`, `jobs/service.py`) | one set of tables: runs, jobs, events, metrics |
| Long runs | with `acks_late` (set in the old service), a task longer than Redis's visibility timeout, 1 h by default, is delivered again to another worker | a claim is a row lock (`FOR UPDATE SKIP LOCKED`); a 6-hour run is fine |
| Cancel | `revoke(terminate=True)` signals the worker child, not the Snakemake processes under it | the supervisor owns each run's process group and signals all of it |
| Crash | a lost worker leaves the task "started" | heartbeat age: re-adopt or fail |
| History for the UI | results expire (`result_expires`, 1 day by default) and cannot be joined | SQL: filter, join with metrics, keep history |
| What it is good at | thousands of small tasks a second across hosts | a few long runs at a time, and their jobs (since §23 the same Postgres queues them for the pool: about 900 for Torino, tens of claims a second at most); Snakemake decides which jobs are ready |

It refuses a multi-host worker fleet without shared storage, and very high task rates; neither
is needed.

**Run state store: schema `cim_wizard_process` in the CIM Wizard database.**

- It is already deployed on eclab3 (port 15432), and is PostgreSQL 15 + PostGIS + TimescaleDB:
  the metrics hypertable needs no new service.
- Run history sits next to the CIM data, so provenance questions are one query.
- Guard rails: a role that owns only `cim_wizard_process`; migrations touch only that schema;
  no other schema is ever altered (P8); a retention policy keeps metrics from growing without
  bound. It shares the server's load, which the 2 s sample rate keeps small.

**UI home: `ui/cim_wizard_2/` at the repo root.**

- One home for every front end: the pipeline editor now, the Cesium visualizer later, with
  shared tooling; the Python services stay free of front-end code.
- AGENTS.md's repo map gets a `ui/` line; until then the root rule says otherwise.

**Inputs through the datalake.** See §17.

## 17. Inputs through the datalake

- CSV, shapefiles and workbooks (project CSV, census zones, civic numbers, URBEM catalogue,
  schedules) are uploaded once with the datalake's ingest wizard. Each becomes a datasource
  with tags, CRS and footprint (`public.meta_table`), a manifest, and rows in
  `public.dw_features` (geometry EPSG:4326, `attributes` JSONB).
- cim_wizard_2 reads them through the datalake gateway (`datalake/api`, :8008):
  `GET /api/v1/datasources?tags=…` to find a dataset, then
  `GET /api/v1/datasources/{id}/features`. `config/sources.yaml` maps each source name to a
  dataset id; every run records the `dataset_id` and `manifest_id` it read.
- Why: one registry of sources with their CRS and footprint; provenance per run; no local paths
  inside containers; every service reads the same copy.
- Gap, measured in `datalake/api/main.py` on 2026-11-25: `/features` returns at most 10,000 rows,
  with no offset and no bbox. The project CSV alone has 70,509 rows. Slice D1 adds keyset
  paging and a bbox filter there and in `mongo_api/` (the datalake rule keeps both contracts
  identical).

## 18. City objects, feature families and the pipeline library (2026-11-26)

- **Object type.** Every calculator declares the CityGML class it computes for:
  `object_type = "Building"` in v1. The registry is keyed by (object type, feature). Later
  types reuse the same contract: `WallSurface` and `RoofSurface` (wall classes, windows,
  roofs), `SolitaryVegetationObject` (trees). A pipeline belongs to one object type.
- **Family.** A tag on each calculator, used by the UI palette and the pipeline library:
  - **geometric:** footprint (area, perimeter, corners), height, storeys, gross floor area,
    volume; later roofs, wall classes, windows;
  - **energetic:** use, construction period, TABULA size class, URBEM archetype, energy
    profile (U-values, window-to-floor ratio, air changes, internal loads, heating and cooling
    hours and power);
  - **demographic:** census section, people, families, address.
- **Pipeline library** (`config/pipelines/*.yaml`): a named, versioned goal set with its
  method chains and params, for one object type. A pipeline is a run YAML (§4.3) without a
  scope. v1 ships three:

  | Pipeline | Goals |
  |---|---|
  | `building_geometry` | `area_m2`, `perimeter_m`, `n_corners`, `height_m`, `n_floors`, `gross_floor_area_m2`, `volume_m3` |
  | `building_energy` | `building_use`, `construction_period`, `tabula_size_class`, `archetype_code`, the energy-profile columns |
  | `building_demography` | `census_section`, `n_people`, `n_families`, `address`, `address_confidence` |

  The UI edits a pipeline as a graph (§11) and saves it back to the library.

## 19. Batches and chunks (2026-11-26)

**The batch file** (written by the user, or built in the UI):

```yaml
batch: {name: torino_2026_11}
entries:
  - {pipeline: building_geometry,   scope: {city: torino}}
  - {pipeline: building_energy,     scope: {city: torino}, priority: 2}
  - {pipeline: building_demography, scope: {bbox: [7.674, 45.049, 7.690, 45.060]},
     overrides: {n_floors: {methods: [from_gateway_storeys, from_dbgt_floor_string]}}}
write: {target: citydb_gateway, mode: dry_run}     # or upsert, or off
plan: auto                                         # or the id of a plan the user edited
```

**Resolution.**

- Each entry resolves to steps (§4.3). A **chain id** is the hash of (feature, ordered methods,
  params, method versions).
- Two entries that need the same chain share its outputs, so `height` is computed once
  for all three entries above. Different chains for one feature (the third entry's
  `n_floors`) are two chains, stored side by side.
- A step runs on the buildings of a chunk that fall in the scope of at least one entry that
  needs its chain. Writes are filtered to each entry's own scope.

**Two stages: stage 0 in the scan, stage 1 in Snakemake** (revised 2026-11-26, §23: a
checkpoint hid every chunk job from the dry run, 2 jobs listed instead of 126).

- **Stage 0, once per city and gateway snapshot (§24.2), run by the scan job (§20), not by
  Snakemake:**
  - `read_index`: gmlid and footprint of every building of the city, paged.
  - `census_section`: the `CensusZoneCalculator`, vectorised over the whole scope (it is the
    grouping key, so it runs before chunking).
- **Cutting the chunks, once per city (§24.2):** sections ordered along a Hilbert curve of
  their centroids, then cut into fixed chunks of about `city_chunk_buildings` (2,000 for
  Torino). A batch takes the chunks that touch its scopes. Approve freezes the chunk list with
  the plan. (Until 2026-12-02 the planner cut chunks per batch; then no two batches could
  share work.)
- **Stage 1, per chunk, in Snakemake:** the Snakefile reads the frozen chunk list at parse
  time, so the DAG is static and the dry run lists every job. `read_chunk_sources` →
  `run_step` per fallback step → `resolve_feature` → `write_gateway` (per chunk and feature).
  `all` collects the receipts.

**Manifests everywhere, data in the step store** (§24.3, replacing "manifests at the two ends"
of 2026-11-26). Every rule reads and writes manifests `{"key", "rows", "sha", "schema"}`;
Snakemake compares them by checksum, so unchanged data reruns nothing. The data is Parquet in
the step store, by fingerprint. The write rule's receipt is its manifest, written only after
the gateway has committed.

**Why chunks are whole census sections.**

- People and families split a section's total over its buildings, so all of a section's
  buildings must be in one chunk.
- Neighbour methods (address within 30 m, wall classes) read a halo: the buildings of other
  chunks within the method's distance, read-only.

**Files.**

```
cache/index/<city>/<snapshot>/{buildings,census_section,chunks}.parquet  # stage 0, once per city and snapshot
cache/store/<key[:2]>/<key>.parquet                                     # every result, by fingerprint
runs/<batch_id>/plan.yaml, preview.json                                 # frozen at approve
runs/<batch_id>/chunks/{chunk}/sources/{source}.json                    # manifest: key, rows, sha, schema
runs/<batch_id>/chunks/{chunk}/features/{feature}@{chain}/{step}_{method}.json
runs/<batch_id>/chunks/{chunk}/features/{feature}@{chain}.json
runs/<batch_id>/chunks/{chunk}/published/{entry}.json                   # receipt after the commit: rows, sha, run
```

**Resume.** Finished chunks are kept. A resume may change modes, workers and concurrency; the
chunks are fixed per city, so they do not change. Before every run
and resume, the supervisor reconciles: a receipt whose rows the 3DCityDB does not hold (asked
through the gateway's count route, W1) is removed, so that write runs again.

## 20. The scan (2026-11-26)

The API queues a scan and the supervisor runs it. Two reasons:

- the capacity that matters is the supervisor container's, which may differ from the host's;
- a probe computes, and the API never computes (P1).

| Part | What it measures | From |
|---|---|---|
| Capacity | usable cores = min(`os.cpu_count`, cgroup `cpu.max`); RAM = min(physical, cgroup `memory.max`) minus what other processes use now; free disk on `runs/`; load average; the pool's budget and what its queued and running jobs reserve | `psutil`, `/sys/fs/cgroup`, `cim_wizard_process.pool_control` and `jobs` |
| I/O | rows per second for one page from citydb_gateway and from the datalake gateway; the gateways' connection limits (settings) | one timed page each |
| Workload | buildings per entry and in the union; input dataset sizes (manifests); fill rate of each source column (for example `year_of_construction` in 1,759 of 52,003 buildings), which gives the expected rows for every fallback step | gateway `/meta` and an index read, datalake manifests |
| Method cost | per method version: seconds per 1,000 rows, MB per 1,000 rows, fixed MB | `method_profiles` (median of past `step_stats`); else a **probe** on one sample chunk (about 500 buildings); else the method's declared `cost` (cheap, medium, heavy) |

The scan job also makes sure **stage 0** (§19) exists for the city and the current gateway
snapshot: if `cache/index/<city>/<snapshot>/` is there, it is reused; otherwise `read_index`,
`census_section` and the chunk cut run once.

Every number in the scan says where it came from (measured now, history, probe, declared).
The gateway has no count or light listing today: slice W3 adds
`GET /api/v1/buildings/index?bbox=` (gmlid, centroid, which columns are filled), keyset-paged.

## 21. The planner and the plan the user edits (2026-11-26)

The planner is deterministic rules, not a solver. Each decision carries its reason, and the UI
shows the reason next to the value.

| Decision | Rule |
|---|---|
| Cores, RAM budget | the shared pool's budget (§9): slots = usable cores, MB = 80 % of available RAM, both from the scan; the plan estimates with what the pool has free, and says so |
| Chunks | the city's fixed chunks (§24.2) that touch the batch's scopes; frozen at approve, so Snakemake gets a static list (no checkpoint). Parallel jobs per step = how many of its chunk peaks fit the RAM budget. A custom chunk size is allowed and shares nothing with other batches. |
| Grouping | consecutive cheap steps of a chunk in one job; heavy steps alone; one write job per chunk and entry (§24.4) |
| Mode per step | **vector**: one process on the whole chunk, for vectorised methods; **processes(k)**: `parallel.Runner` over a ProcessPool, for Python-loop methods over 30 s per chunk whose `@parallelizable` allows a split; **threads(k)**: read and write rules; **serial**: methods declared `SPLIT_NONE` |
| Rule resources | `threads` = k; `mem_mb` = fixed MB + MB per 1,000 rows × expected rows × 1.3; a timeout per job (3 × the expected time, at least 60 s); the pool packs jobs into its budget by these numbers |
| I/O | gateway page size; write calls of at most 5,000 rows; HTTP concurrency at most the gateway's limit |
| Order | entry `priority`, then the critical path first (Snakemake `priority:`, passed with each job; the pool claims by it across batches) |
| Estimates | wall time from a list-scheduling simulation of the DAG on the slots; peak RAM; per entry and per step |

**The plan** (`plan.yaml`, stored with its hash):

```yaml
plan: {batch: torino_2026_11, scan: s_0042, cores: 14, ram_budget_gb: 40}
chunks: {city: torino, version: c2k-v1, n_chunks: 26, unit: census_section, list: chunks.parquet, sha: 9c1e…}
preview: {jobs: 910, cached: 310, shared: 42, new: 558, jobs_after_grouping: 190}
steps:
  height.from_gateway_measured_height: {mode: vector, threads: 1, mem_mb: 600}
  address.from_civic_points:           {mode: vector, threads: 1, mem_mb: 1500, halo_m: 30}
  archetype.from_urbem_rules:          {mode: serial, threads: 1, mem_mb: 400, seed: 0}
io: {read_page: 1000, write_rows: 5000, http_concurrency: 4}
estimate: {wall_min: 11, peak_ram_gb: 23}
```

(Numbers here are an illustration, not a measurement of eclab3.)

**The user edits** cores, RAM budget, per-step mode, workers and `mem_mb`, grouping, I/O
concurrency, entry priorities and the write mode (and, with a warning, a custom chunk size). `POST /plans/{id}/check` refuses:

- the parallel jobs' `mem_mb` above the RAM budget;
- one job's `mem_mb` or `threads` above the pool's whole budget (the pool would never claim it);
- more threads than cores;
- a split for a method whose `@parallelizable` says `SPLIT_NONE`, or a halo below the
  method's distance;
- a chunk smaller than one census section;
- HTTP concurrency above the gateway's limit.

Then it recomputes the estimates; the preview (§24.4) shows what will run. Approve freezes the
plan, the chunk list and the preview; the run records their hashes.

**Learn.** Every finished job's cost, recorded by the pool (wall time, CPU time, max RSS,
rows), goes to `step_stats`. `method_profiles` is the
rolling median per method version, so the next scan plans from measurements. The UI shows
estimate against actual per step.

## 22. Services and their tasks (2026-11-26)

| Service | Tasks |
|---|---|
| 3DCityDB 4.4 (:65432) | Holds the CityGML city model (52,003 buildings, surfaces); keeps written results as `cimw2_` generic attributes with `__method` and `__run`. |
| citydb_gateway (:8012) | Reads: meta, buildings by bbox, gmlid or function, detail, surfaces, CityGML/CityJSON export, validation, visualisation. New: the attribute write route and its count route for reconcile (W1), the light index for scans (W3). The only way cim_wizard_2 reaches the 3DCityDB. |
| Warehouse + datalake gateway (:8008) | Keeps uploaded inputs as tagged datasets with manifests. Serves datasets with keyset paging and bbox (D1). The manifests give the scan its input sizes. |
| cim_wizard_2 API (:8013) | Catalogue, pipeline library, batch validate, scans, plans (draft, edit, check, approve), runs and control, the pool's controls, SSE events, Prometheus metrics. Writes rows; never computes. |
| Batch orchestrator: scanner, planner, task scan (`planning/`) | Measures capacity, I/O, workload and method cost; makes sure the city's stage 0 and fixed chunks exist; drafts and checks plans; the task scan fingerprints every job, finds cached and shared ones, groups cheap ones and builds the preview. Library code: the supervisor runs scans and task scans, the API runs the planner (rules only, milliseconds). |
| Supervisor (`cimw2-supervisor`) | Claims queued scans and batches; reconciles receipts with the 3DCityDB; starts Snakemake per batch in its own process group with `--executor cimw --logger cimw`; starts and watches the pool; heartbeat; psutil sampler; task control; moves the pool's job costs into `step_stats` and updates `method_profiles`. |
| Snakemake (per batch) | Builds the static DAG from the batch, the plan and its chunk list; decides which jobs are ready, what is done and what reruns; sees only manifests; groups cheap jobs; hands ready jobs to the cimw executor (which checks the step store first) and its events to the cimw logger; the dry run behind the preview; resume. Pinned at 9.27.2 with its interface packages. |
| Warm worker pool (`cimw2-pool`, in the supervisor container) | One budget of slots and MB for every batch; claims ready jobs that fit, by priority; forks a child per job (heavy libraries loaded once); attaches a job to an identical one already queued; pause, resize, cancel one job, timeouts, the memory watchdog; records wall, CPU and max RSS per job. `parallel.Runner` pools run inside a child. |
| `cim_wizard_process` (CIM Wizard DB :15432), the process and performance database | Tables: batches, scans, plans, previews, runs, jobs (also the pool's queue, with leases and attempts), pool_control, io_lanes, events, metrics (hypertable), step_stats, method_profiles, cache_entries, artifacts. The queues (`SKIP LOCKED`), the history, method costs (time, memory, CPU per method version), lineage. |
| Step store (`cache/` volume) | Content-addressed Parquet: the city index, source reads and every step result, by fingerprint; LRU within `store_gb`. |
| External feature services | Solar API (PV) on eclab3; later the electric grid generator. Called through `ServiceClient` adapters in their own I/O lanes (§24.8). |
| UI (`ui/cim_wizard_2`) | Pipeline editor, batch builder, scan and plan view with editing and check, the preview (cached, shared, new, grouped) with Approve and run, run monitor with the pool's controls and dead jobs, results and dry-run counts before publishing. |

## 23. Snakemake: drawbacks, tests and fixes (2026-11-26, adopted)

Tested with Snakemake 9.27.2 (the current release) on the workstation (12 cores, 15 GB), with SQLite
standing in for Postgres. The experiments and a prototype are in `.agents/plans/snakemake-prototype/`.
The user adopted the fixes on 2026-11-26. §6, §9, §10 and §19–§22 now follow them; in the
implementation plan, slices B2, C10, C11, R2, R3, M1, M2, S2, S3 and W1 changed, and slice E1 adds the
plugins and the pool.

**Inputs and outputs need not hold data.** Snakemake needs a path it can check: existence, mtime and,
up to `--max-checksum-file-size` (1 MB by default), a checksum. A rule may have no input (it reads the
DB) and its output may be a manifest `{"rows": n, "sha": h}`. Because small files are compared by
checksum, a rewritten manifest with the same bytes triggers nothing downstream; a new hash reruns the
jobs after it. (Since 2026-12-02 every rule uses manifests and the data sits in the step store:
§24.3.)

| Drawback | Seen in the test | Proposed handling | Status |
|---|---|---|---|
| State lives in files | rows of a chunk deleted in the DB → "Nothing to be done" | reconcile before each run: a manifest whose rows are not in the DB is removed | tested |
| A step that writes the DB can repeat | crash after the commit, before the manifest: the rerun's plain INSERT failed (IntegrityError) | one transaction per job; upsert on gmlid + attribute; manifest only after the commit | tested |
| Control only from outside | SIGINT to the Snakemake PID left its jobs running and outputs "incomplete"; SIGINT to the process group stopped everything cleanly | group signals; pause, resize and cancel one job through the executor plugin | tested, prototype |
| One budget per Snakemake process | two batches are two schedulers that do not know each other | every batch submits to one warm pool with one budget (slots, MB) | prototype |
| Shared outputs between runs | same folder: LockException; two folders: no lock, the same chain computed twice | the pool attaches a job to the one already queued for the same output files | prototype |
| A process per job | `script:` 0.65 s per job; `run:` 0.7 s (a whole Snakemake per job); 12 chunks × 3 steps on 3 slots: 22.8 s local vs 8.9 s pool (ideal 6.8 s) | warm workers fork per job: 17–24 ms | prototype |
| Checkpoints hide jobs | dry run with a checkpoint: 2 jobs; with a static chunk list: 126 | the planner cuts the chunks from the scan; Snakemake gets a static list (no `make_chunks` checkpoint) | tested |
| Generic rules are easy to get wrong | AmbiguousRuleException until `wildcard_constraints` were added | generate constraints from the catalogue; `snakemake --lint` in CI | proposed |
| A step that exits hangs | a `run:` block calling `sys.exit` hung its job | the step runner raises exceptions; a timeout per job in the pool | proposed |
| The API moves | v8 rewrote the Python API; executors and storage became plugins | pin snakemake 9.27.2 and its interface packages; use only the CLI and the plugin interfaces | proposed |

**Executor plugin `cimw` (prototype, 61 lines).** `run_job` inserts the job (rule, wildcards, params,
absolute outputs, threads, `mem_mb`, priority) into the queue table; `check_active_jobs` reads its state;
`cancel_jobs` marks it. The worker pool (53 lines) imports geopandas, shapely and pyarrow once, forks a
child per job, and claims a job only if its threads and MB fit the free budget; `control` holds
`paused`, `slots`, `mem_mb`. Snakemake keeps the DAG, resume, rerun triggers and the dry run; the pool
decides when a job runs. With this executor, `benchmark:` is not run, so the pool records wall time and
max RSS per job itself. Without the service, `--executor local` runs the same rules: each rule body
calls the same step runner. The pool levels L1 and L2 (§9) merge into one pool for all batches;
`--jobs` only caps how many jobs a Snakemake queues.

**Logger plugin `cimw` (prototype, 41 lines).** Writes Snakemake's events (job info, started, finished,
error, progress) into `events`, so the UI reads them instead of parsing logs.

**Prototype run** (`exp4/demo.sh`): batch A (12 chunks) and batch B (6 chunks needing A's height
chains) on one pool of 3 slots and 1,500 MB. B added no height job; a 3 s pause started no job; the
resize to 6 slots and 3,000 MB took effect live (2 jobs at once before, memory-bound; 6 after);
cancelling one job of B failed only that job, and resuming B ran only it. 47 jobs done, 1 cancelled,
reserved memory never above the budget; 183 logger events.

**Alternatives considered** (from documentation, not tested): an own scheduler on Postgres (full
control, but we rewrite DAG, resume and triggers and lose the CLI and SLURM), Dagster (closest idea,
but its UI and daemon duplicate ours; limits by counts), Prefect 3, DBOS, Nextflow, Airflow,
Argo/Flyte/Kubeflow (need Kubernetes), Ray/Dask (execution engines, not orchestrators), Snakemake +
single-node SLURM (global budget for free; three daemons, seconds per job).

**Differences from the prototype, built in slice E1:** Postgres (`FOR UPDATE SKIP LOCKED`) in place
of SQLite; each child calls `setsid()` so cancel and timeout kill its whole process group (the
prototype killed only the child); per-job timeouts and the memory watchdog in the pool; cost recorded
with `wait4`.

**Still open:** a storage plugin whose `exists()` asks the DB (not tested; the reconcile step covers
the same need for now); the plugins against Postgres (slice E1, in a test container) and on eclab3 (slice L1).

## 24. Task scan, preview, queues, cache and stability (2026-12-02, adopted)

The user asked on 2026-12-02 for three things: scan the tasks and batch similar ones; show the
process to the user, then run; a stable, professional data pipeline with queues and a cache.
This section adds them. It changes §4.4, §9, §19–§22 where they say otherwise.

### 24.1 A flaw it fixes

§9 and §23 said the pool attaches a job to an identical one of another batch by its output
files. That could never happen: each batch writes under `runs/<batch_id>/`, and each batch
cut its own chunks, so the same buildings sat in different chunks. Work is now identified by a
fingerprint (24.3) over fixed chunks (24.2), not by paths.

### 24.2 Fixed city-wide chunks

- Stage 0 (the building index and census sections) runs once per city and gateway snapshot,
  and its sections are cut once along a Hilbert curve into chunks of about
  `city_chunk_buildings` (2,000 for Torino: about 26 chunks). Chunk ids are stable and
  versioned: `torino/s<snapshot>/c2k-v1/c07`.
- A batch takes the chunks that touch its scopes. Steps run on whole chunks, so a few
  buildings outside the scope are computed too (border chunks only); writes stay filtered to
  each entry's scope.
- The planner no longer picks the chunk size: it sizes parallelism, mode and memory per step.
  A custom size is still possible (`chunks: custom`); the check warns that such a batch shares
  nothing with other batches.

### 24.3 Fingerprints, manifests and the step store

- **Fingerprint** of a job: sha256 of (rule, calculator, method, method version, params with
  the seed, chunk id, fingerprints of its inputs), built upstream to downstream like
  Snakemake's provenance hash. A source read's fingerprint is (source, version token, chunk):
  the datalake manifest id, or the gateway snapshot token from W3.
- **Snakemake sees only manifests** ("fake files"): every rule's inputs and outputs are
  `{"key", "rows", "sha", "schema"}`, well under 1 MB, so Snakemake compares them by checksum
  and a step that reproduces the same key reruns nothing downstream.
- **The data lives in the step store:** `cache/store/<key[:2]>/<key>.parquet`, write-once,
  content-addressed. A step loads its inputs by the keys in its input manifests, writes its
  result to the store, then its manifest. Inside a grouped job (24.4) steps hand frames to
  each other in memory and still store each result.
- **Why Parquet and not the database between steps:** P15. Database I/O between steps made the
  old service slow; a chunk's frame is a few MB of Parquet, read in milliseconds. Databases
  are reached at the ends only: sources through the gateways, results into the 3DCityDB
  through the write route, costs and state into `cim_wizard_process`.

### 24.4 The task scan, grouping and the preview

Between the plan draft and approval, the supervisor runs the **task scan** (seconds):

1. `snakemake -n` for the batch with the plan; the cimw logger plugin records every job with
   Snakemake's reason (missing output, params changed, input changed).
2. Each job gets its fingerprint and a class: **cached** (key in the store), **shared** (key
   queued or running for another batch), **new**.
3. **Grouping:** consecutive cheap jobs of one chunk (vector mode, expected under 2 s each) go
   into one Snakemake `group:`; the cimw executor runs a group as one pool job: one fork, the
   steps in order, frames passed in memory. Heavy steps (processes(k), over 30 s, or over
   25 % of the pool's MB) stay alone. Writes: one job per chunk and entry with all its
   features, in calls of at most 5,000 rows.
4. The estimate is recomputed without cached and shared jobs.

**The preview** (`POST /plans/{id}/preview`, then `GET`) shows the user, before anything runs:
jobs per class, per entry and per step; jobs before and after grouping; the reasons; which
batch a shared job waits for; the estimate. **Approve and run** freezes the plan, the chunk
list and the preview (hashes stored) and queues the batch.

`group:` with a custom executor is not tested yet: slice E1 tests it. If it fails, the
Snakefile emits one rule per fused segment, with one manifest output per step.

### 24.5 Queues: Postgres, hardened

The queues stay in Postgres (§16): hundreds to a few thousand jobs per batch and tens of
claims a second at most. Redis, RabbitMQ or Kafka would add a second source of truth without
need.

- **Queues:** `scans`, `batches` and `jobs`. A job row holds key, batch, rule, chunk, group,
  state (`ready`, `running`, `done`, `failed`, `dead`, `cancelled`), priority, threads,
  `mem_mb`, `io_lane`, attempts, `next_attempt_at`, `lease_owner`, `lease_until`,
  `error_class`, error.
- **Claim:** `FOR UPDATE SKIP LOCKED` on a ready job whose `next_attempt_at` has passed and
  whose threads, MB and lane slot fit what is free; ordered by priority, then the batch with
  the fewest running jobs (fair share), then age.
- **Wake-up:** `NOTIFY cimw_jobs` on insert; the pool `LISTEN`s, with a 1 s poll as fallback.
- **Leases:** the pool renews a running job's lease every 5 s; an expired lease (dead pool)
  puts the job back to `ready`, counted as an attempt.
- **Retries:** transient errors (HTTP 5xx, timeouts, lost connection, lost lease) retry with
  exponential backoff and jitter, at most 3 attempts; permanent errors (a data contract
  violation, a method exception) fail at once; an exhausted job goes to `dead`, listed in the
  UI with its input keys so it can be replayed. Snakemake sees only the final state.
- **I/O lanes:** one slot budget per gateway or service (`citydb`, `datalake`, `solar`, …),
  shared by every batch and set from its connection limit.
- **Circuit breaker:** after 5 transient errors in a row from one service its lane pauses, a
  health probe runs every 30 s, and the lane resumes by itself; compute jobs go on.
- **Idempotency:** `POST /scans`, `/runs` and `/plans/{id}/approve` take an `Idempotency-Key`;
  a batch is also keyed by hash(batch YAML, plan hash), so a resubmission returns the
  existing run.
- **Graceful shutdown:** on SIGTERM the pool stops claiming, running jobs get a grace period,
  and what is left returns to `ready`.

### 24.6 Cache layer

| Tier | Holds | Key | Reused by |
|---|---|---|---|
| City index | building index, census sections, chunk list | city, gateway snapshot, chunking version | every scan and plan of that city |
| Sources | a chunk's reads from the gateways | source, version token, chunk | every batch reading that chunk |
| Step store | every step's result | fingerprint (24.3) | every batch, every day, until evicted |
| Write ledger | receipts after the commit | chunk, feature, entry, run | resume and reconcile (§19) |

- **Lookup before the pool:** the cimw executor's `run_job` computes the fingerprint; a hit
  writes the manifest and reports success at once, so the job never reaches the pool; a key
  already queued or running is attached to that job.
- **Table `cache_entries`:** key, tier, method, chunk, rows, bytes, created, last used, hits,
  pinned by. The UI shows hit rates per method.
- **Eviction:** a size budget (`compute.yaml: store_gb`), least recently used first; never a
  key pinned by an active batch, never the latest result per (chain, chunk).
- **Snakemake's own cache, tested on 2026-12-02:** `cache:` with `--cache` works across
  folders (a second folder with the same input took the result without running; one changed
  input value missed), but it runs only inside the local executor (`executors/local.py`), it
  does not hash `run:` code, and it failed when the output folder did not exist yet. So the
  step store is our own, and under `--executor local` the step runner does the same lookup.

### 24.7 Stability

- **Data contracts:** a pandera schema per source (columns, dtypes, CRS, unique gmlid,
  allowed nulls) checked on read; outputs are checked by `BaseCalculator.run` (§8). A
  violation is a permanent error that names the column.
- **Atomic files:** write to a temporary name, fsync, rename; store entries are write-once.
- **Lineage:** table `artifacts`: key, tier, producing job, input keys, method, version,
  params hash, code version (git sha), rows, sha. A written attribute's `__run` leads back to
  every input that made it.
- **Disk:** `runs/` keeps only manifests and logs, with a retention period; the store has its
  budget; the pool stops claiming below a free-disk floor.
- **Determinism:** seeds are params, so part of the fingerprint; chunked equals unchunked (B2).
- **Migrations:** alembic, on schema `cim_wizard_process` only.
- **Observability:** JSON logs carrying batch id, job id and key; Prometheus metrics for queue
  depth and wait, cache hit rate, job time per method, errors per class, lane state.
- **Crash tests:** kill -9 the pool mid-job, kill the supervisor, a gateway answering 503 for
  60 s, a full disk, a Postgres restart. Each must end resumable, with no duplicate write.
- **Security:** an API key on control and write routes; the gateway write key only in the
  supervisor container.

### 24.8 External feature services

- An `ExternalCalculator` is a `BaseCalculator` (`kind = "external"`) whose methods call a
  service through an injected `ServiceClient` adapter, so the method holds no URL. The plan
  runs its jobs in that service's I/O lane, with retries and the circuit breaker, and the
  step store caches their results like any other step.
- **PV estimator:** the Solar API on eclab3 (GRASS/Actinia,
  `0micro_services/rest-grass-gis-solar-api-main`): rooftop PV area and yield per building.
  Its jobs are long, so the client submits and polls. Output names to be fixed in its slice.
- **Electric grid generator:** `0micro_services/grid` (Torino substations, their service
  areas, a topology study) is not a service yet; later it would take buildings and loads and
  return feeder assignments.
- Simulators and co-simulation (EUReCA, EnergyPlus, mosaik or HELICS) read the results from
  the 3DCityDB; they stay outside cim_wizard_2.

### 24.9 The architecture schema

`.agents/plans/cim-wizard-2-architecture/architecture.svg` (and `.png`, drawn by
`make_diagram.py` in the same folder): data sources, gateways and
external services, cim_wizard_2's core (application layer, batch orchestrator, pipeline
orchestrator, execution, utilities), the feature calculators with their methods, and the
clients.

## 25. Coverage-aware methods, more city objects and a Kafka event bus (2026-12-02)

### 25.1 The case

The user's sketch of 2026-12-02: height has four methods (a fixed 12 m, DSM 50 cm, DSM 10 cm,
the municipality's heights). Their data cover different areas: no DSM everywhere, DSM 50 cm
over a large rectangle, DSM 10 cm over a smaller rotated tile, municipal heights over most of
the comune. A study area crosses all of them, and the same batch also holds trees, relief and
street lamps. The batch orchestrator must give each chunk the methods its data allow, and size
the work to the server.

### 25.2 What the architecture already handled, and what it lacked

- **Handled:** the fallback chain per feature, with the method recorded per value (§4.3);
  fixed chunks (§24.2); the task scan and preview (§24.4); the pool budget (§9); the cache (§24.6).
- **Lacked:**
  1. methods did not say where their data exist;
  2. rasters had no access path (the datalake gateway serves features);
  3. chunks of 2,000 buildings leave a 28-slot pool idle on a 10,000-building study area;
  4. only buildings had calculators;
  5. a constant height was banned outright (P5);
  6. there was no event bus.
- §25.3–§25.8 add them.

### 25.3 Coverage-aware methods

- Every datalake source carries its **coverage**: the valid-data outline for a raster, the
  extent of a vector dataset, plus resolution, acquisition date and version.
- A method declares the source that bounds it: `@calculator_method(..., coverage="dsm_10cm")`
  (by default, the intersection of its required sources' coverages).
- The scan intersects every chunk with every coverage.
- The task scan builds each chunk's **effective chain**:
  - a method whose coverage misses the chunk gets no job;
  - in a partly covered chunk, the method runs only on the objects inside its coverage
    (a footprint at least 90 % covered, a param) and leaves the rest null for the next method.
- **Default height chain, by quality:** `from_dsm_10cm` → `from_dsm_50cm` → `from_municipal`
  (the DBGT `altezza_edificio`) → `constant_12m`. The user may reorder it.
- **The three chunk classes of the sketch:** inside the 10 cm tile, 4 methods; inside 50 cm
  only, 3; outside any DSM, 2 (municipal, constant).
- **Constants:** allowed only as an explicit last method marked `estimate=True`. The value
  carries `height__method = constant_12m`, and the UI and the preview count estimates
  separately. P5 still holds: no hidden default. This changes the 2026-11-25 rule "no
  constant defaults" to "constants only as an explicit, labelled last method".

### 25.4 Raster sources

- **Storage and access:** DSM 10 cm, DSM 50 cm and the DTM are Cloud-Optimized GeoTIFFs in the
  warehouse's MinIO, registered in the datalake with their coverage. The datalake gateway gives
  short-lived signed URLs (slice D3). The `RasterSource` adapter reads only a chunk's window plus
  a halo, with HTTP range requests (GDAL `/vsicurl/`).
- **Sharing a window:** the source cache tier keeps that window, so the tree, lamp, roof and
  relief jobs of the chunk reuse the building pipeline's read.
- **Heights from the DSM** (nDSM = DSM − DTM):
  - building: the 95th percentile over the footprint shrunk 0.5 m from its edges;
  - tree: the maximum within the crown radius;
  - lamp: the maximum within 0.5 m of the point, 10 cm only.
- **Cost:** 10 cm has 25 times the pixels of 50 cm. Method profiles are per (method,
  resolution); a DSM 10 cm step runs as processes(k) over tiles of the chunk (L3).

### 25.5 Chunks sized by the server

- Fixed chunks get two nested levels:
  - **L1**, about 2,000 buildings;
  - **L2**, about 500 buildings, nested in L1.
  Both are made of whole census sections, with stable ids.
- The planner takes the finer level when the coarser one gives fewer heavy jobs than twice the
  pool's slots. Cache reuse works between batches at the same level.

### 25.6 More city objects in one batch

| Object type | Calculators (methods in fallback order) | In 65432 today |
|---|---|---|
| Building | footprint; height (DSM 10 cm, DSM 50 cm, municipal, 12 m estimate); storeys; volume; roof slope, aspect and type (DSM; roof geometry later) | 52,003 buildings |
| SolitaryVegetationObject | height (DSM canopy, census class); crown diameter (DSM, census); species (census) | street trees with phenology Dynamizers |
| CityFurniture (street lamps) | height (DSM 10 cm, class default as estimate); mount type (OSM, class) | 51,090 lamps (833 OSM, the rest estimated) |
| ReliefFeature | a grid per chunk from the DTM, with a vertical accuracy attribute; writing geometry needs the import job (later) | relief in use for vertical placement |

- **Pipelines:** `building_geometry`, `building_roof`, `vegetation`, `street_lighting`,
  `relief`.
- **Chunks:** trees and lamps belong to the chunk whose sections contain them; a relief tile is
  the chunk outline plus a halo.
- **Gateway:** citydb_gateway needs read and index routes for vegetation and city furniture
  (slice W4), as W3 adds for buildings.

### 25.7 The scenario on eclab3

**eclab3, measured on 2026-12-02:** 32 vCPU (Xeon Skylake), 125 GB RAM with 114 GB available,
load 1.2 (the 3DCityDB container keeps one core busy), 108 GB free disk. By §21's rule the pool
gets **28 slots and 90 GB**.

**Simulation** (`.agents/plans/cim-wizard-2-architecture/flow_video/scenario.py`). The coverage
follows the sketch; the counts and job times are assumptions.

| | Result |
|---|---|
| Objects | 10,000 buildings, 20,000 trees, 9,800 lamps (scaled from 51,090 city-wide), relief |
| Chunks | 20 L2 chunks (L1 would give 5): 6 with the 4-method height chain, 10 with 3, 4 with 2 |
| Steps → jobs | 462 steps → 358 jobs after grouping (40 groups hold 144 cheap steps); 14 DSM 10 cm reads and heights not created |
| Cache, sharing | 26 jobs cached from an earlier batch over the west chunks; 3 roof jobs shared with a concurrent PV batch |
| Run | 5.4 min (6.4 min without the cache); 28 of 28 slots busy at the peak; at most 23.6 GB of the 90 GB budget; one transient 503 from the datalake gateway paused its lane for 30 s, and the job was retried |
| Height by method | DSM 10 cm 1,544 · DSM 50 cm 5,260 · municipal 2,854 · 12 m estimate 342 |
| Trees, lamps | trees: DSM 15,627 · census 4,373; lamps: DSM 10 cm 1,637 · class default 8,163 |

A study area of this size uses eclab3 for minutes and about a quarter of its memory, so the pool
can run it beside other batches.

### 25.8 Kafka: the event bus, beside the Postgres queue

At the user's request (2026-12-02) Kafka joins as the **event bus**. Postgres keeps the state and
the job queue; §24.5 stands for the queue.

- **Why not as the job queue:** the pool claims a job only if its threads, MB and lane fit; it
  renews leases, orders by priority and fair share, and retries one job with backoff. Kafka
  delivers by partition offset to consumer groups, with no per-message lease or fit-based claim,
  so a scheduler would have to be rebuilt on top of it.
- **Deployment:** Apache Kafka 4.x in KRaft mode (no ZooKeeper), one broker on eclab3 to begin
  with (about 1–2 GB of RAM), a compose service `cimw2-kafka`.
- **Topics** (partition key in brackets):
  - `cimw.batches` (batch): submitted, scanned, previewed, approved, finished;
  - `cimw.jobs` (batch): queued, started, finished, failed, cached, dead;
  - `cimw.metrics` (host): the 2 s samples;
  - `cimw.results` (object type): a feature published for chunks, with run id and counts;
  - `datalake.datasets` (dataset): uploaded or updated, with its coverage;
  - `citydb.changes` (object type): writes and imports, with the new snapshot token.
- **Producing:** a transactional outbox. The API, supervisor and pool write an `outbox` row in
  the same transaction as the state change; a relay in the supervisor publishes it with an
  idempotent producer and marks it sent. Delivery is at least once; consumers dedupe by event id.
- **Consuming:**
  - the API's SSE reads `cimw.jobs` and `cimw.metrics`, with no Postgres polling;
  - the cache invalidator reads `datalake.datasets` and `citydb.changes`. A new DSM tile marks
    the affected chunks' source and step entries stale, and the next preview shows them as
    "input changed";
  - outside consumers: the Cesium layer builder (rebuilds the 3D Tiles of changed chunks), the
    Solar API (PV for new roofs), simulators, Grafana.
- **Retention:** 7 days for jobs and metrics, 30 days for batches, results and datasets.
  Postgres stays the archive.

### 25.9 Slices

New: V1 (coverage-aware methods), V2 (raster sources and DSM methods), V3 (trees, lamps and relief
calculators), N1 (Kafka event bus), D3 (datalake rasters and signed URLs), W4 (gateway routes for
vegetation and city furniture). Changed: B2 (two chunk levels), C3 (constant methods marked as
estimates). The video `.agents/plans/cim-wizard-2-architecture/flow_video/` shows this scenario
layer by layer.
