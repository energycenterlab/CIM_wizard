# Dynamizer ADE 1.0 for the 3DCityDB 4.4 (CityGML 2.0)

This is the ADE extension package for registering the TUM Dynamizer ADE (namespace
`http://www.citygml.org/ade/dynamizer_ade/1.0`) next to the Energy ADE 3.0 beta 7 in the Torino
3DCityDB. The plan is in `.agents/plans/arch-citydb-dynamizer.md`.

| Path | Content |
|---|---|
| `schema/dynamizer-ade-1.0.xsd` | the ADE XML schema (see the header comment for its source and the two changes made) |
| `LICENSE` | Apache License 2.0 of the source schema |
| `3dcitydb/`, `schema-mapping/` | written by ADE Manager's **Transform** (step 3 below), not by hand |

## Schema check (2026-11-27)

- The XSD compiles offline against the CityGML 2.0 and GML 3.1.1 schemas bundled in
  citygml4j 2.13.1, with 0 errors. GML 3.1.1 itself needs lax mode (a known flaw).
- It declares these global elements: `Dynamizer`, `dynamizers` (the hook on every city object),
  `SensorConnection`, `AbstractTimeseries`, `AtomicTimeseries`, `CompositeTimeseries` and
  `TimeseriesComponent`.
- A test file validates: a Building with a `gen:measureAttribute` and a nested Dynamizer that
  carries generic attributes and a SensorConnection whose `sensorLocation` is an xlink.

## Rehearsal clone

| | |
|---|---|
| Container | `citydb-v4-dynclone` on eclab3, image `3dcitydb/3dcitydb-pg:13-3.2-4.4.0` (the same as live) |
| Port | `127.0.0.1:65433` on the server only |
| Content | the full schema of 65432 plus its registry tables (`ade`, `schema`, `objectclass`, ...) and its database `search_path`; no city objects |
| Check | `snapshot.sh` on live vs clone: 0 differences in DDL (23,619 lines), in the 262 function definitions, in the registry data and in the 18 `citydb` sequence values. The first clone lacked the sequence values, so Register failed with `duplicate key ... ade_pk (id)=(1)`. Live is not affected: its `ade_seq` already stands at 1. |
| Scripts | `cim-database/dynamizer/rehearsal/clone_65432.sh`, `snapshot.sh` |
| Server work dir | `~/cim/cim-database/dynamizer-rehearsal/` (dumps, `snap_A_live`, `snap_A_clone`) |
| Remove | `docker rm -f -v citydb-v4-dynclone` |

## Transform result (done 2026-11-27, reviewed)

The GUI Transform failed silently on Java 21.
- **Cause:** the ADE Manager's graph library (AGG) uses three JDK-internal XML packages. The
  resulting `java.lang.IllegalAccessError` is not caught by the GUI.
- **What I did:** ran the transformation headless with those packages exported, using
  `cim-database/dynamizer/rehearsal/transform_headless.sh <xsd> <out>`. The output is
  `3dcitydb/` and `schema-mapping/`.
- **For the GUI:** start it with the same flags (see step 0).

**Review of the generated files**

- **Tables:**
  - `dym_dynamizer`: `attributeref`, `starttime`/`endtime` as text plus their gml attributes,
    `cityobject_dynamizers_id` (owner), `dynamicdata_id`, `linktosensor_id`;
  - `dym_sensorconnection`, which has its own sequence;
  - `dym_timeseries`, `dym_atomictimeseries` (TEXT for TVP/DR/O&M);
  - `dym_timeseriescomponent`;
  - the hook table `dym_cityobject`.
  - All ids are BIGINT, and every feature table has a foreign key to `cityobject`.
- **Object classes:**

  | Class | Id |
  |---|---|
  | Dynamizer | 12000 |
  | AbstractTimeseries | 12001 |
  | SensorConnection | 12002 |
  | AtomicTimeseries | 12003 |
  | CompositeTimeseries | 12004 |
  | TimeseriesComponent | 12005 |

  There is no overlap with the Energy ADE's 11001–11143.
- **`sensorLocation`** became a TEXT column (generic XML), not a foreign key. Store the gml:id
  reference there (e.g. `#TZ_LAB`). The owner link is the `dynamizers` hook, which is a real
  foreign key.
- **Hand edit in `schema-mapping.xml`:** `relationType="composition"` on `dynamizers`,
  `dynamicData` and `component`.
  - Why: the generated mapping had the `dynamizers` hook as an *association*. Registration turns
    this into `aggregation_info.is_composite`, which the generated delete functions use, so
    deleting a zone would have left its Dynamizers orphaned.
  - `TimeseriesComponent.timeseries` stays an association, so components can share a series.
  - The untouched file is `cim-database/dynamizer/rehearsal/schema-mapping.generated.xml`.
  - The edited mapping parses with impexp's `SchemaMappingUtil` against the core 3DCityDB
    mapping.
