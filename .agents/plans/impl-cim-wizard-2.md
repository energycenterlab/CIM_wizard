# Implementation: cim_wizard_2

The architecture is in `arch-cim-wizard-2.md`.

**Roles**

- **Builder:** Claude.
- **Reviewer:** Gemini through the Antigravity CLI (`agy`), on a snapshot without `.env`.
  One review per slice in `env_info_modeler/app1/docs/reviews/<slice>-gemini.md`.

**Where a slice can run**

- **Offline** slices use only files tracked in git and recorded gateway responses. They can run
  in a cloud session, once `citydb5-torino-stack` is pushed (it is 7 commits ahead of `main`,
  and `main` has neither `citydb_gateway/` nor these plans).
- **Server** slices reach 130.192.238.11. They run in a local session on this machine, and
  each one waits for the user's go-ahead.

**Needed before C10:** Snakemake in the `webgis` env (Python 3.11.13, so it qualifies), pinned
as tested on 2026-11-26 (arch §23): `snakemake==9.27.2`,
`snakemake-interface-executor-plugins==9.4.0`, `snakemake-interface-logger-plugins==2.1.0`,
`snakemake-interface-common==1.23.0`, `snakemake-interface-storage-plugins==4.4.1`. Check
`pip install --dry-run` first, so nothing pinned in `webgis` is upgraded. Only the CLI and the
plugin interfaces are used, never Snakemake's internal Python API.

## Service slices

