# CIM Wizard Rules

Project rules and skills live in `.agents/` (with `.cursor/` linked for compatibility). The mode controller picks the single design mode and the single plan. Follow that before any other style rule.

---

## Mode Controller

Two axes. Name one to change it. Say both in the first reply of a chat.

**Design mode** (how code is written). Default: design runtime.

- design runtime → read `.agents/skills/design-runtime/SKILL.md`
- professional design → read `.agents/skills/professional-design/SKILL.md`
- development → read `.agents/skills/development/SKILL.md`

**Plan** (no application code). Default: none.

- plan-literature, plan-litrature → read `.agents/skills/plan-literature-review/SKILL.md`
- plan-architecture → read `.agents/skills/plan-architecture/SKILL.md`
- plan-implementation, plan-implimentation → read `.agents/skills/plan-implementation/SKILL.md`

**Tests.** One level, matching the phase. Do not load the other two.

- unit test, or a test written in professional design → read `.agents/skills/test-core/SKILL.md`
- advanced logic, vectorize, parallel → read `.agents/skills/test-advanced/SKILL.md`
- system test, api test, or a check written in development → read `.agents/skills/test-application/SKILL.md`

Design runtime writes no tests. The core-logic function stays the oracle for the advanced tests. The route tests do not re-prove the geometry.

**Pipeline.** "orchestrate" or `/orchestrator` → read `.agents/skills/orchestrator/SKILL.md`. That runs plan-implementation, then one implementation slice, then a review. It is not a third design mode.

---

## Project Context

3D building energy modelling for Torino, built on the Piemonte open datasets (BDTRE, DBGT) and census data.

### Which tree to work in

- `env_info_modeler/` is where all new development goes. See `.agents/rules/cim-development-structure.md` for its layers.
- `cim_wizard_integrated_2026/` is the **live CIM Wizard backend** over the CIM integrated DB (`cim-integrateddb`, port 15432), deployed on eclab3 as `cim-backend`. It may be changed. Keep its models in step with `cim-database/migrations/`. The server copy (`~/cim/cim_wizard_integrated_2026`) has edits that are not in git: patch it file by file, back it up first, and never rsync the local tree over it. New pipeline logic still starts in `env_info_modeler/`; the backend gets the API and database side.
- `cim-database/` holds the PostgreSQL, PostGIS, TimescaleDB and 3DCityDB stack.
- Do not create `logic/dev/`. That path is not part of this repo.

### Data rules, in every tree

- Payloads and stored geometry are EPSG:4326. Distance, area, volume, extrusion and geometry rounding are done in EPSG:32632, via `core/geometry.py`.
- A building id is a deterministic `uuid.uuid5` of the source name and that source's identifier. When a source publishes no identifier, derive the key from the rounded footprint in a metric CRS. Never `uuid.uuid4` for a building.
- Every source maps its fields onto the shared schema in `core/schema.py`. A field the source does not publish stays null. Never substitute a different field for a missing one, and never invent a value.

---

## Repo Map

One git repo, several separate projects. They share a research goal (Torino UBEM with provenance, `0derivable_docs/paper2/`) but they are not one codebase. They connect through the database, exported files, and papers — never through cross-project Python imports.

The root holds the CIM Wizard core projects. Everything else sits in one of three group folders: `0micro_services/`, `0LLM_txt2sql/`, `0derivable_docs/`. A group folder is not a project; each folder inside it is. Full map: `.agents/rules/repo-map.md`.

### Core projects (repo root)

