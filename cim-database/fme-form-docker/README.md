# FME Form in Docker on eclab-cloud3

FME Form 2026.3 runs here as a headless engine (the `fme` command, no Workbench). It runs FME workspaces on the server, next to the 3DCityDB containers, instead of on the 15 GB workstation.

## Why a container
- **Server OS.** eclab-cloud3 runs Ubuntu 20.04. FME dropped support for it in 2024.0, so FME runs in an Ubuntu 24.04 container.
- **Resources.** The host has 32 vCPU and 125 GB RAM. The service is capped at 48 GB.
- **Network.** The container reaches the databases at `130.192.238.11:<port>` or at `host.docker.internal:<port>`.

## Layout (server: `~/cim/cim-database/fme-form-docker/`)
| Path | What | In git |
|---|---|---|
| `Dockerfile`, `docker-compose.yml` | image and service | yes |
| `tools/` | `patch_fmw.py` (Torino/65432 copy of the Energy ADE workspace), `split_gml.py` (stream-split a CityGML), `seed_conn.py` + `conn_test.py` (named DB connection without Workbench), `run_ws.sh` (detached run with memory/disk monitor and disk watchdog) | yes |
| `installer/` | `fme-form-2026.3_…ubuntu.24.04_amd64.deb`, needed only to build | no |
| `state/machine/` | `fme.uuid` (machine id the node-locked licence is bound to, do not delete) and, since activation, `fme_license.fmelic` | no |
| `state/fme/` | mounted at `/root/.fme` (its `Licenses/` is empty; the activated licence is in `state/machine/`) | no |
| `state/safe-software/` | shared named-connection store: `FME/fme_userconnection.data` (600) + `FME/fme_sharedKey.fmekey` | no |
| `state/config/` | `Feature Manipulation Engine.conf` (APPLY_SETTINGS, incl. the shared-store settings) | no |
| `work/` | `workspaces/`, `data/`, `logs/`, `tmp/` (FME_TEMP), mounted at `/work` | no |

## Build
```bash
cd ~/cim/cim-database/fme-form-docker && docker compose build fme
```

## Licence (once, done by the licence holder)
The licence is node-locked to `state/machine/fme.uuid`. The hostname and MAC are pinned in the compose file, so the licence survives rebuilds and restarts. Activate it with your own serial:
```bash
cd ~/cim/cim-database/fme-form-docker && docker compose run --rm --entrypoint fmelicensingassistant fme --serial <YOUR-SERIAL>
```
Check it: the second line of the banner shows the licence type, e.g. "FME Student Edition (node locked-crc)".
```bash
cd ~/cim/cim-database/fme-form-docker && docker compose run --rm fme
```
- `--key` (instead of `--serial`) prints the registration key, if Safe asks for it.
- **Registration key.** Before activation it was `2-018-799-145`, and it was the same across separate runs (checked 2026-11-19).
- **Do not copy the workstation's licence file here.** It belongs to that machine's id.
- **Whether a second activation is allowed** under a Student Edition serial depends on its terms. Ask Safe Software if activation is refused.

## Database connections (set up 2026-11-20: `torino_citydb_65432`)
- **How it was done (headless, no Workbench):**
  - The 4 `APPLY_SETTINGS` below switch FME to a shared store in `/root/.Safe Software/FME`. FME then generates `fme_sharedKey.fmekey` itself.
  - `tools/seed_conn.py` inserts the connection row straight into that store (SQLite). FME's own API (`fmewebservices.updateNamedConnection`) always needs libsecret to write, even for the shared store, so it can't be used headless. FME reads plain (non-`fme_protect:`) values fine.
  - Seed or replace a connection, with the password on stdin (never on the command line):
    ```bash
    <print password> | ssh eclabuser@130.192.238.11 'cd ~/cim/cim-database/fme-form-docker && docker compose run --rm -T --entrypoint python3 -v "$PWD/tools:/tools:ro" fme /tools/seed_conn.py "/root/.Safe Software/FME/fme_userconnection.data" torino_citydb_65432 HOST=130.192.238.11 PORT=65432 DATASET=citydb USER_NAME=cim_wizard_user SSLMODE=prefer TARGET_SESSION_ATTRS=any --replace'
    ```
  - Check it without writing anything: `docker compose run --rm -T -v "$PWD/tools:/tools:ro" fme /tools/conn_test.py torino_citydb_65432`. It logs "Connected to PostgreSQL server … on port 65432" into `/work/logs/conn_test.log`.
  - **The password is stored in plain text** in that store. The file is chmod 600, inside root-owned 700 folders under `state/` (mode 700).
