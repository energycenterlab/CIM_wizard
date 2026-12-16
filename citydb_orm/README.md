# citydb-orm

Python models for **3DCityDB 4.x** with the **CityGML Energy ADE 3.0** and the **Dynamizer ADE**:
- **SQLAlchemy 2.0 + GeoAlchemy2:** one mapped class per table, with CityObject inheritance, relationships and PostGIS geometry.
- **Pydantic v2:** input and output schemas, with Energy ADE and Dynamizer domain rules.
- **Repositories:** the multi-table work in one call each.
- **psycopg 3:** the COPY escape hatch for bulk loads.

Status: pre-alpha. The models are generated from a snapshot of a 3DCityDB 4.4.0 database (SRID 32632) with
Energy ADE 3.0 beta 7 and Dynamizer ADE 1.0. They cover 101 tables, 58 of them CityObject subclasses.

```python
from citydb_orm import connect, session_factory
from citydb_orm.models import Building, CityObject
from citydb_orm.repository import BuildingRepository
from citydb_orm.schemas.building import BuildingIn

engine = connect("postgresql://user:pw@host:5432/citydb")          # psycopg 3; read_only=True for readers
Session = session_factory(engine)

with Session() as s:
    repo = BuildingRepository(s)
    out = repo.read(42)                       # BuildingOut: Energy ADE, surfaces, openings, Dynamizers
    print(out.ng3_building, out.boundary_surfaces[0].lod2_polygons)

    obj = s.get(CityObject, 42)               # polymorphic: a Building, a ThematicSurface, a DymDynamizer, ...
    near = repo.within((395000, 4990000, 396000, 4991000))            # envelope && box, in the DB SRID

    doc = BuildingIn.model_validate(payload)  # checked: shape, lengths, units, ranges, time order
    b = repo.add(doc)                         # cityobject, building, ng3_building, thematic_surface, ...
    s.commit()
```

## Layers

| Module | What |
|---|---|
| `citydb_orm.models` | Generated mapped classes (`Building`, `ThematicSurface`, `Ng3BuildingPartition`, `DymDynamizer`, …) and `t_<table>` Table objects |
| `citydb_orm.schemas._generated` | `<Class>Read` (`from_attributes`) and `<Class>Create` (input contract) for every table |
| `citydb_orm.schemas.building` | The vertical slice: `BuildingIn` / `BuildingOut` with Energy ADE, boundary surfaces, openings, generic attributes, Dynamizers, building parts |
| `citydb_orm.schemas.rules` | Domain rules, applied to every `*Create` schema |
| `citydb_orm.repository` | `CityObjectRepository` (get, by_gmlid, within, delete, update_envelope) and `BuildingRepository` (add, upsert, read) |
| `citydb_orm.bulk` | `copy_rows` (COPY) and `reserve_ids` (sequence ranges) |
| `citydb_orm.db` | `connect`, `session_factory`, `raw_connection`, `citydb_version` |

## How the schema is mapped

- **Inheritance.** A table whose primary key references a CityObject table and which stores classes (named in
  `objectclass.tablename`) is a subclass, with joined-table inheritance. Examples:
  - `Building(CityObject)`;
  - `Ng3SolarCollector(Ng3Device(CityObject))`;
  - `DymAtomicTimeseries(DymTimeseries(CityObject))`.

  The `objectclass_id` columns along the chain are one attribute.
- **Discriminator.** The discriminator is `objectclass.tablename` of the row's `objectclass_id`, evaluated in SQL.
  It does not depend on the object class ids an ADE received when it was registered, which differ between
  databases. Rows of classes with no mapped table load as `CityObject`.
- **Object class of new objects.** A new object names its class:
  - set `objectclass_name` (for example `"BuildingWallSurface"`, `"PartyWallSurface"` or `"BuildingPart"`);
  - or rely on the class default (`Building` → `"Building"`).

  The id is looked up in the target database at flush. Tables that store several concrete classes and have no
  default (such as `thematic_surface`) refuse to flush until a class is named.
- **ADE hooks.** These tables add columns to a core class: `ng3_building`, `ng3_thematic_surface`, `ng3_opening`,
  `ng3_cityobject` and `dym_cityobject`.
  - Each is a 1:1 relationship named after the hook table, for example `building.ng3_building`.
  - Saves and deletes cascade to it.
- **Foreign keys.** Each foreign key gives a many-to-one relationship named after the column without `_id`
  (`lod2_multi_surface`, `building_parent`). It also gives a collection on the referenced class
  (`building.boundary_surfaces`, `building.building_parts`, `cityobject.generic_attributes`). The exception is the
  hub tables (`surface_geometry`, `objectclass`, …), which get no collection.
- **Column types.**
  - NUMERIC 0/1 flags (`is_solid`, `is_heated`, …) are `bool`.
  - Measures are `float`.
  - `numeric(p,0)` columns are `int`.
  - Geometry is GeoAlchemy2. In Pydantic it is EWKT text; hex EWKB is used for PolyhedralSurface and TIN, which
    shapely cannot represent.
- **Name clashes.** A subclass column named like one of its ancestor's columns is renamed with a prefix
  (`Ng3SolarCollector.solar_collector_type`). The `class` column is `class_`.
- **Other schemas.** A schema other than `citydb` is handled by `connect(url, schema="name")`, through a
  `schema_translate_map`.

## Domain rules (input only)

`*Create` schemas refuse unknown keys and check the following:
- Energy ADE measures carry their unit in `<x>_uom`.
- Areas, volumes, thicknesses, capacities, powers and counts are not negative.
- Ratios and efficiencies are 0..1, or 0..100 when the unit is `%`.
- Azimuth is 0..360 and inclination 0..180.
- Time order holds: construction ≤ demolition, `period_begin` ≤ `period_end`, `starttime` ≤ `endtime`.
- A Dynamizer names its `attributeref` and has exactly one data source.
- A Dynamizer's `starttime` and `endtime` are ISO 8601.
- Dynamizer gaps are ISO 8601 durations.
- Repetitions are at least 1.

Data already in a database is read as stored: `*Read` schemas do not apply the rules.

## Writes and deletes

Deletes call `citydb.del_cityobject(bigint[], 0)`. In a database whose ADEs were installed with the 3DCityDB ADE
Manager, that function also deletes the ADE rows. Geometry is written the way the 3DCityDB importer writes it: a
`surface_geometry` root with one row per polygon. `cityobject.envelope` is computed by
`citydb.env_cityobject` after `add`.

## Regenerating

```bash
CITYDB_URL=postgresql://user:pw@host:5432/citydb python tools/introspect.py src/citydb_orm/snapshot/citydb_v4.json
python tools/generate.py          # rewrites models/_generated.py and schemas/_generated.py
```

The snapshot holds structure only: tables, columns, defaults, keys, object classes and ADEs. It holds no rows and
no credentials. It also contains the object classes of the database it was taken from. For example, the source
database registers a custom `WeatherStation` class in the `cityobject` table.

## Tests

```bash
pytest -m "not db and not live"                       # mapping, schemas, rules: no database
docker run -d --name citydb-orm-test -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=test -e SRID=32632 \
    3dcitydb/3dcitydb-pg:4.4.2
CITYDB_TEST_URL=postgresql://postgres:test@127.0.0.1:55432/postgres pytest -m db
CITYDB_LIVE_URL=postgresql://reader:pw@host:5432/citydb pytest -m live    # read-only
```

The `db` tests run against a throwaway container. They create the ADE tables from the models and register the
ADE object classes from the snapshot. Each test rolls back.