Paths are relative to `env_info_modeler/app1/` unless stated.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| C1 | The extractor copies every top-level `def` of the six `core_logic` notebooks into draft `cim_wizard_2/core/functions/<domain>.py`, keeping the last definition, with `# source: <notebook> cell <n>`. Its report lists shadowed definitions, free global names, skipped `view_*`/`plot_*`/`*_figure`, and functions that read a DB or a file. | `tools/extract_notebook_functions.py`, `tools/extraction_report.md`, `cim_wizard_2/__init__.py`, `cim_wizard_2/core/__init__.py`, `cim_wizard_2/core/functions/`, `requirements.txt`, `.gitignore`, `README.md` | professional design | Every `def` in the six notebooks is either in exactly one module or in the report's skipped list, and `python -m compileall cim_wizard_2` passes. | — | offline |
| C2 | `core/geometry.py`: 4326 ↔ 32632, area, perimeter and corner count of a footprint. `FootprintCalculator.from_gateway` maps a gateway FeatureCollection onto the footprint columns. | `cim_wizard_2/core/geometry.py`, `cim_wizard_2/core/functions/footprint.py`, `tests/fixtures/gateway_buildings_*.json`, `tests/test_geometry.py` | professional design | On the recorded `b_0` response, the footprint area is within 1% of the gateway's GroundSurface area (482.89 m²). | C1 | offline |
| C3 | `BaseCalculator` (frozen dataclass), `@calculator_method(requires, params)`, the pure `apply_step(previous, result, method)` that fills only nulls and sets `<feature>__method`, `registry.py`, and `FootprintCalculator` + `HeightCalculator` on that contract. | `cim_wizard_2/core/calculators/{__init__,base_calculator,footprint_calculator,height_calculator}.py`, `cim_wizard_2/core/registry.py`, `cim_wizard_2/core/functions/height.py`, `config/calculators.yaml`, `tests/test_calculators_height.py` | professional design | On a fixture where `b_1` has no `measured_height` but has `altezza_edificio`: `b_0` keeps the gateway value with method `from_gateway_measured_height`, `b_1` gets `from_dbgt_altezza`, a building with neither stays null, and the calculator instance is unchanged. | C2 | offline |
| C4 | Storeys, use, period, TABULA size class and volume calculators. The four floor-string parsers run on `numero_piani` of the project CSV; one is kept (two only if they disagree on real rows) and the comparison goes in the module docstring. | `cim_wizard_2/core/functions/{storeys,use,period}.py`, `cim_wizard_2/core/calculators/{storeys,use,period,size_class,volume}_calculator.py`, `cim_wizard_2/core/registry.py`, `config/calculators.yaml`, `tests/test_calculators_attributes.py` | professional design | A fixture of CSV rows gives the documented storey count per kept parser; `from_height` runs only when listed and only on rows the earlier methods left null. | C1, C3 | offline |
| C5 | Census zone and address calculators. | `cim_wizard_2/core/functions/{census,address}.py`, `cim_wizard_2/core/calculators/{census_zone,address}_calculator.py`, `cim_wizard_2/core/registry.py`, `tests/test_calculators_census_address.py` | professional design | On a fixture of three sections and their buildings, each building gets at most one section, and every address confidence is in [0, 1]. | C1, C3 | offline |
| C6 | People and families calculators (new logic): a section's `P1` / `PF1` split over its residential buildings by gross floor area. The read rule (C10) loads whole sections that touch the scope, so a share does not depend on the bbox. | `cim_wizard_2/core/functions/population.py`, `cim_wizard_2/core/calculators/{people,families}_calculator.py`, `cim_wizard_2/core/registry.py`, `tests/test_calculators_population.py` | professional design | For a section fully inside the fixture, the building `n_people` values sum to its `P1`; a section with null `P1` gives null, not zero. | C4, C5 | offline |
| C7 | Archetype calculator over the URBEM catalogue, seeded. | `cim_wizard_2/core/functions/archetype.py`, `cim_wizard_2/core/calculators/archetype_calculator.py`, `cim_wizard_2/core/registry.py`, `tests/test_calculators_archetype.py` | professional design | The same seed gives identical output twice; another seed changes it. | C4 | offline |
| C8 | `resolver.py`: the run-YAML pydantic model, `resolve(config)` → ordered steps, and `draft(goals, scope)` → a full YAML with default chains. | `cim_wizard_2/core/resolver.py`, `config/runs/example_n_people.yaml`, `tests/test_resolver.py` | professional design | `draft(["height"])` lists the footprint step before both height steps; a YAML with a cycle is refused and names both features; an unknown method is refused. | C3 | offline |
| C9 | `adapters/gateway_client.py` and `adapters/datalake_client.py` on httpx: gateway buildings by bbox or gmlid with paging, attributes in chunks of 5,000; datalake datasets by id, paged, `attributes` JSONB flattened to columns, each read recorded with its `dataset_id` and `manifest_id`. | `cim_wizard_2/adapters/`, `tests/test_gateway_client.py`, `tests/fixtures/` | development | With `httpx.MockTransport` on recorded pages: a two-page bbox gives every feature once; 12,001 attributes make three PUT calls. A `-m live` test reads `b_0` from :8012. | — | offline (live test: server) |
| C10 | Snakefile with `read_gateway_buildings`, `read_datalake`, `run_step`, `resolve_feature` and `all`. Every rule body calls `step_runner.run(spec)`, which raises exceptions and never calls `sys.exit`. Read rules write Parquet plus a manifest `{rows, sha}`, and steps take the manifest as input. `wildcard_constraints` are generated from the catalogue. Runs live in `runs/<run_id>/`; `--executor local` and `--cores` from `config/compute.yaml` here (the pool comes in E1). | `cim_wizard_2/pipeline/`, `config/sources.yaml`, `config/compute.yaml`, `requirements.txt`, `tests/test_pipeline.py`, `tests/fixtures/` | development | With `sources/` pre-seeded from fixtures, `snakemake -n` lists no read jobs and the height steps in YAML order; a real run writes `features/height.parquet` with the method counts of C3's check; rerunning a read whose data is unchanged reruns no step; `snakemake --lint` reports nothing. | C8, C9 | offline |
| C11 | The `write_gateway` rule and its `publish(frame, client, mode)` function: skip nulls, send value and method, keep the receipt (rows, sha, run) in `published/{feature}.json` only after every call has returned. `reconcile(run_dir, client)` removes receipts whose rows the gateway's count route does not confirm. | `cim_wizard_2/pipeline/`, `tests/test_publish.py`, `tests/test_reconcile.py` | development | MockTransport: null rows are never sent, `dry_run` sends `dry_run=true`, and the receipt counts match the response; a crash after the last PUT leaves no receipt, and the rerun sends the same rows; a count below the receipt's makes `reconcile` remove it and `snakemake -n` list that write again. | C10, W1 | offline |
| C12 | FastAPI app: `/health`, `GET /api/v1/calculators`, `POST /api/v1/runs/draft`, `POST /api/v1/runs/validate`. | `cim_wizard_2/api/{__init__,main}.py`, `cim_wizard_2/api/routers/calculators.py`, `cim_wizard_2/api/routers/runs.py`, `tests/test_api_catalogue.py`, `/.claude/launch.json` | development | TestClient: the YAML from `draft` for `n_people` passes `validate`; an unknown feature returns 422. | C8 | offline |
| C13 | Run routes: create (queued row only), status, DAG, feature results, log, publish. | `cim_wizard_2/api/routers/runs.py`, `tests/test_api_runs.py` | development | TestClient with a supervisor started in the test: create, poll until `succeeded`, and the feature route returns GeoJSON with `height__method`. | C10, C11, C12, R2 | offline |
| C14 | Dockerfile and compose: `cimw2-api` (8013), `cimw2-supervisor` (same image, `mem_limit`, runs the pool process too), `cimw2-ui` (static build of `ui/cim_wizard_2/`), `runs/` volume; CIM Wizard DB, citydb_gateway and datalake gateway URLs from env. | `Dockerfile`, `docker-compose.yml`, `/ui/cim_wizard_2/Dockerfile`, `.env.example`, `README.md` | development | `docker compose config` passes, the images build, `/health` answers and a fixture run succeeds through the supervisor. | C13, R3, M1 | local (needs Docker) |