- **Before using a Dynamizer:** the owner needs a row in `dym_cityobject` (id = owner
  `cityobject.id`).

## Rehearsal results on the clone (2026-11-27)

Registered with ADE Manager 2.3.3 (GUI started with `IMPEXP_OPTS`). The Importer/Exporter
reconnects and only warns: "Dynamizer ADE 1.0 registered in the database but not supported".

**What registration changed** (snapshot `B_clone` vs `A_clone`, see `snapshot.sh`):

| Area | Change |
|---|---|
| Registry | `ade` id 2, `schema` id 2, objectclass 12000–12005, +6 `schema_to_objectclass`, +4 `aggregation_info` (all `is_composite = 1`) |
| Sequences | `ade_seq` 1→2, `schema_seq` 1→2, new `dym_sensorconnection_seq` |
| New functions | 12 `del_dym_*` (array and single id), 6 `env_dym_*` |
| `del_cityobject`, `env_cityobject` | only additions: `dym` branches for 12000–12005 and the `dym_cityobject` hook |
| `del_ng3_building_partition`, `del_opening`, `del_bridge_opening` | regenerated in a different order: the same lines (212/257/254) in a different block order, so the same rows are deleted |
| `env_ng3_*`, all other `del_ng3_*` | unchanged (identical definitions) |

**Delete behaviour** (`cim-database/dynamizer/rehearsal/test_dynamizer_delete.sql`, rolled
back). The state is counted as building, zone, zone attribute, hook, Dynamizer, Dynamizer
attribute, time series, sensor connection.

| Test | Result |
|---|---|
| Before | `1 2 1 1 2 1 3 1` |
| Delete the zone | `1 0 0 0 0 0 0 0`: the building stays, everything under the zone is removed |
| Delete the building | `0 0 0 0 0 0 0 0`: Energy ADE → zone → Dynamizer cascade |
| Delete one Dynamizer | `1 2 1 1 0 0 0 0` |
| `del_cityobjects_by_lineage(run, 12000)` | `1 2 1 1 0 0 0 0` |
| Orphaned `dym` rows | 0 |
| `env_cityobject` on zone and Dynamizer | runs, returns NULL (no geometry) |

**Remove ADE (the rollback path) works** (snapshot `C_clone` vs `A_clone`):
- `ade` holds only the Energy ADE again; there are 0 `dym_` tables, 0 `dym_` sequences and no
  objectclass ≥ 12000.
- All registry tables equal the baseline.
- `del_cityobject` and `env_cityobject` are back to their original bodies.
- What remains:
  - The three regenerated functions keep their new block order. The whole DDL equals the
    baseline as a multiset of lines.
  - `ade_seq`/`schema_seq` stay at 2, and the rolled-back test left gaps in `cityobject_seq`.

**Not verified yet:** an Importer/Exporter export of a real building with the ADE registered
(the clone has no geometry). Check it on live after the install.

## Live install on 65432 (runbook)

| Step | Who | What |
|---|---|---|
| 1 | Claude | Full backup: `docker exec citydb-v4-4.4.0 pg_dump -U cim_wizard_user -d citydb -Fc > ~/cim/cim-database/backups/citydb65432_pre_dynamizer_<UTC>.dump`, then check it with `pg_restore -l`. (`scripts/backup-db.sh` targets `cim-integrateddb`, not this container.) |
| 2 | Claude | Fresh `snapshot.sh citydb-v4-4.4.0 A_live`. |
| 3 | You | GUI with `IMPEXP_OPTS`: Database tab → set the connection back to `130.192.238.11:65432` → **Connect** (the log must show `@130.192.238.11:65432/citydb`) → ADE Manager → package `…/dynamizer-ade-1.0` → **Register ADE** → **Fetch ADEs**. |
| 4 | Claude | `snapshot.sh … B_live`. The diff must match the clone's (same added functions, same 5 changed functions, same registry rows). |
| 5 | Claude | Run `test_dynamizer_delete.sql` on live. It rolls back and only leaves sequence gaps. |
| 6 | You or Claude | Export one building (e.g. `b_42145`) with the Importer/Exporter to confirm export still works. |
| Rollback | You | ADE Manager → select **Dynamizer ADE** → **Remove ADE**. If that fails, restore the step 1 dump. |

Remove the clone after step 6: `docker rm -f -v citydb-v4-dynclone`.

### Done on 2026-11-27

