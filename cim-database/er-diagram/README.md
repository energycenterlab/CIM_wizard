# ER diagram: 3DCityDB 4.4 + Energy ADE 3.0 + Dynamizer ADE 1.0 (+ Synthesizer ADE 1.1)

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

## With the Synthesizer ADE: `3dcitydb_energyade_dynamizer_synthesizer.*`

The same diagram, built from a fresh snapshot of the live schema (`schema_synthesizer.json`, 21 Dec 2026), after
the CIM Synthesizer ADE 1.1 (`syn`, object classes 14000–14006) was registered on 65432:
- 109 tables, 1,246 columns and 403 foreign keys;
- 93 entities, 335 relationships and 843 attributes; the generalization `CITYOBJECT` has 52 children.

Against the 28 Nov snapshot, the only difference is the 8 `syn_` tables and their 17 foreign keys. They form a
ninth module, "Synthesizer ADE 1.1 (syn)", page 4 of the PDF, right after the Energy ADE and Dynamizer ADE:

| Table | In the ER model |
|---|---|
| `syn_synthesis`, `syn_synthesismethod` | CityObject subclasses, in the `CITYOBJECT` generalization |
| `syn_cityobject` | ADE hook: `SYN_CITYOBJECT_EXTENDS` (keys only, so DesignER warns, like `DYM_CITYOBJECT`) |
| `syn_attributeestimate`, `syn_geometryestimate`, `syn_objectorigin` | entities owned by `SYN_CITYOBJECT`, each pointing to a synthesis and a method; `SYN_GEOMETRYESTIMATE_GEOMETRY_BREP` goes to `SURFACE_GEOMETRY` |
| `syn_synthesisstep`, `syn_methodparameter` | entities owned by a synthesis or a method |
| `syn_synthesis.parentsynthesis_id` | recursive relationship `SYN_SYNTHESIS_PARENTSYNTHESIS` |

The `.er` file was not opened in DesignER this time. It comes from the same generator as the checked file above.

```bash
python cim-database/er-diagram/extract_schema.py cim-database/er-diagram/schema_synthesizer.json
ER_NAME=3dcitydb_energyade_dynamizer_synthesizer python cim-database/er-diagram/build_er.py cim-database/er-diagram/schema_synthesizer.json
ER_NAME=3dcitydb_energyade_dynamizer_synthesizer python cim-database/er-diagram/render_pdf.py
```

A module without tables is left out, so the files above still rebuild unchanged from `schema.json`.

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

## Simplified variant: as few tables as possible per module

`3dcitydb_energyade_dynamizer_simplified.{er,pdf,svg}` draws a merged schema, `schema_simplified.json`, written
by `simplify_schema.py`. It is a design proposal: the database is not changed.

| | Tables | Entities | Relationships |
|---|---|---|---|
| live schema | 101 | 85 | 320 |
| simplified | 30 | 24 | 66 |

**Three changes across the whole schema:**
1. **Geometry leaves the feature tables.** Every geometry column of a feature becomes a row of the one
   `geometry` table, which points to its owner (`cityobject_id`) and says which property the row is (`lod`,
   `property`). This covers `lodN_multi_surface_id`, `lodN_solid_id`, implicit representations, terrain
   intersections, multi-curves and `other_geom`. Implicit placements use `prototype_id`, `implicit_ref_point` and
   `implicit_transformation`.
   - A feature table is then attributes only, with one relationship to geometry instead of up to 13.
   - Kept in place: `cityobject.envelope`, `address.multi_point` and the geometry value of a generic attribute.
2. **`objectclass_id` stays only in `cityobject`.** The copies in the subclass tables held the same value.
3. **`index_table`**, 3DCityDB's own index bookkeeping, is left out.

**One table per family.** Each table uses single-table inheritance: the row's `objectclass_id` says what the row is.

