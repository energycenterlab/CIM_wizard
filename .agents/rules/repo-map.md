---
description: Monorepo map — which subproject owns what, and where a change belongs
alwaysApply: true
---

# Repo map

One git repo, several separate projects. They share a research goal (Torino UBEM with provenance, `0derivable_docs/paper2/`) but they are not one codebase. They connect through the database, exported files, and papers — never through cross-project Python imports.

The root holds the CIM Wizard core projects. Everything else sits in one of three group folders: `0micro_services/`, `0LLM_txt2sql/`, `0derivable_docs/`. A group folder is not a project; each folder inside it is.

## Core projects (repo root)

| Path | What it is |
|---|---|
| `env_info_modeler/` | **Active development.** Stateless `core/`, external `parallel/` runner, `app/` orchestration, `notebooks/`, `config/`. All new CIM Wizard work goes here. |
| `cim_wizard_integrated_2026/` | **Live backend, may be changed.** FastAPI + SQLAlchemy + PostGIS over the CIM integrated DB (15432), plus `building_simulation/` (CESAR-P), `grid_simulation/`, `logic/*.ipynb`, `alembic/`, `tools/` (loaders). Deployed on eclab3 as `cim-backend`; the server copy has edits not in git, so patch it file by file. |
| `cim-database/` | Database stack: PostgreSQL, PostGIS, TimescaleDB, 3DCityDB with Energy ADE. Init SQL, migrations, TABULA data, ER diagrams. |
| `citydb_gateway/` | Read-only FastAPI gateway over the Torino 3DCityDB 4.4 (port 65432): GeoJSON/JSON, CityGML 2.0 + Energy ADE 3.0, CityJSON, XSD validation, VIS layer catalogue. Plan: `.agents/plans/arch-citydb-gateway.md`. |
| `datalake/` | Semi data warehouse (objective O1). Streamlit ingest wizard + FastAPI over PostGIS; separate DB from `cim-database`. |
| `coesi-frontend-main_2026/` | Web client. React 19, Vite, TypeScript, MapLibre. Gitignored. |

## `0micro_services/` — standalone services and their data

Each folder runs on its own (own compose file or requirements). None is imported by a core project.

| Path | What it is |
|---|---|
| `0micro_services/rest-grass-gis-solar-api-main/` | PV generator. FastAPI + Actinia/GRASS: DSM, horizon, `r.sun`, `pvlib` PV simulation, JWT auth on PostgreSQL. |
| `0micro_services/semantic/` | Ontology and OBDA layer (objectives O2, O5): Ontop mappings, Fuseki/GraphDB compose, CityGML + BOT + SOSA + GeoSPARQL, `SEMANTIC-plan.md`. |
| `0micro_services/cosimulation/` | mosaik sandbox. Not wired into the API; the existing building simulation code is `cim_wizard_integrated_2026/building_simulation/`. |
| `0micro_services/gateway_davood/` | nginx API gateway config only (`nginx.conf`, `api.conf`): routes to model-manager, validation-engine, scenario-manager. |
| `0micro_services/grid/` | Grid geodata only: Torino substation positions and borders. Grid code does not go here. |
| `0micro_services/pv/` | PV geodata only (`pv_wgs84.geojson`). PV code lives in `rest-grass-gis-solar-api-main/`. |

## `0LLM_txt2sql/` — CIM Assist (one project, three stages)

| Path | Stage |
|---|---|
| `0LLM_txt2sql/ai4db/` | Build the CIM spatial text-to-SQL dataset and benchmark. |
| `0LLM_txt2sql/txt2ssql/` | Fine-tune the models (`ftv2/`, `ftv3/`: SQLCoder, Qwen, Llama, Mistral, Phi). |
| `0LLM_txt2sql/assist_cim/` | Agent, evaluation (`evaluator_v2.py`), figures and tables. |

The three stages refer to each other by sibling paths (`../ai4db/...`). Keep them together in this folder.

## `0derivable_docs/` — papers, thesis, proposal

- `0derivable_docs/paper2/` — Paper 2 outline and LaTeX. Objectives O1–O7 name their implementation folder; read it before changing a claim.
- `0derivable_docs/thesis_CIM_wizard_Assist/` — MSc thesis behind CIM Assist.
- `0derivable_docs/phd_proposal/` — reference PDFs only.

## Old paths

Papers, notebooks, logs and older plans still name folders by their old root path. Read them as:

| Old | Now |
|---|---|
| `paper2/`, `thesis_CIM_wizard_Assist/`, `phd_proposal/` | `0derivable_docs/<same name>/` |
| `ai4db/`, `txt2ssql/`, `assist_cim/` | `0LLM_txt2sql/<same name>/` |
| `semantic/`, `cosimulation/`, `rest-grass-gis-solar-api-main/`, `grid/`, `pv/` | `0micro_services/<same name>/` |

Do not recreate an old root folder. New writing uses the new path.

## Boundaries

- Keep a change inside one project. Do not import across project folders; move shared logic into `env_info_modeler/` or pass data through the database or a file.
- Do not add a new project at the root. A new service goes in `0micro_services/`, a new document set in `0derivable_docs/`.
- Data-only folders stay data-only. Do not add scripts to `0micro_services/grid/`, `0micro_services/pv/`, `0micro_services/gateway_davood/`, or `0derivable_docs/phd_proposal/`.
- The other rules in `.agents/rules/` target `env_info_modeler/` unless their `globs` say otherwise. Its layers and the stateless, parallelizable core contract are in the `cim-development-structure` rule.
