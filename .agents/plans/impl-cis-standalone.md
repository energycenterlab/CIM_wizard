# Plan: the stand-alone cis pipeline (the core of cim_wizard_2, without the application layer)

Written 2026-12-21. Starting point: `cis/core_logic` at commit `a86aeb9a` ("CIS first push").
Target: the "Core cim_wizard_2", "Feature calculator modules", "Utilities" and "Data source layer"
boxes of the architecture schema (`cim-wizard-2-architecture/architecture_v2.png`), driven from the
command line. The design reasons are already in `arch-cim-wizard-2.md` (§4, §18–§25); this plan
says in what order to build them inside `cis/`, and what "done" means for each step.

**Out of scope here:** the FastAPI application layer (:8013), the React UI, Kafka, Grafana, and the
Postgres job queue with the warm worker pool. Each step below keeps a seam for them, so they can
be added later without changing the steps.

---

## 1. Where it stands (snapshot 0)

| Part | Today |
|---|---|
| Steps | 26 computing steps + 10 exports = 36 Snakemake rules, one per notebook cell (`pipeline_steps.py`, `@step` / `@export`). |
| Feature functions | ~100 pure functions in `features/*.py`, called in a fixed order inside each step. |
| Store | One pickle per table name in `.pipeline/store/`; Snakemake tracks fake files `.pipeline/tables/<table>.done`. |
| Reruns | A step reruns when its code, the `features/*.py` it imports, the data files it uses or the config keys it reads change. |
| Scope | The central sample window, or the whole municipality with `use_full_torino=true`, in one piece. |
| Outputs | 10 CityGML files in `outputs/`, reproduced byte for byte from the notebook. |
| Cost record | `.pipeline/benchmarks/<rule>.tsv` (time and peak memory per rule). |

### What it does not do yet (the three questions)

**How does the user change the pipeline?** Today through `config.yaml` (paths, the sample box,
six on/off switches such as `download_wfs` and `run_dsm`, exports on/off), Snakemake targets
(`snakemake -c1 export_torino_trees`, `-R building_geometry`), and otherwise by editing Python in
`pipeline_steps.py`. Snakemake is the engine, not the editing surface: the Snakefile is generated
from the step registry and the user should never need to edit it. After this plan the user edits
three YAML files (§3) and runs `cis check / plan / preview / run`.

**Are the methods prioritised?** No. Each feature has one hard-coded method. Examples:

- Height comes only from DBGT `altezza_edificio`; `building_height_method` is the constant `"DBGT"`
  (`features/to_express_schema.py`). A building without it silently gets no LoD1 box
  (`add_building_boxes` returns `None`) and no storeys (`assign_storey_surfaces` skips it).
- Real alternatives exist but are hidden: on/off switches (`download_wfs`, `download_trees_wfs`,
  `download_gtfs`, `run_dsm`, `live_gtfs_rt`), "CSV if it exists, else build" for the URBEM
  catalogue, and fallbacks buried inside functions (trees `measured → estimated`, lamps
  `osm → estimated`, roofs `gable if the rectangle fits, else flat`).

The numbers in the schema (Height: 1 DSM 10 cm, 2 DSM 50 cm, 3 municipal, 4 12 m) are a
**fallback chain**: method 1 runs on every object, method 2 only on the objects method 1 left
null, and so on; every value records the method that produced it (`__method`) and the run
(`__run`). A constant is allowed only last and is marked `estimate`. (Job priority, which job runs
first, is a different thing: Snakemake `priority:` from the plan, step S8.)

**Does the pipeline check each method's input data?** Only partly:

- A data file of `config.yaml` that is missing gives a **warning** when the DAG is built; the step
  then fails at run time with a Python error, or later steps silently get fewer rows.
- Tables are ordered by the DAG (a step waits for the tables it reads), and `run_step` checks that
  a step returned exactly the tables it declared.
- Nothing checks columns, types, null rates, or whether a source covers the area (the DSM covers
  part of the city; `run_dsm` needs `CIM_DSM_DB_URL` and fails only when the step runs).

After step S2, `cis check` refuses a run before anything starts if a goal has no method left whose
data are present, readable, valid and cover the scope, and it shows the chain each feature will
really use.

---

## 2. Principles kept through every step

1. **The 10 GML files stay the regression test.** S0 freezes their hashes; every step keeps them
   identical, or says which values change and why, and updates the hashes in the same commit.
2. **`features/*.py` stay pure functions.** Calculators wrap them; no file, network or DB access
   inside a method. All I/O goes through source adapters (S2).