## Run, monitoring and UI slices (arch §8–§12, revised by §23 on 2026-11-26)

Paths are relative to `env_info_modeler/app1/`.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| P0 | `@parallelizable` contract and `parallel.Runner` (row batches, spatial tiles, spatial blocks with halo; concat and concat-dedup merges), sized from `compute.yaml`. | `cim_wizard_2/parallel/`, `config/compute.yaml`, `tests/test_runner.py` | professional design | On a fixture, a split run of `vertical_bands`-style neighbour work equals the sequential call, edges included. | C3 | offline |
| R1 | Run store: schema `cim_wizard_process` in the CIM Wizard database (runs, jobs, events; metrics as a TimescaleDB hypertable with retention), with migrations that touch only that schema. | `cim_wizard_2/store/`, `tests/test_store.py` | professional design | Two claimers on one queued run: exactly one gets it (`SKIP LOCKED`). | — | offline (TimescaleDB test container) |
| R2 | Supervisor: claim a batch, reconcile, launch Snakemake in its own process group with `--executor cimw --logger cimw`, start and watch the pool process, heartbeat, finish; `max_runs` from `compute.yaml`. | `cim_wizard_2/supervisor/{queue,launcher,main}.py`, `tests/test_supervisor.py` | development | Three queued fixture batches with `max_runs: 2`: two run at once, the third waits, all three succeed; the two that share a chain compute it once. | R1, C10, C11, E1 | offline |
| R3 | Task control: cancel a batch (group SIGINT, its jobs set `cancel`), kill one job, pause, resume and resize the pool, retry a step, resume (reconcile first), timeouts; routes in `control.py` and `pool.py`. | `cim_wizard_2/supervisor/`, `cim_wizard_2/api/routers/{control,pool}.py`, `tests/test_control.py` | development | Cancel mid-run leaves no process of the batch alive, pool children included, and no incomplete output; resume finishes without recomputing done steps; killing one job fails only that job; with the pool paused no job starts. | R2, C13 | offline |
| M1 | Sampler (psutil, 2 s, per job process tree, summed per batch); the pool's per-job costs (wall, CPU, max RSS) into `step_stats`, in place of `benchmark:` files; SSE `/events` from the logger plugin's rows, and `/metrics`. | `cim_wizard_2/supervisor/sampler.py`, `cim_wizard_2/api/routers/{events,metrics}.py`, `tests/test_metrics.py` | development | During a fixture run the SSE stream carries the logger plugin's state changes and RSS > 0; each finished job has a `step_stats` row with wall time and max RSS. | R2 | offline |
| M2 | Memory watchdog in the pool (a job above 1.5 × its `mem_mb` is killed; low host RAM stops claiming) and `mem_mb` calibration from past `step_stats`. | `cim_wizard_2/pool/watchdog.py`, `cim_wizard_2/planning/profiles.py`, `tests/test_watchdog.py` | development | A step that allocates past 1.5 × its `mem_mb` fails with reason `memory` while the batch's other jobs go on; the next plan's `mem_mb` for that step follows the measured max RSS. | M1, E1 | offline |
| E1 | The Snakemake plugins and the warm pool (arch §9, §23), ported from `.agents/plans/snakemake-prototype/exp4` to Postgres: `snakemake_executor_plugin_cimw` (job rows with threads, `mem_mb`, priority, absolute outputs; attach to an identical queued job; state checks; cancel), `snakemake_logger_plugin_cimw` (events rows), and the pool process (one budget of slots and MB, claim by priority with `FOR UPDATE SKIP LOCKED`, fork per job, `setsid` per child, pause, resize, cancel, per-job timeout, wall, CPU and max RSS from `wait4`). | `cim_wizard_2/plugins/`, `cim_wizard_2/pool/`, `cim_wizard_2/store/` (jobs columns, `pool_control`), `tests/test_pool.py` | professional design | The prototype's demo, rerun on Postgres with two fixture batches: B adds no job for A's shared chains; a pause starts nothing; a resize takes effect at the next claim; reserved MB never exceed the budget; killing one job (with a `parallel.Runner` child) leaves no process of it and fails only it; resuming B runs only that job; a job past its timeout fails with reason `timeout`; same batch on 3 slots within 1.5 × the ideal time. | R1, C10 | offline (Postgres test container) |
| U1 | UI editor: palette from `/calculators`, feature nodes with method chips, derived edges, params form, validate, YAML import/export. | `/ui/cim_wizard_2/` | development | Vitest: the draft for `n_people` renders its nodes and edges; reordering two methods changes the exported YAML only in that feature. | C12 | offline |
| U2 | UI monitor: step graph coloured from SSE, badges, CPU/RAM chart, control buttons, the pool's budget in use with pause and resize. | `/ui/cim_wizard_2/` | development | Against a recorded SSE stream, nodes change colour in order and the cancel button calls `/cancel`. | U1, M1, R3 | offline |

