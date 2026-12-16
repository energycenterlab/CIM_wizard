# ER diagram: 3DCityDB 4.4 + Energy ADE 3.0 + Dynamizer ADE 1.0

The `citydb` schema of the live database (`citydb-v4-4.4.0` on 130.192.238.11:65432) drawn as an
entity–relationship diagram:
- 101 tables, 1,179 columns and 386 foreign keys;
- the result: 85 entities, 320 relationships, 793 attributes and one generalization.

| File | What |
|---|---|
| `3dcitydb_energyade_dynamizer.er` | DesignER project: open it at https://designer.polito.it → *Open project* |
| `3dcitydb_energyade_dynamizer.pdf` | the same layout, 12 vector pages: the whole schema, then one page per module (Energy ADE and Dynamizer ADE first) |
| `3dcitydb_energyade_dynamizer.svg` | page 1 as SVG |
| `schema.json` | snapshot of the schema the diagram was built from (2026-11-28) |

**Checked against the app.** The `.er` file was loaded into DesignER's own code: a copy of the app from the
Web Archive, June 2025, the latest one archived. It loaded with no errors and 5 warnings (see below). The
file format matches the projects saved from the live site in this folder (`../cim_tz_v1.er` and others).

**Opening it.**
- On 2026-11-28 the certificate of designer.polito.it had expired (22 Oct 2026), so the browser asks before
  opening the site.
- DesignER zooms out only to 0.4×. At that zoom the diagram is about 10,000 × 3,900 screen pixels, so pan
  around (drag the background).

## From tables to the ER model