3. **The notebook keeps working** as a client: `run_step(...)`, `read(...)`.
4. **The Snakefile stays generic.** It reads the resolved run at parse time and generates rules;
   nobody edits it to change a pipeline.
5. **Heavy runs under a memory cap** (`systemd-run --user -p MemoryMax=...`), never in the session's
   own process group (15 GB machine, often 2 GB free).
6. Snakemake stays at **9.15.0** in `webgis` (9.27 would downgrade `packaging`); plugin interface
   packages, if ever needed, are pinned to 9.15's versions.

---

## 3. What the user edits at the end

Three files, none of them the Snakefile.

**`sources.yaml` — what data exist.** Replaces `paths:` in `config.yaml`.

```yaml
dbgt_buildings:
  kind: csv
  path: env_info_modeler/core_logic/torino_buildings.csv
  crs: EPSG:4326
  geometry: {wkt: geometry}
  coverage: {polygon: cim-database/torino_boundary.geojson}
  contract: {columns: {altezza_edificio: float?, numero_piani: str?, epoca_costruzione: str?}}
dsm_10cm:
  kind: postgis_raster
  url_env: CIM_DSM_DB_URL          # checked before the run, not when the step starts
  table: cim_raster.dsm
  coverage: computed               # outline of valid pixels, computed once and cached
dbgt_wfs:
  kind: wfs
  url: https://...                 # Geoportale Piemonte
  network: true
```

**`pipelines/<name>.yaml` — what to compute and how.** Goals, the method order per feature
(= priority), params, methods switched off.

```yaml
pipeline: torino_dt
version: 1
objects: {Building: {source: dbgt_buildings}}
goals: [torino_buildings_ade.gml, torino_relief.gml, torino_trees.gml, torino_street_lamps.gml]
features:
  height:
    methods: [from_dsm_10cm, from_dbgt_altezza, from_eave_minus_ground, constant_12m]
  n_floors:
    methods: [from_dbgt_floor_string, from_height]
    params: {from_height: {storey_height_m: 3.0}}
  roof:
    methods: [from_dsm_mesh, gable_on_rectangle, flat]
    params: {gable_on_rectangle: {fill_threshold: 0.85, pitch_deg: 30}}
  tree_dimensions: {methods: [measured, from_species_class]}
  lamps:           {methods: [osm_nodes, along_lit_roads]}
```

**`runs/<name>.yaml` — where and how much.**

```yaml
run: sample_window
pipelines: [torino_dt]
scope: {bbox_4326: [7.667, 45.059, 7.674, 45.064]}   # or {city: torino}, or {ids: [b_42145, b_42410]}
options: {dynamizer_year: 2025, transit_time: "18:30", random_seed: 42}
export: {torino_transit.gml: false}
plan: auto                                          # or plans/<edited>.yaml (S8)
```

Commands (one CLI, `python -m cis …`, wrapping Snakemake):

| Command | Does |
|---|---|
| `cis catalogue` | every calculator, its methods, what each needs, params, cost, coverage |
| `cis draft --goals torino_trees.gml` | a full pipeline YAML with the default chains |
| `cis explain height --run runs/x.yaml` | the chain, each method's inputs, coverage and expected rows |
| `cis check runs/x.yaml` | sources, contracts, coverage, effective chains; refuses an impossible run |
| `cis scan` / `cis plan` / `cis preview` | capacity and workload, the editable plan, what will run |
| `cis run runs/x.yaml [--plan p.yaml]` | runs the approved plan through Snakemake |
| `cis status`, `cis gc` | progress of a run; step-store clean-up |

---

## 4. Steps

Each step: outcome, files (under `cis/core_logic/` unless stated), done when, depends on.

### S0 — Freeze the baseline
- **Outcome:** sha256 of the 10 GML files and `citygml_summary.csv` for the sample window in
  `tests/golden/sample_window.json`; a test that runs the Snakefile into a temporary state dir
  (`CIM_PIPELINE_STATE`) and out dir and compares. One full-Torino run, capped, records time and
  peak RAM per rule as the first cost profile.
- **Files:** `tests/test_golden.py`, `tests/golden/`.
- **Done when:** the test passes on today's code, and fails if one feature function changes a value.
- **Depends on:** —

### S1 — The calculator contract
- **Outcome:** `BaseCalculator` (frozen dataclass: `object_type`, `feature`, `family`, `columns`
  name → dtype, key column); `@calculator_method(requires, params, cost, estimate=False,
  version)`; a pure `apply_step(previous, result, method, run)` that fills only nulls and writes
  `<column>__method`, `<column>__run`; `describe()` for the catalogue; `registry.py` as an explicit
  tuple of classes (no import scanning). A second kind, `@generator(requires, writes)`, for steps
  that build new tables rather than fill attributes (terrain mesh, LoD2 surfaces, Dynamizers,
  transit network): same declaration, no fill semantics.
