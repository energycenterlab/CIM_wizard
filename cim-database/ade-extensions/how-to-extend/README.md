# Extending the 3DCityDB 4.4 schema (Torino DB on 65432)

You can add information to the 3DCityDB in four ways. They are ordered from the lightest to the
heaviest. Choose the lightest one that does the job.

| Way | Schema change | Importer/Exporter sees it | Gateway sees it | Use it when |
|---|---|---|---|---|
| 1. Generic attribute | none | yes (`gen:*Attribute`) | yes, already | a few named values per city object |
| 2. Own table in your own schema | new schema + table | no | after you add a query | your own data: results, time series, links |
| 3. New column on a `citydb` table | `ALTER TABLE` | no (ignored) | after you add a query | almost never, see the warnings |
| 4. ADE (new namespace) | new `<prefix>_*` tables + registry rows | only with a Java ADE extension | after you add a query | the data must travel as CityGML |

The DB already uses all of these except 3:
- 1.33 M generic attributes, such as `age_class`, `windowCount` and `storeyElevation`;
- the schemas `cim_ts` (time series) and `cim_transit` (GTFS);
- two ADEs, the Energy ADE (`ng3`, object classes 11001–11143) and the Dynamizer ADE (`dym`, 12000–12005).

---

## 1. Generic attribute (no schema change)

Every city object can have any number of name/value pairs in `citydb.cityobject_genericattrib`.
The `datatype` column picks the value column:

| datatype | meaning | value column |
|---|---|---|
| 1 | string | `strval` |
| 2 | integer | `intval` |
| 3 | real | `realval` |
| 4 | URI | `urival` |
| 5 | date | `dateval` |
| 6 | measure | `realval` + `unit` |
| 7 | set (group of attributes) | children point to it with `parent_genattrib_id` |
| 8 | blob | `blobval` |
| 9 / 10 | geometry | `geomval` / `surface_geometry_id` |

A plain attribute has `parent_genattrib_id` NULL and `root_genattrib_id` equal to its own `id`. All
1.33 M rows in this DB follow that rule.

```sql
-- renovation year 2015 for building b_6552
WITH n AS (SELECT nextval('citydb.cityobject_genericatt_seq') AS id)
INSERT INTO citydb.cityobject_genericattrib (id, root_genattrib_id, attrname, datatype, intval, cityobject_id)
SELECT n.id, n.id, 'renovation_year', 2, 2015, co.id
FROM n, citydb.cityobject co
WHERE co.gmlid = 'b_6552';

-- a measure: 6.5 kW of PV
WITH n AS (SELECT nextval('citydb.cityobject_genericatt_seq') AS id)
INSERT INTO citydb.cityobject_genericattrib (id, root_genattrib_id, attrname, datatype, realval, unit, cityobject_id)
SELECT n.id, n.id, 'pv_peak_power', 6, 6.5, 'kW', co.id
FROM n, citydb.cityobject co
WHERE co.gmlid = 'b_6552';

-- read it back
SELECT co.gmlid, ga.attrname, ga.intval, ga.realval, ga.unit
FROM citydb.cityobject_genericattrib ga
JOIN citydb.cityobject co ON co.id = ga.cityobject_id
WHERE co.gmlid = 'b_6552' AND ga.attrname IN ('renovation_year', 'pv_peak_power');
```

- **Bulk load:** put `nextval(...)` in a subquery per row, so that each row gets its own id.
- **Delete:** deleting the building deletes its generic attributes too, through the 3DCityDB delete functions.
- **Export:** the Importer/Exporter writes them as `<gen:intAttribute name="renovation_year">`. The gateway
  already returns them (`read_generic_attributes` in `citydb_gateway/app/citydb/buildings.py`).
- **Limits:** there is no type checking, no constraint and no foreign key, every value is one more row, and
  filtering by value always needs a join. This is fine for descriptive values. Use way 2 for numbers you
  query or compute with.

## 2. Your own table in your own schema (recommended for project data)

Keep the `citydb` schema exactly as 3DCityDB made it. Put your data next to it and link it to
`citydb` by id:

```sql
CREATE SCHEMA IF NOT EXISTS cim_ext;

-- 1:1 with a building (a "side table")
CREATE TABLE cim_ext.building_energy (
    building_id     bigint PRIMARY KEY
                    REFERENCES citydb.building (id) ON DELETE CASCADE,
    renovation_year integer,
    epc_class       text,
    heating_kwh_m2  double precision,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- 1:n, with its own geometry
CREATE TABLE cim_ext.pv_system (
    id          bigserial PRIMARY KEY,
    building_id bigint NOT NULL REFERENCES citydb.building (id) ON DELETE CASCADE,
    peak_kw     double precision,
    tilt_deg    double precision,
    geom        geometry(PolygonZ, 32632)
);
CREATE INDEX ON cim_ext.pv_system (building_id);
CREATE INDEX ON cim_ext.pv_system USING gist (geom);

-- use it
SELECT co.gmlid, e.renovation_year, sum(p.peak_kw) AS pv_kw
FROM citydb.cityobject co
JOIN cim_ext.building_energy e ON e.building_id = co.id
LEFT JOIN cim_ext.pv_system p ON p.building_id = co.id
GROUP BY co.gmlid, e.renovation_year;
```

- **Why this is the safe default:** you get real types, constraints and indexes. 3DCityDB updates,
  ADE registration and the Importer/Exporter never touch the table.
- **Deletes:** `ON DELETE CASCADE` cleans up your rows when the Importer/Exporter or `del_building`
  deletes a building. `cim_ts` and `cim_transit` have no foreign key into `citydb` today, so their
  rows would be left behind.
- **The other side:** the data is not part of CityGML exports. If someone must receive it as CityGML,
  that is way 4.

## 3. New column on an existing `citydb` table

```sql
ALTER TABLE citydb.building ADD COLUMN cim_renovation_year integer;   -- nullable, prefixed name
```

It works, but you should know what you give up:
- **Importer/Exporter:** it lists its columns explicitly, so it never fills the column on import and
  never exports it. If the column is `NOT NULL` without a default, every import fails.
- **Rebuilds:** a fresh 3DCityDB setup, or a schema re-created from its scripts, will not have the
  column. Keep the `ALTER` in a migration file in this repo.
- **Delete functions** and **ADE registration** are not affected: they do not regenerate tables.
- **Performance:** a side table (way 2) costs one primary-key join, so the column saves almost nothing.

Use it only for something temporary, or for a cache column that you can rebuild at any time.

## 4. An ADE: new namespace, new classes, new properties

An ADE (Application Domain Extension) is the CityGML way to extend the data model. You write an XML
schema with its own namespace. The 3DCityDB **ADE Manager** turns that schema into tables and
registers it. An ADE can do two things:

1. **Add a property to an existing class.** The element joins the class's hook, for example
   `substitutionGroup="bldg:_GenericApplicationPropertyOfAbstractBuilding"`.
2. **Add a new feature type**, derived from `core:AbstractCityObjectType`, with its own properties.

`example-ade/schema/cim-example-ade.xsd` does both. It adds `cim:renovationYear` to every building,
and a new `cim:PVSystem` feature that is attached to buildings through `cim:pvSystem`.

### Step 1: Transform (XSD to tables). This touches no database.

```bash
cd cim-database/ade-extensions/how-to-extend
./transform.sh example-ade/schema/cim-example-ade.xsd example-ade "CIM example ADE" cimx 13000 \
    http://www.polito.it/cim/ade/example/1.0
```

The arguments, in order:
- the schema;
- the output folder;
- the ADE name;
- a short **db prefix** (here `cimx`);
- the **first object class id**: 13000 is free, because 11001–11143 and 12000–12005 are taken;
- the **namespace** to transform.

The GUI does the same thing from the ADE Manager tab, but only when it is started with the
`IMPEXP_OPTS` flags. See `cim-database/ade-extensions/dynamizer-ade-1.0/README.md`.

The real output of that command is in `example-ade/`:

```sql
CREATE TABLE cimx_building (            -- the injected property: one row per building that has it
    id BIGINT NOT NULL,                 -- = building.id
    renovationyear INTEGER,
    PRIMARY KEY (id));
CREATE TABLE cimx_pvsystem (            -- the new feature type, object class 13000
    id BIGINT NOT NULL,                 -- = cityobject.id
    building_pvsystem_id BIGINT,        -- -> cimx_building.id (ON DELETE SET NULL)
    installationyear INTEGER,
    peakpower NUMERIC, peakpower_uom VARCHAR(1000),
    tilt NUMERIC, tilt_uom VARCHAR(1000),
    PRIMARY KEY (id));
```