| Relational schema | ER model in DesignER |
|---|---|
| table | entity, named in upper case (DesignER's convention) |
| primary key `id` | identifier (filled lollipop) |
| other column | attribute, `(0,1)` if nullable |
| foreign key column | relationship `<TABLE>_<COLUMN without _id>`: `(1,1)` or `(0,1)` on the referencing side (NOT NULL or not), `(0,N)` on the referenced side, `(0,1)` if the column is unique |
| foreign key to the same table (`parent_id`, `root_id`, …) | recursive relationship with roles (`child`/`parent`, `member`/`root`, …) |
| link table: primary key made only of foreign keys, e.g. `appear_to_surface_data`, `opening_to_them_surface`, `ng3_them_surf_to_thermal_zone` | many-to-many relationship named after the table; its other columns are relationship attributes (`textureparam`, `group_to_cityobject.role`) |
| table whose `id` is a foreign key to `cityobject.id` and which stores CityGML or ADE classes (50 tables: `building`, `thematic_surface`, `ng3_building_partition`, `dym_dynamizer`, …) | child in the one generalization `CITYOBJECT` (total, exclusive) |
| second-level subclass table (`tin_relief`, `ng3_solar_collector`, `dym_atomictimeseries`, `ng3_urban_function_area`, …) | 1:1 relationship `<TABLE>_IS_A`, identified through the parent (external identifier). DesignER does not let an entity be both parent and child in generalizations. |
| ADE hook table, adding columns to an existing class (`ng3_building`, `ng3_cityobject`, `ng3_opening`, `ng3_thematic_surface`, `dym_cityobject`) | 1:1 relationship `<TABLE>_EXTENDS`, identified through the parent |
| composite key mixing foreign keys and a column (`aggregation_info`) | weak entity: external identifier made of both relationships and `join_table_or_column_name` |

**Data types** are not part of a DesignER ER model; they are in `schema.json`.

**The 5 warnings** (yellow in DesignER): `THEMATIC_SURFACE`, `BRIDGE_THEMATIC_SURFACE`,
`TUNNEL_THEMATIC_SURFACE`, `DYM_TIMESERIES` and `DYM_CITYOBJECT`.
- They are correct: those tables hold only keys.
- All their content is in relationships.

**Missing foreign key.** `ng3_material.objectclass_id` has no foreign-key constraint in the database (a gap in
the Energy ADE beta-7 mapping), so it appears as a plain attribute.

**Plain attributes, not relationships.** These are columns with ids in other systems, not foreign keys:
- `ng3_time_series`: `sensor_id`, `datastream_id`, `observation_id`;
- `ng3_utl_ntw_connection`: `network_id`, `network_node_id`.

## Layout

DesignER draws the generalization as a comb: a bar 150 px below `CITYOBJECT` and a line from each child up to
it. So the layout has three tiers:
- **Top:** `CITYOBJECT`, generic attributes, external references and the city model.
- **Middle:** one row of modules (land use…/relief/tunnel/bridge/building/core/Energy ADE/Dynamizer ADE), with
  the CityObject subclasses in their upper part.
- **Bottom:** the hubs that most foreign keys point to:
  - `SURFACE_GEOMETRY` (117 relationships),
  - `OBJECTCLASS` (54),
  - `IMPLICIT_GEOMETRY` (35),
  - and the rest of geometry/appearance and the metadata tables.

**Inside each module**, a small force layout keeps every relationship next to its entity:
- links to `CITYOBJECT` pull up;
- links to the hubs pull down.

**Attributes** are placed where DesignER puts their labels:
- in left and right columns;
- for entities with many columns, also in a row above and a row below.

Everything can be moved in DesignER afterwards.

## Rebuild

```bash
python cim-database/er-diagram/extract_schema.py cim-database/er-diagram/schema.json   # needs citydb_gateway/.env
python cim-database/er-diagram/build_er.py      # .er + layout.json, a few seconds
python cim-database/er-diagram/render_pdf.py    # .svg + .pdf (headless Chrome, pdfunite)
```

Run them with the conda env `webgis`. `render_pdf.py --png preview.png --no-pdf` writes only a preview image.

## Simplified variant: one table each for buildings, bridges and tunnels

`3dcitydb_energyade_dynamizer_simplified.{er,pdf,svg}` draws a merged schema (`schema_simplified.json`, written
by `simplify_schema.py`). The database is not changed: this is a design proposal.
- 101 → 77 tables;
- 85 → 66 entities and 320 → 224 relationships.

Each feature family becomes one table (single-table inheritance), and `objectclass_id` says what a row is:

| Merged table | From |
|---|---|
| `building` | `building`, `building_installation`, `building_furniture`, `room`, `thematic_surface`, `opening`, `opening_to_them_surface`, `address_to_building`, plus the Energy ADE hooks `ng3_building`, `ng3_thematic_surface`, `ng3_opening` |
| `bridge` | `bridge`, `bridge_constr_element`, `bridge_installation`, `bridge_furniture`, `bridge_room`, `bridge_thematic_surface`, `bridge_opening`, `bridge_open_to_them_srf`, `address_to_bridge` |
| `tunnel` | `tunnel`, `tunnel_installation`, `tunnel_furniture`, `tunnel_hollow_space`, `tunnel_thematic_surface`, `tunnel_opening`, `tunnel_open_to_them_srf` |

**Column rules** (every old column → new column is listed in `simplified_column_map.json`):
- Every "belongs to" key becomes one self reference, `parent_id`:
  - for example `building_parent_id`, `building_id`, `room_id`, `building_installation_id`, and the link from an
    opening to its wall;
  - when a row had more than one, the most specific is kept: a surface of a room points to the room, a window
    to its wall, and `root_id` still gives the building.
- `*_root_id` → `root_id`.
- `lodN_brep_id` → `lodN_multi_surface_id`. Both are `surface_geometry` roots.
- The address link tables become one `address_id` column. A feature with more than one address loses the extra
  ones.
- Every other column is kept once. A column is NOT NULL only if it is NOT NULL in every merged table.
- The Energy ADE columns of buildings, surfaces and openings are columns of `building`, for example
  `is_protected`, `total_surf_area`, `azimuth`, `is_adiabatic` and `area`. They are always nullable.

**Not merged:**
- `ng3_building_partition` (thermal zones, usage zones, building units) keeps its own table.
- Its `building_id`, and the foreign keys of `ng3_energy_perf_cert`, `ng3_qualified_attribute`,
  `ng3_refurbishment_measure` and `ng3_them_surf_to_thermal_zone`, now point to `building`.

```bash
python cim-database/er-diagram/simplify_schema.py
ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/build_er.py cim-database/er-diagram/schema_simplified.json
ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/render_pdf.py
```