| Module | Table | Merged from |
|---|---|---|
| Core | `cityobject` | `cityobject`, `citymodel` (a city model is a row), hooks `ng3_cityobject`, `dym_cityobject` |
| | `cityobject_attribute` | `cityobject_genericattrib`, `external_reference` |
| | `generic_cityobject` | `generic_cityobject`, `cityobjectgroup`, `ng3_urban_function_area` |
| | `cityobject_relation` (relationship) | `cityobject_member`, `group_to_cityobject`, `generalization`, `ng3_ctyobj_relation` (`source_id`, `target_id`, `kind`, `role`, `relation_type`) |
| | `address` | unchanged |
| Geometry, appearance | `geometry` | `surface_geometry`, `implicit_geometry`, `grid_coverage`, and every feature geometry column |
| | `surface_data` | `appearance`, `surface_data`, `tex_image`, `appear_to_surface_data` (`parent_id` = the appearance) |
| | `textureparam` (relationship) | unchanged |
| Metadata | `ade` | `ade`, `schema` (`parent_id` = the ADE) |
| | `objectclass`, `database_srs` | unchanged; `aggregation_info`, `schema_referencing`, `schema_to_objectclass` are relationships |
| Building | `building` | building, parts, rooms, installations, furniture, boundary surfaces, openings, address link, hooks `ng3_building`, `ng3_thematic_surface`, `ng3_opening` |
| Bridge | `bridge` | all 9 bridge tables |
| Tunnel | `tunnel` | all 7 tunnel tables |
| Relief | `relief` | `relief_feature`, `relief_component`, `tin_relief`, `masspoint_relief`, `breakline_relief`, `raster_relief`, `relief_feat_to_rel_comp` |
| Transportation | `transportation` | `transportation_complex`, `traffic_area` |
| Vegetation | `vegetation` | `solitary_vegetat_object`, `plant_cover` |
| Water | `waterbody` | `waterbody`, `waterboundary_surface`, `waterbod_to_waterbnd_srf` |
| Land use, furniture | `land_use`, `city_furniture` | unchanged (without geometry columns) |
| Dynamizer ADE | `dym_dynamizer` | `dym_dynamizer`, `dym_timeseries`, `dym_atomictimeseries`, `dym_timeseriescomponent`, `dym_sensorconnection`; `cityobject_id` points straight to the city object |
| Energy ADE | `ng3_zone` | `ng3_building_partition`, `ng3_occupants`, `ng3_address_to_building_unit` |
| | `ng3_construction` | `ng3_library`, `ng3_layered_construction`, `ng3_layer`, `ng3_material`, `ng3_optical_property` |
| | `ng3_schedule` | `ng3_schedule`, `ng3_schedule_component`, `ng3_time_series`, `ng3_weather_data` |
| | `ng3_system` | `ng3_device`, `ng3_solar_collector`, `ng3_storage_device`, `ng3_device_operation`, `ng3_resource`, `ng3_utl_ntw_connection` |
| | `ng3_attribute` | `ng3_qualified_attribute`, `ng3_energy_perf_cert`, `ng3_refurbishment_measure`, `ng3_suitability` |
| | `ng3_them_surf_to_thermal_zone` (relationship) | unchanged: `building` ↔ `ng3_zone` |

**Column rules inside a merged table** (`simplified_column_map.json` lists every original column and where it went):
- **`parent_id`.** "Belongs to" keys become one `parent_id`, for example room → building, window → wall, traffic
  area → complex, layer → construction, operation → device. When a row had several, the most specific is kept.
  - `root_id` gives the top-level building, bridge or tunnel.
  - Link tables that were really 1:N become `parent_id`: opening ↔ surface, appearance ↔ surface data, relief
    feature ↔ component, water body ↔ boundary surface.
- **Owner columns.** An Energy ADE record's owner (building, zone or city object) is one `cityobject_id`, because
  all three are city objects. The same holds for an appearance's owner (city object or city model).
- **Addresses.** Address link tables become one `address_id`, so a feature keeps one address.
- **Same name, same column.** A column is NOT NULL only if it was NOT NULL everywhere. The solar collector's `type`
  is kept apart as `collector_type`.

**What the proposal costs:**
- **Many-to-many links become one-to-many.** A surface shared by two appearances, a feature with two addresses, or
  an opening in two surfaces can't be stored as they are. The live data has none of these. Checked on 16 Dec 2026,
  each link table has exactly one row per child:
  - `appear_to_surface_data`: 12,860 rows;
  - `opening_to_them_surface`: 1,406,058;
  - `relief_feat_to_rel_comp`: 5,818;
  - `waterbod_to_waterbnd_srf`: 444;
  - `address_to_building`: 1.
- **Every row of a merged table is a CityObject.** This includes rows that were not CityObjects before: optical
  properties, sensor connections, qualified attributes, occupants.
- **Wide tables.** `ng3_system` has 99 columns and `ng3_schedule` 62; most are empty on any given row.

```bash
python cim-database/er-diagram/simplify_schema.py
ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/build_er.py cim-database/er-diagram/schema_simplified.json
ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/render_pdf.py
```