- **Personal connections can't be copied here.** FME 2024+ encrypts a "personal" named connection (`~/.Safe Software/FME/fme_userconnection.data`) with a key held in the desktop keyring (libsecret / GNOME Keyring). The headless container has no keyring, so a copied store reads as empty. Tested 2026-11-19.
- **Alternative: a shared store made in Workbench.** It is encrypted with a portable key file:
  1. On a machine with Workbench, mark the connection as **Shared**. This writes `fme_userconnection.data` and `fme_sharedKey.fmekey` to the shared folders.
  2. Copy both files into the container's `/root/.Safe Software/FME/`, as root through the container, because the folder is root-owned.
  3. Point FME at them. The settings persist in `state/config`:
     ```bash
     docker compose run --rm fme APPLY_SETTINGS Security/FME_SECURITY_CONNECTION_STORAGE_SHARED_DATABASE_DEFAULT_CONNECTION_VISIBILITY SHARED
     docker compose run --rm fme APPLY_SETTINGS Security/FME_SECURITY_CONNECTION_STORAGE_SHARED_DATABASE_FOLDER_PATH "/root/.Safe Software/FME"
     docker compose run --rm fme APPLY_SETTINGS Security/FME_SECURITY_CONNECTION_STORAGE_SHARED_KEY_FOLDER_PASSWORD ""
     docker compose run --rm fme APPLY_SETTINGS Security/FME_SECURITY_CONNECTION_STORAGE_SHARED_KEY_FOLDER_PATH "/root/.Safe Software/FME"
     ```
     Source: [Safe community thread](https://community.safe.com/authoring-6/importing-database-connections-in-fme-on-linux-no-gui-33393), FME Form 2026.2.
- **Security note.** With an empty key password, anyone who can read both files can read the DB password. `state/` is mode 700.

## Run a workspace
```bash
cd ~/cim/cim-database/fme-form-docker && docker compose run --rm fme /work/workspaces/<ws>.fmw --PARAM value ... > work/logs/<run>.out 2>&1
```
- FME also writes `<ws>.log` next to the workspace.
- **`LOG_FILE` is refused.** FME's security settings reject it on the command line ("Engine command-line directive `LOG_FILE' is not allowed").
- **Long Energy ADE runs:** use `tools/run_ws.sh <run> <ws.fmw> <gml>`, detached:
  ```bash
  nohup setsid tools/run_ws.sh <run> <ws.fmw> <gml> </dev/null >/dev/null 2>&1 &
  ```
  - It writes `work/logs/<run>.out` (stdout, ending in `exit <rc> elapsed <s>s`), `.mem` (docker stats + free disk every 30 s) and `.log` (FME log).
  - **Disk watchdog:** FME pages features to `work/tmp` when its heap nears the cap, and `/` is shared with the DB containers. The run is killed if free space on `/` drops below `MIN_FREE_GB` (default 8).
- **Memory.** FME sees the container cap ("48.00 GB of virtual memory available") and starts freeing memory (paging to `FME_TEMP`) above a 46.8 GB heap.

## Energy ADE workspace notes (Torino 3DCityDB on port 65432)
- **Which copies.** `work/workspaces/*_torino65432*.fmw` are made by `tools/patch_fmw.py` from `cim-database/Energy_ADE_3.0_to_extended_3DCityDB_4.x.fmw`. The changes:
  - the version gate accepts 3DCityDB 4.4.0;
  - EPSG:32632 replaces EPSG:28992;
  - the named connection is `torino_citydb_65432`;
  - envelopes are computed only for new objects;
  - the broken existing-opening branch is cut;
  - **(since 2026-11-20) single geometries are wrapped before the 8 `_geometry_name` Deaggregators.** Without this, features with a single geometry property get no geometry: Torino zones have only `lod2Solid`, and boundaries only `lod2MultiSurface`. Alderaan always has two properties, so it never hit this. The v1 copies without the fix are in `work/old/`.
- **Chunking loses construction links.** `nrg3:layeredConstruction` xlinks are resolved only inside the same document, so chunks without the `LayeredConstructionLibrary` get no `ng3_cityobject.layered_construction_id` (trial B, 2026-11-20). Load in one run, or repair the links afterwards.
- **Sequences.** The workspace numbers new rows itself and leaves `cityobject_seq` / `surface_geometry_seq` behind max(id). Re-sync them after the last run.
- **Pre-existing rows it changes:** only `surface_geometry.is_xlink` 0 → 2, on the source polygons that the new geometry xlinks to.
- **`_nodelete` copy.** It skips the up-front "delete all ADE data" step, for chunked runs after the first.
- **Named connection.** The workspaces need a named connection `torino_citydb_65432` in `state/safe-software/FME/`.
- **Fixed cost per run.** Each run reads every `cityobject` (4 M rows) and every `surface_geometry` row with geometry (4.65 M), whatever the chunk size.

## Loads done
**2026-11-20/21: Torino Energy ADE → 65432.** Source: `env_info_modeler/core_logic/torino_express_v2_urbem_wrw.gml` (6.1 GB, 52,002 buildings).
- **A single run doesn't fit in 48 GB.** The CityGML reader keeps ~10.5 KB per feature to resolve xlinks, and the file has ~8.4 M features. That run was stopped before it wrote anything.
- **Chunked run:** `tools/split_gml.py` made 11 chunks of 4,800 buildings (the library only in c01), loaded with `tools/run_chunks.sh load_20261120 c01 … c11`.
  - Each chunk took 61–76 min, about 12 h 12 min in total.
  - Peak memory grew from 39 GB (c01) to 47.6 GB (c11), because the per-run read of all cityobject rows grows with each chunk. From c03 on, FME paged a little, but every chunk succeeded. **A larger DB would need fewer or smaller chunks, or a higher `mem_limit`.**
- **Afterwards, by SQL:**
  - the construction links were filled in from the GML (all 4,299,832 equal the GML);
  - the sequences were set to max(id).
- **Result: all targets match the GML.** ng3_building 52,002; ng3_building_partition 56,241; ng3_qualified_attribute 168,723; ng3_thematic_surface 4,908,866; ng3_them_surf_to_thermal_zone 2,458,672; ng3_layered_construction 76; ng3_library 1; cityobject +2,514,990.
  - Every zone and thermal boundary has its geometry and envelope.
  - The gateway's `validate=true` export is XSD-valid, and `pytest -m live` passes.
- **Logs:** `work/logs/load_20261120*`.