- **Files:** `calculators/{__init__,base}.py`, `registry.py`, `tests/test_contract.py`.
- **Done when:** `apply_step` never overwrites a value; a constant method not last is refused; a
  method returning an undeclared column is refused.
- **Depends on:** —

### S2 — Sources, data contracts and the pre-flight check *(answers question 3)*
- **Outcome:** `sources.yaml` (§3) with kinds csv, gpkg layer, json, zip, npz raster, PostGIS
  raster, WFS, HTTP; each with CRS, coverage, a pandera contract, `url_env`, `network`. Source
  adapters are the only code that opens files, URLs or DBs. `preflight.py` checks, per source:
  present, readable, env var set, network allowed; the contract on a sample of rows; coverage of
  the scope (full / partial / none). Per method: every `requires` met → the **effective chain** per
  feature; a feature that is a goal (or needed by one) with no method left is an error. Output
  contracts: every calculator's columns are validated when a step writes, and the null rate and
  `__method` counts go into the receipt.
- **Files:** `sources.yaml`, `sources/` (adapters), `contracts.py`, `preflight.py`, `cli.py`
  (`cis check`); the Snakefile calls the same check at parse time and stops on errors (today's
  warning becomes a refusal).
- **Done when:** with the DTM cache renamed, `cis check` names every method and goal that loses it
  and exits non-zero before any job; a CSV with a renamed column fails its contract with the
  column's name; with `CIM_DSM_DB_URL` unset, the DSM methods are dropped from the chain and the
  report says so.
- **Depends on:** S1.

Illustration of the report (not a measurement):

```
source           status   scope covered   contract
dbgt_buildings   ok       100 %           ok (1,000 rows sampled)
dsm_10cm         missing  —               CIM_DSM_DB_URL not set
feature  effective chain                                          dropped
height   from_dbgt_altezza → from_eave_minus_ground → constant_12m   from_dsm_10cm: source missing
roof     gable_on_rectangle → flat                                  from_dsm_mesh: source missing
goal torino_buildings_ade.gml: reachable
```

### S3 — Buildings on the contract, with fallback chains *(answers question 2)*
- **Outcome:** the building cells (`buildings_raw`, `buildings_express`, `tabula_archetypes`,
  `urbem_archetypes`, `building_geometry`, `storeys`, `dsm_roofs`, `rectangle_roofs`) split into
  calculators that call the existing `features/*.py`:

  | Calculator | Methods (default order) | Notes |
  |---|---|---|
  | Height | `from_dbgt_altezza`, `from_eave_minus_ground` (`qt_gronda − qt_suolo`, both already read), `constant_12m` (estimate) | DSM methods in S9 |
  | Storeys | `from_dbgt_floor_string` (`parse_floor_count`), `from_height` (estimate) | |
  | Use, Period | `from_dbgt_landuse`, `from_dbgt_epoch` | |
  | SizeClass | `from_storeys_and_use` | |
  | Archetype (TABULA) | `from_tabula_rules` (seeded) | + U-values, systems, refurbishment, cluster |
  | Archetype (URBEM) | `from_urbem_rules` (seed 0) | catalogue becomes a source, not a hidden "build if missing" |
  | GroundElevation | `from_dbgt_qt_suolo`, `from_dtm` | |
  | Roof | `from_dsm_mesh`, `gable_on_rectangle`, `flat` | today's implicit chain made explicit |
  | Address | `from_civic_points` | |