| Path | What it is |
|---|---|
| `env_info_modeler/` | **Active development.** Stateless `core/`, external `parallel/` runner, `app/` orchestration, `notebooks/`, `config/`. All new CIM Wizard work goes here. |
| `cim_wizard_integrated_2026/` | **Live backend, may be changed.** FastAPI + SQLAlchemy + PostGIS over the CIM integrated DB (15432), plus `building_simulation/` (CESAR-P), `grid_simulation/`, `logic/*.ipynb`, `alembic/`, `tools/` (loaders). Deployed on eclab3 as `cim-backend`; the server copy has edits not in git, so patch it file by file. |
| `cim-database/` | Database stack: PostgreSQL, PostGIS, TimescaleDB, 3DCityDB with Energy ADE. Init SQL, migrations, TABULA data, ER diagrams. |
| `citydb_gateway/` | Read-only FastAPI gateway over the Torino 3DCityDB 4.4 (port 65432): GeoJSON/JSON, CityGML 2.0 + Energy ADE 3.0, CityJSON, XSD validation, VIS layer catalogue. Plan: `.agents/plans/arch-citydb-gateway.md`. |
| `datalake/` | Semi data warehouse (objective O1). Streamlit ingest wizard + FastAPI over PostGIS; separate DB from `cim-database`. |
| `coesi-frontend-main_2026/` | Web client. React 19, Vite, TypeScript, MapLibre. Gitignored. |

### `0micro_services/` — standalone services and their data

| Path | What it is |
|---|---|
| `0micro_services/rest-grass-gis-solar-api-main/` | PV generator. FastAPI + Actinia/GRASS: DSM, horizon, `r.sun`, `pvlib` PV simulation. |
| `0micro_services/semantic/` | Ontology and OBDA layer (O2, O5): Ontop mappings, Fuseki/GraphDB compose, CityGML + BOT + SOSA + GeoSPARQL. |
| `0micro_services/cosimulation/` | mosaik sandbox. Not wired into the API; the existing building simulation code is `cim_wizard_integrated_2026/building_simulation/`. |
| `0micro_services/gateway_davood/` | nginx API gateway config only: model-manager, validation-engine, scenario-manager. |
| `0micro_services/grid/`, `0micro_services/pv/` | Geodata only (substation positions and borders, PV footprints). |

### `0LLM_txt2sql/` — CIM Assist (one project, three stages)

| Path | Stage |
|---|---|
| `0LLM_txt2sql/ai4db/` | Build the CIM spatial text-to-SQL dataset and benchmark. |
| `0LLM_txt2sql/txt2ssql/` | Fine-tune the models (`ftv2/`, `ftv3/`: SQLCoder, Qwen, Llama, Mistral, Phi). |
| `0LLM_txt2sql/assist_cim/` | Agent, evaluation (`evaluator_v2.py`), figures and tables. |

### `0derivable_docs/` — papers, thesis, proposal

- `0derivable_docs/paper2/` — Paper 2 outline and LaTeX. Objectives O1–O7 name their implementation folder; read it before changing a claim.
- `0derivable_docs/thesis_CIM_wizard_Assist/` — MSc thesis behind CIM Assist.
- `0derivable_docs/phd_proposal/` — reference PDFs only.

Papers, notebooks and older plans still use the old root paths (`paper2/`, `ai4db/`, `semantic/`, …). Prefix them with their group folder; the old → new table is in `.agents/rules/repo-map.md`. Do not recreate an old root folder.

### Boundaries & Domain Rules

- Keep a change inside one project. Do not import across project folders; move shared logic into `env_info_modeler/` or pass data through the database or a file.
- Do not add a new project at the root. A new service goes in `0micro_services/`, a new document set in `0derivable_docs/`.
- Data-only folders stay data-only. Do not add scripts to `0micro_services/grid/`, `0micro_services/pv/`, `0micro_services/gateway_davood/`, or `0derivable_docs/phd_proposal/`.
- Domain-specific rules live in `.agents/rules/`:
  - `env_info_modeler/**` → `.agents/rules/cim-development-structure.md` and `.agents/rules/geospatial.md`
  - `datalake/**` → `.agents/rules/datalake.md`
  - `cim-database/**` and Docker/Compose files → `.agents/rules/cim-database.md`
  - `0LLM_txt2sql/**` → `.agents/rules/cim-assist.md`