## Batch, scan and plan slices (arch §18–§21, added 2026-11-26)

Paths are relative to `env_info_modeler/app1/`.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| B1 | Batch model: object type and family on every calculator; the pipeline library (`building_geometry`, `building_energy`, `building_demography`); batch YAML → entries → chains with chain ids; shared chains. | `cim_wizard_2/planning/{__init__,batch}.py`, `cim_wizard_2/core/calculators/`, `config/pipelines/`, `config/batches/example_torino.yaml`, `tests/test_batch.py` | professional design | The example batch gives one `height` chain shared by its three entries and two `n_floors` chains; an entry naming an unknown pipeline is refused. | C8 | offline |
| B2 | Stage 0 as library code run by the scan (`read_index`, `census_section`); `cut_chunks` (whole sections along a Hilbert curve) for the planner; a Snakefile that reads the frozen chunk list at parse time (no checkpoint), stage 1 per chunk, writes per chunk and entry; halo reads for neighbour methods. | `cim_wizard_2/planning/{stage0,chunks}.py`, `cim_wizard_2/pipeline/`, `tests/test_chunks.py`, `tests/fixtures/` | professional design | On a fixture of five sections cut into two chunks: no section is split, every feature equals the unchunked run's, address and people included, and `snakemake -n` lists every job of both chunks. | B1, C10, C5, C6 | offline |
| S1 | Scanner: capacity from psutil and cgroup v2 (`cpu.max`, `memory.max`), memory reserved by running batches, free disk, one timed page per gateway, workload counts and column fill rates. | `cim_wizard_2/planning/scanner.py`, `tests/test_scanner.py` | development | In a container started with `--cpus 2 --memory 2g`, the scan reports 2 cores and at most 2 GB; with MockTransport, fill rates match the fixture. | C9 | offline (container check: local) |
| S2 | Method profiles: the pool's job costs in `step_stats`, `method_profiles` as the rolling median per method version, and the probe on one sample chunk. | `cim_wizard_2/planning/profiles.py`, `cim_wizard_2/store/`, `tests/test_profiles.py` | development | After three fixture runs the profile equals the median of their `step_stats` rows; a method with no history gets a probe value, marked as such. | R1, M1, B2 | offline |
| S3 | Planner and plan check: the rules of arch §21 with a reason per decision (the pool's budget, chunks cut with B2's `cut_chunks` and recut on edit, a timeout per job), the list-scheduling estimate, and the routes `/scans`, `/plans`, `/plans/{id}/check`, `/plans/{id}/approve` (freezes the plan and the chunk list). | `cim_wizard_2/planning/{planner,plan_check}.py`, `cim_wizard_2/api/routers/{scans,plans}.py`, `tests/test_planner.py` | professional design | With a 12 GB budget, 4 cores and a step at 3 GB per chunk, no plan runs more than three such jobs at once; the check refuses a split of a `SPLIT_NONE` method, a chunk smaller than one section, and a job whose `mem_mb` exceeds the pool's whole budget. | S1, B1, B2, P0, C12 | offline |
| U3 | UI plan view: capacity and workload cards, the editable step table with each reason, check, estimate against actual, approve. | `/ui/cim_wizard_2/` | development | Against recorded `/plans` responses: changing one step's mode calls `check` and shows its refusal on that row. | U1, S3 | offline |

## Gateway slices