- **Two pipeline files:** `pipelines/notebook_equivalent.yaml` (one method per feature, exactly
  today's behaviour) and `pipelines/torino_dt.yaml` (the chains above).
- **Done when:** `notebook_equivalent` reproduces the golden hashes; `torino_dt` reports how many
  buildings each method filled (`__method` counts) and how many gained a height, a box and storeys
  that had none; the golden file gets a second entry for it.
- **Depends on:** S1, S2.

### S4 — Pipeline YAML, resolver and the generic Snakefile *(answers question 1)*
- **Outcome:** `resolver.py`: goals → walk `requires` (features and sources) → ordered steps per
  object type; refuses an unknown feature, method or source, a cycle (naming both features, e.g.
  `height.from_storeys` with `n_floors.from_height`), and an unreachable goal. `cis draft` writes
  the defaults; `cis explain` prints a chain. The Snakefile builds one rule per (feature, method)
  step plus `resolve_<feature>` and the exports; method params and version are rule params, so
  reordering a chain or changing a param reruns only that feature and what follows. `config.yaml`
  is split into `sources.yaml` + `runs/*.yaml`; `pipeline_steps.py` keeps only generators and
  exports.
- **Files:** `resolver.py`, `pipelines/`, `runs/{sample,torino_full}.yaml`, `Snakefile`, `cli.py`.
- **Done when:** swapping two height methods in the YAML makes `snakemake -n` list only the height
  steps and their downstream, with reason "params changed"; a cycle is refused before the DAG is
  built; the rulegraph is regenerated.
- **Depends on:** S3.

### S5 — Step store and cache by fingerprint
- **Outcome:** replaces "one pickle per table name". Key = hash(method version, params, input keys,
  source checksums). GeoParquet for frames (several geometry columns as WKB), pickle only for
  meshes and dicts; write-once (temp file, fsync, rename). The fake `.done` files become manifests
  `{key, rows, sha, schema}`; `run_step` checks the store before computing, so a hit costs a read.
  Each run has its own state dir (`runs/<run>/`), so the sample window and full Torino no longer
  overwrite each other; `cis gc` evicts least-recently-used keys within `store_gb`.
- **Files:** `pipeline_store.py` → `store/`, `tests/test_store.py`.
- **Done when:** sample → full → sample again computes nothing the third time; two height chains
  sit side by side; a deleted manifest whose key is in the store recomputes nothing.
- **Depends on:** S4.

### S6 — Chunks, halo and in-chunk parallelism
- **Outcome:** full Torino in pieces. Stage 0, once per city and source snapshot: the building
  index and each building's census section. Chunks are whole census sections along a Hilbert curve,
  two nested levels (L1 ≈ 2,000, L2 ≈ 500 buildings), fixed per city so runs share results. Rules
  per chunk × step; a halo of read-only neighbours for neighbour methods (wall classes 0.5 m,
  address 30 m). City-wide generators (terrain, GTFS, weather, transit) stay unchunked or use
  tiles. Exports merge chunks. `@parallelizable(split, merge, halo)` and `parallel.Runner` for
  Python-loop methods inside a chunk.
- **Files:** `chunks.py`, `parallel/`, `Snakefile`, `tests/test_chunks.py`.
- **Done when:** full Torino by chunks equals full Torino in one piece (same rows and values, walls
  on chunk borders included); no job's peak RAM exceeds its `mem_mb`.
- **Depends on:** S5.

### S7 — Scanner and method profiles
- **Outcome:** `cis scan`: usable cores and RAM (psutil + cgroup v2 `cpu.max`, `memory.max`), free
  disk; workload (objects per chunk, fill rate of each source column → expected rows for every
  fallback step); the chunk × source coverage matrix; method cost per version (s and MB per 1,000
  rows) from history, else a probe on one L2 chunk, else the declared cost. Every number says where
  it came from. History = the performance DB (decision D1).
- **Files:** `planning/scanner.py`, `planning/profiles.py`, `perfdb/`.
- **Done when:** under `systemd-run -p CPUQuota=200% -p MemoryMax=2G` the scan reports 2 cores and
  ≤ 2 GB; after three runs a method's profile is the median of its records.
- **Depends on:** S6 (chunks), S0 (first costs).

### S8 — Planner, plan check, task scan, preview, approve
- **Outcome:** `cis plan runs/x.yaml` writes `plan.yaml`: chunk level, per step mode (vector,
  processes(k), serial), threads, `mem_mb` (fixed + per 1,000 rows × expected rows × 1.3), timeout,
  grouping of cheap steps, job priority (critical path first). The user edits it; `cis check
  plan.yaml` refuses `mem_mb` above the budget, threads above cores, a split on a method that
  forbids it, a halo below a method's distance. `cis preview`: Snakemake dry run → every job's
  fingerprint and class (cached, shared, new), the effective chain per chunk, the estimate (list
  scheduling over the slots). `cis run --plan` freezes plan, chunk list and preview hashes, then
  runs `snakemake --cores --resources mem_mb --groups --retries`.
- **Files:** `planning/{planner,plan_check,taskscan}.py`, `cli.py`.
- **Done when:** a plan edited above the RAM budget is refused on that row; the preview's job
  counts equal the jobs that then run.
- **Depends on:** S7.

### S9 — Coverage-aware chains and raster methods
- **Outcome:** `height.from_dsm_10cm` / `from_dsm_50cm` (95th percentile over the shrunk footprint,
  ground from the DTM), coverage from each raster's valid outline; per chunk, methods whose source
  does not reach it are left out (no job); partial coverage runs only on the objects inside;
  constant methods counted apart as estimates in the preview. The `run_dsm` switch disappears: the
  chain decides.
- **Files:** `sources/raster.py`, `calculators/height.py`, `features/dsm_height.py`.
- **Done when:** a chunk outside the 10 cm DSM shows `[from_dsm_50cm, from_dbgt_altezza, …]` in the
  preview, and `height__method` counts per chunk match it.
- **Depends on:** S2, S6, S8.

### S10 — Execution hardening (stand-alone)
- **Outcome:** every run under a cgroup memory cap; `--retries` only for network and I/O methods;
  per-job timeout; `--keep-going`; cancel = SIGINT to the process group; resume = run again
  (manifests); a psutil sampler records wall, CPU and max RSS per job into the performance DB
  (replacing `benchmark:` files); JSON logs with run, chunk and step; `cis status`.
- **Later, only if the job count needs it:** the `cimw` executor plugin and warm pool from
  `snakemake-prototype/exp4` (17–24 ms per job instead of ~0.65 s).
- **Done when:** a step that allocates past its cap fails alone while other chunks finish; a
  cancelled run leaves no process behind; rerunning finishes only what was missing.
- **Depends on:** S6; can start beside S7.

### S11 — Other city objects on the contract
- **Outcome:** trees (dimensions `measured → from_species_class`, crown colour class, ground
  height), street lamps (`osm_nodes → along_lit_roads`; ground `road_mesh → dtm`), relief, roads,
  water, transit (vehicles `scheduled → live_gtfs_rt`), Dynamizers, the Energy Center, all declared
  as calculators or generators with sources, so `cis check` covers them. The `download_*` switches
  disappear: a WFS / download is a method with `network: true` in the chain.
- **Done when:** `notebook_equivalent` still matches the golden hashes; with the network off,
  `cis check` drops the WFS methods and keeps the cached ones.
- **Depends on:** S4 (can go object by object after it).

### S12 — Calculators the snapshot lacks
- **Outcome:** the schema's Volume (`footprint × height`, gross floor area with storeys),
  CensusZone per building, People and Families (a section's `P1` / `PF1` split over its residential
  buildings by floor area; needs whole sections in a chunk, which S6 guarantees). EnergyProfile
  from the URBEM catalogue (`quartiles`, `mean`).
- **Done when:** in each census section the people assigned to its buildings sum to the section's
  `P1`.
- **Depends on:** S3, S6.

### S13 — Results into the data source layer
- **Outcome:** (a) the CityGML exports imported into the 3DCityDB per chunk with the existing
  importer; (b) attributes as `cimw2_` generic attributes with `__method` and `__run` through
  citydb_gateway (needs the gateway's attribute write route, arch §6 / slice W1–W2), first as a
  dry run, then upsert, with a reconcile step. Inputs can then come from the datalake gateway and
  the 3DCityDB through adapters (`kind: datalake`, `kind: citydb_gateway` in `sources.yaml`).
- **Depends on:** S5; decision D2.

### S14 — External feature services (optional for stand-alone)
- **Outcome:** `ExternalCalculator` + `ServiceClient`; the Solar API (eclab3) as the PV estimator,
  its own I/O lane, results cached by fingerprint. The electric grid generator stays planned.
- **Depends on:** S5, S10.

---

## 5. Order

```
S0 → S1 → S2 → S3 → S4 → S5 → S6 → S7 → S8 → S9
                    │          │    └→ S10 (beside S7)
                    │          └→ S12
                    └→ S11 (object by object, after S4)
S5 → S13, S14
```

The first useful milestone is **S0–S4**: the user changes chains in YAML, `cis check` refuses
runs with missing inputs, every value says which method made it, and the notebook outputs are
still reproduced. S5–S8 make full Torino routine; S9–S14 add data and objects.

---

## 6. Decisions for the user

| # | Question | Options | Suggested |
|---|---|---|---|
| D1 | Where the performance and process history lives in the stand-alone version | SQLite file in the state dir (same schema, moved later) / `cim_wizard_process` on :15432 now | SQLite now |
| D2 | Where results go first | CityGML files only (as today) / also 3DCityDB attributes through the gateway (needs W1–W2) | files first, gateway in S13 |
| D3 | Default chains | `notebook_equivalent` stays the default, chains opt-in / `torino_dt` chains become the default (buildings without DBGT height get one) | chains default, after S3 shows the counts |
| D4 | Inputs | local files in `sources.yaml` for now / datalake from the start | local files now |
| D5 | Package name and place | `cis/core_logic/` grows in place / a `cis/cis/` package with `core_logic` as the notebook folder | a `cis` package beside the notebook |
