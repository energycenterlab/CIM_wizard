---
description: Where CIM code lives, which trees are active, and the shared data rules
alwaysApply: true
---

# CIM Wizard

3D building energy modelling for Torino, built on the Piemonte open datasets (BDTRE, DBGT)
and census data.

## Which tree to work in

- `env_info_modeler/` is where new pipeline logic goes. See the
  `cim-development-structure` rule for its layers.
- `cim_wizard_integrated_2026/` is the **live CIM Wizard backend** over the CIM integrated DB
  (`cim-integrateddb`, port 15432), deployed on eclab3 as `cim-backend`. It may be changed.
  Keep its models in step with `cim-database/migrations/`. The server copy
  (`~/cim/cim_wizard_integrated_2026`) has edits that are not in git: patch it file by file,
  back it up first, and never rsync the local tree over it.
- `cim-database/` holds the PostgreSQL, PostGIS, TimescaleDB and 3DCityDB stack.
- Do not create `logic/dev/`. That path is not part of this repo.

## Data rules, in every tree

- Payloads and stored geometry are EPSG:4326. Distance, area, volume, extrusion and
  geometry rounding are done in EPSG:32632, via `core/geometry.py`.
- A building id is a deterministic `uuid.uuid5` of the source name and that source's
  identifier. When a source publishes no identifier, derive the key from the rounded
  footprint in a metric CRS. Never `uuid.uuid4` for a building.
- Every source maps its fields onto the shared schema in `core/schema.py`. A field the
  source does not publish stays null. Never substitute a different field for a missing one,
  and never invent a value.