Paths are relative to `citydb_gateway/` unless stated.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| W1 | `PUT /api/v1/buildings/attributes` as in arch §6: API key, `cimw2_` names from a settings list, a separate write engine, delete-then-insert of value, `__method` and `__run` in one transaction, `dry_run`; and `POST /api/v1/buildings/attributes/count` for the reconcile step. The rule that the gateway never writes is amended to "one attribute route". | `app/db.py`, `app/settings.py`, `app/citydb/attributes.py`, `app/routers/attributes.py`, `main.py`, `.env.example`, `README.md`, `tests/test_attributes.py`, `docs/openapi.json`, `scripts/build_postman_collection.py`, `docs/postman/`, `/.agents/plans/arch-citydb-gateway.md`, `/.agents/skills/development/SKILL.md` (the gateway line only) | development | Offline TestClient: no key gives 401, a name outside the list gives 422, 5,001 rows give 422, the same call sent twice leaves one row per (building, name), the count route returns the rows of one run, and the read engine is still read-only. | — | offline |
| W3 | `GET /api/v1/buildings/index?bbox=&after=&limit=`: gmlid, centroid and which of height, storeys, year and function are filled, keyset-paged, plus a total count; for the scan. | `app/citydb/buildings.py`, `app/routers/buildings.py`, `tests/test_index.py`, `docs/openapi.json`, `scripts/build_postman_collection.py`, `docs/postman/` | development | Offline: paging with limit 1,000 over a 2,500-row fixture returns every gmlid once and the count is 2,500. | — | offline (deploy with W2) |
| W2 | A DB role limited to `cityobject_genericattrib` and its sequence on 65432, the key in the server `.env`, and the gateway redeployed with the rsync procedure. The Postman collection is updated in place, not duplicated. | server `.env` (never printed), `README.md` (deploy section) | development | Live: `dry_run` on `b_0` reports 1 found and 0 written; then, with the user's go-ahead, one `cimw2_test` upsert on `b_0` appears in `GET /buildings/b_0` and is removed again. | W1, plus the user's go-ahead | server |

## Datalake slices

Paths are relative to `datalake/`. The datalake rule keeps `api/` and `mongo_api/` on one REST contract.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| D1 | `GET /api/v1/datasources/{id}/features` gains keyset paging (`after`, `limit`) and a `bbox` filter (EPSG:4326), in both APIs. | `api/main.py`, `api/db.py`, `mongo_api/main.py`, `mongo_api/db.py`, `tests/` | development | On a 25,000-row fixture dataset, paging with limit 10,000 returns every row once; a bbox returns only rows whose geometry intersects it. | — | offline |
| D2 | The project CSV, census zones, civic numbers, URBEM catalogue and schedules are uploaded with the ingest wizard, tagged `cim_wizard_2`, and their dataset ids written to `env_info_modeler/app1/config/sources.yaml`. | `env_info_modeler/app1/config/sources.yaml` | development | Each dataset's feature count equals its source row count (70,509 for the project CSV). | D1, plus the user's go-ahead | server |

## Live slice

| # | Outcome | Allowed paths | Design mode | Check | Blocked by | Where |
|---|---|---|---|---|---|---|
| L1 | cim_wizard_2 deployed on eclab3 next to the gateway, and `example_n_people.yaml` run on San Salvario: first `dry_run`, then `upsert` after the user reads the dry-run counts. | `docker-compose.yml`, `README.md` (deploy section), `config/runs/` | development | For three sampled buildings, `GET /buildings/{gmlid}` shows `cimw2_n_people` and `cimw2_n_people__method`, and the receipt's written count equals the non-null count in `features/n_people.parquet`. | C6, C11, C14, B2, S3, W2 (with W3), D2, plus the user's go-ahead | server |

## Order

- **Unblocked now:** C1, C9, W1, W3, R1 and D1. They touch separate files and can run side by
  side.
- **Critical path:** C1 → C2 → C3 → C8 → B1 → C10 → B2 → E1 → R2 → S3 → C13 → R3 → C14 → L1.
  E1 also needs R1; C11 (before R2) needs W1.
- **Beside it:** P0 after C3; S1 after C9; S2 after M1 and B2; M1 → M2 after R2 and E1; U1 after C12,
  U2 after M1 and R3, U3 after U1 and S3; D1 → D2 before L1.
- **Built beside it:** C4 → C6 / C7 and C5 after C3; C12 after C8; W1 → W2 whenever the
  user gives the go-ahead for the DB role.
- **Later, not sliced:** roof, wall, opening and schedule calculators; tile scatter/gather;
  geometry import; a YAML-building UI.
