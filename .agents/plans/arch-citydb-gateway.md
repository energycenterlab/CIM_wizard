# Architecture: citydb_gateway

A read-only FastAPI gateway over the Torino 3DCityDB 4.4.0, serving three kinds of client:

- the visualizer, through the impexp VIS tiles on :28000;
- simulators, through CityGML 2.0 + Energy ADE 3.0 beta 7;
- other services, through GeoJSON, JSON and CityJSON.

## 1. Owner and read-only folders

- **Owner:** `citydb_gateway/`, a new top-level runtime project beside `datalake/`.
- **Read-only:**
  - `cim_wizard_integrated_2026/` is frozen. Its CityJSON builder and route patterns are rebuilt here, never imported.
  - `env_info_modeler/` is where the CityGML files that were loaded into the DB came from.
  - `cim-database/` supplies the XSDs, ADE schema mapping and CityJSON extension. They are copied into the project, not referenced at runtime.

## 2. Data facts (measured on 2026-11-18)

**Database**

- Host 130.192.238.11:65432, container `citydb-v4-4.4.0`, database `citydb`, schema `citydb`.
- 3DCityDB 4.4.0 on PostgreSQL 13.8.

**One building and its geometry**

- One building is one `citydb.building` row (objectclass 26), keyed by `cityobject.gmlid` (e.g. `b_83`). There are 52,003 of them.
- Its geometry is the LoD2 `thematic_surface` rows: roof 33, wall 34, ground 35.
- LoD3 windows (objectclass 38) hang off the walls through `opening_to_them_surface`.
- There are no solids and no LoD0/LoD1.

**CRS and heights**

- Stored CRS is EPSG:32632 (`citydb.database_srs`). The container env still says 4326; ignore it.
- Heights are orthometric, from the DTM.
- Payload CRS:
  - GeoJSON is EPSG:4326 (RFC 7946, AGENTS.md payload rule).
  - CityGML and CityJSON stay in native EPSG:32632, because simulators need metres.

**Fields**

- Fields stay null when the DB has none. `year_of_construction` is filled for 1,759 buildings only.
- All 29 `ng3_*` Energy ADE tables are empty on 65432, so the ADE output there is empty, not invented.

## 3. Options for 3D

- **A. pg2b3dm job:** produces real 3D Tiles 1.1. It refuses textures and live updates.
- **B. Pure-Python tiles on demand:** produces live 3D Tiles. It refuses fast first loads and a small codebase.
- **C. Reuse the impexp VIS tiles:** **recommended and chosen for now.** It refuses clients other than the 3DCityDB web client.

`/vis/layers` returns typed layers, so a later A layer (`type: "3dtiles"`) plugs in without breaking clients.

## 4. Data flow

```
request -> app/routers/* -> app/citydb/* (parameterised SQL, read-only session)
        -> app/exporters/* (GeoJSON | JSON | CityGML+nrg3 | CityJSON)
        -> app/validation/* (lxml / xmlschema over schemas/, cjval)
```

- Geometry is serialised in SQL: `ST_AsGeoJSON` for GeoJSON, and coordinates for the GML and CityJSON writers.
- No ORM models of the 3DCityDB schema and no new framework.

## 5. Out of scope

- Loading Energy ADE data into 65432.
- 3D Tiles generation.
- Writes or imports through the gateway.
- Auth.
- A dedicated read-only role.
- Geometry validation (val3dity).