This follows the same pattern as the Energy ADE (`ng3_building`) and the Dynamizer ADE
(`dym_cityobject`). Properties added to an existing class live in a `<prefix>_<class>` table that
shares the class's id.

### Step 2: Review `schema-mapping/schema-mapping.xml`

- `pvSystem` comes out as `relationType="association"`. As a result, deleting a building only sets
  `building_pvsystem_id` to NULL, and its PV systems stay in the DB. Change it to
  `relationType="composition"` if PV systems should be deleted with their building. This is the same
  edit as for the Dynamizer ADE.
- If you run Transform again, it overwrites this file, so re-apply your edits.

### Step 3: Register, on a clone first

ADE Manager → **Register ADE**, with the package folder. Registration:
- runs `CREATE_ADE_DB.sql` in the `citydb` schema;
- adds rows to `citydb.ade`, `schema`, `schema_to_objectclass`, `objectclass` and `aggregation_info`.
  The namespace and the prefix are recorded in `citydb.schema`;
- generates the `del_cimx_*` and `env_cimx_*` functions;
- updates `del_cityobject` and `env_cityobject`.

Use the routine that already worked for the Dynamizer ADE:
1. `cim-database/dynamizer/rehearsal/clone_65432.sh` (about a minute) builds a clone.
2. `snapshot.sh` before and after, then diff the two snapshots.
3. Test deletes on the clone.
4. Then go live: first a `pg_dump`, then Register.

To undo, use ADE Manager → **Remove ADE**.

### Step 4: Load data

There is no Importer/Exporter support, so load the data with SQL, FME or a Python loader:

```sql
BEGIN;
-- the building needs its row in the injection table before a PV system can point to it
-- (the same rule as "a zone's building needs an ng3_building row")
INSERT INTO citydb.cimx_building (id, renovationyear)
SELECT id, 2015 FROM citydb.cityobject WHERE gmlid = 'b_6552'
ON CONFLICT (id) DO UPDATE SET renovationyear = EXCLUDED.renovationyear;

-- a new feature = a cityobject row with its class id + a row in its own table
WITH co AS (
    INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, creation_date, lineage)
    VALUES (nextval('citydb.cityobject_seq'), 13000, 'pv_b_6552_1', now(), 'cim_pv_2026')
    RETURNING id)
INSERT INTO citydb.cimx_pvsystem (id, building_pvsystem_id, peakpower, peakpower_uom, tilt, tilt_uom, installationyear)
SELECT co.id, b.id, 6.5, 'kW', 30, 'deg', 2021
FROM co, citydb.cityobject b WHERE b.gmlid = 'b_6552';
COMMIT;
```

### Step 5: Import and export

- **Importer/Exporter:** it reads and writes ADE content only with a Java **ADE extension**, which
  is a citygml4j ADE module plus an Importer/Exporter plugin. The HFT one for the Energy ADE is an
  example. Without such an extension, ADE data is skipped on import and missing on export. This is
  why thermal zones do not export from 65432.
- **Gateway:** for the gateway and the viewers, add a query to `citydb_gateway`. That is the same work
  as for way 2.

### When is an ADE worth it?

Only when the data has to leave the DB as CityGML, with a schema that other tools can validate. For
data that only your own services read, way 2 gives the same tables, the same joins and the same
performance, without the registry, the generated functions or the clone-and-register routine.

---

## Safety checklist (ways 2–4 on the live DB)

1. **Backup first:**
   `docker exec citydb-v4-4.4.0 pg_dump -U cim_wizard_user -d citydb -Fc > ~/cim/cim-database/backups/citydb65432_<what>_<UTC>.dump`
2. **Try it on a clone** with `clone_65432.sh`. This is required for way 4 and cheap for ways 2–3.
3. **Keep every DDL statement in a file** in this repo, so the change can be rebuilt and reviewed.
4. **Afterwards**, export one building with the Importer/Exporter (`export -i b_42145`) to check that
   nothing broke.
