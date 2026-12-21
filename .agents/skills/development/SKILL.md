---
name: development
description: >
  Put an already designed function on the framework that subproject already
  uses. Use when the user says "development".
disable-model-invocation: true
---

# Development

The function already exists from design runtime or professional design. This mode puts it on a boundary. It does not reimplement the logic in the route.

## Where

- `env_info_modeler/`: follow `cim-development-structure`. `core/` stays stateless and free of I/O. `app/` calls core. Notebooks only call. Settings stay in `config/`.
- `datalake/`: the existing Streamlit + FastAPI split. A route calls the designed function.
- `citydb_gateway/`: read-only FastAPI. `app/routers/` calls `app/citydb/` (parameterised SQL) and `app/exporters/`. No writes to the database.
- `0micro_services/<service>/`: that service's own stack, for example FastAPI in `rest-grass-gis-solar-api-main/`. Data-only folders (`grid/`, `pv/`, `gateway_davood/`) get no code.
- `cim_wizard_integrated_2026/`: the live backend over the CIM integrated DB. A route calls a calculator in `app/calculators/`; SQL schema changes go in `cim-database/migrations/` and the SQLAlchemy model in `app/models/` together. Deploy by patching the changed files on eclab3 (`~/cim/cim_wizard_integrated_2026`, backed up first; it holds edits not in git), then `docker compose -f docker-compose.backend-only.yml up -d --build backend`.

## Boundary

- FastAPI (or the framework already in that folder) only at the edge.
- Pydantic on the request and response. Exceptions become HTTP errors at that edge, not inside `core/`.
- No new layer, client, or dependency the folder does not already use.

## Check

Read `.agents/skills/test-application/SKILL.md` before adding a check. Run it. The diff should trace to the plan slice or the user request.