| Step | Result |
|---|---|
| 1 Backup | `~/cim/cim-database/backups/citydb65432_pre_dynamizer_20261127T162344Z.dump` on eclab3: 795 MB, taken in 2.5 min, 1,430 TOC entries, data for all 95 `citydb` tables |
| 2 Snapshot A_live | identical to the clone's baseline |
| 3 Register | `citydb.ade` id 2, *Dynamizer ADE* 1.0, prefix `dym`, registered 16:27:43 UTC; 6 `dym_` tables; objectclass 12000–12005 |
| 4 Diff | +18 `del_dym_*`/`env_dym_*` functions. **Only `del_cityobject` and `env_cityobject` changed.** The three functions that were reordered on the clone kept their original bodies on live, because the generator's ordering is not deterministic. Registry: only additions (fully sorted diff). Sequences: `ade_seq` and `schema_seq` went to 2, and `dym_sensorconnection_seq` is new. |
| 5 Delete test | same results as on the clone; rolled back, leaving 0 test objects and 0 `dym` rows |
| 6 Export | impexp CLI `export -i b_42145` from 65432 worked: 1 building, 120 walls, 110 windows, 696 geometries, "successfully finished". The thermal zone `b_42145_zone_0` is not exported because the HFT `energy-ade-3-citydb-beta7-0.4` extension has no exporter for thermal zones or building partitions. That limitation existed before and is unrelated to this ADE. (A comparison export from 25432 aborts for another existing reason: it cannot instantiate `nrg3:PartyWallSurface`.) |
| Clone | removed. The snapshots and dumps stay in `~/cim/cim-database/dynamizer-rehearsal/` (5.3 MB) |

**Loader notes:**
- A Torino ThermalZone needs its building to have a row in `ng3_building`.
- A Dynamizer's owner needs a row in `dym_cityobject`.

## ADE Manager steps (Importer/Exporter 5.5.3 GUI on the laptop)

0. **Start the GUI with the module flags.** Close the running GUI first. This is needed for
   Transform, and is the safe choice for Register and Remove too.

   ```bash
   IMPEXP_OPTS="--add-exports java.xml/com.sun.org.apache.xerces.internal.dom=ALL-UNNAMED --add-exports java.xml/com.sun.org.apache.xerces.internal.parsers=ALL-UNNAMED --add-exports java.xml/com.sun.org.apache.xml.internal.serialize=ALL-UNNAMED" ~/3DCityDB-Importer-Exporter/3DCityDB-Importer-Exporter
   ```

1. **Open the tunnel** and leave it running:

   ```bash
   ssh -N -L 65433:127.0.0.1:65433 eclabuser@130.192.238.11
   ```

2. **Database tab:** create a new connection named `dynclone-65433` with these settings:
   - host `localhost`, port **65433**, database `citydb`, schema `citydb`;
   - user `cim_wizard_user`, with the same password as 65432.

   Then click **Connect**. The log must show 3DCityDB 4.4.0 and SRID 32632. **Before steps 3
   and 5, make sure the connection in use is 65433 and not the live `Cloud3-citydb442` / 65432.**

3. **(Done headless, see above. Only needed to redo it.) ADE Manager tab → ADE Transformation:**
   1. In **XML Schema (XSD)**, choose `cim-database/ade-extensions/dynamizer-ade-1.0/schema/dynamizer-ade-1.0.xsd`,
      then click **Read XML Schema**.
   2. In the namespace table, tick only `http://www.citygml.org/ade/dynamizer_ade/1.0`.
   3. Fill in the fields:
      - Name: `Dynamizer ADE`
      - Description: `CityGML 2.0 Dynamizer ADE 1.0 (TUM)`
      - Version: `1.0`
      - Database prefix: `dym`
      - Initial object class ID: `12000` (the Energy ADE uses 11001–11143)
   4. Set **Output folder** to `cim-database/ade-extensions/dynamizer-ade-1.0`, then click
      **Transform**.
   5. Expect `3dcitydb/postgreSQL/CREATE_ADE_DB.sql`, `DROP_ADE_DB.sql` and
      `schema-mapping/schema-mapping.xml` in that folder.

4. **Review:** done (see "Transform result"). If you re-run Transform, it overwrites
   `schema-mapping.xml`, so re-apply the three `composition` edits.

5. **ADE Registration** (clone only):
   1. Set **ADE extension package** to `cim-database/ade-extensions/dynamizer-ade-1.0`.
   2. Click **Register ADE**.
   3. If an "Installed Script" window appears, save its text to
      `cim-database/dynamizer/rehearsal/installed_script_clone.sql`.

6. **ADE Operations → Fetch ADEs:** the table must show two rows, `Energy ADE` (`ng3`) and
   `Dynamizer ADE` (`dym`).

7. **Snapshot B and diff** (from the repo root):

   ```bash
   ssh eclabuser@130.192.238.11 'bash -s' -- citydb-v4-dynclone B_clone < cim-database/dynamizer/rehearsal/snapshot.sh
   ```

   ```bash
   ssh eclabuser@130.192.238.11 'cd ~/cim/cim-database/dynamizer-rehearsal && diff snap_A_clone/functions.tsv snap_B_clone/functions.tsv'
   ```

   - Expected: new `del_dym_*`/`env_dym_*` functions, plus changes to `del_cityobject` and the
     envelope hook.
   - **Not acceptable:** any changed `del_ng3_*` line. In that case, remove the ADE from the
     clone, then register it by hand with the reviewed SQL.
