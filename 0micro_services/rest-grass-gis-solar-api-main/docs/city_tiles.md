# City-wide run, tile by tile

`tools/run_city_tiles.py` runs the whole solar service over every project building and
returns the PV-suitable roof area per `building_id`. It runs on eclab3 next to the
deployment ([deploy_eclab3.md](./deploy_eclab3.md)), in a one-off container of the
backend image, logged in as the `ali` Actinia account.

## Inputs (in `~/solar-api/inputs`)

| File | Made by | Content |
|---|---|---|
| `buildings_with_addresses.csv` | project (`env_info_modeler/core_logic`) | 70 509 buildings: footprint, `building_id`, `altezza_edificio`, `qt_suolo` |
| `roofs.parquet` | `tools/citygml_roof_pv.py` from `torino_express_v2_urbem_wrw.gml` | 89 609 LoD2 roof faces of 52 002 buildings, with their plane equations |

The CityGML holds the residential stock only. Buildings without CityGML roofs
(industrial, commercial, public, ...) get a flat roof at `qt_suolo + altezza_edificio`
in the DSM, so they still shade their neighbours and are still analysed.

## What one tile does

The city is cut into 750 m squares; each building belongs to the square that holds its
footprint centroid (266 non-empty tiles). For each tile:

1. `footprints.gpkg`: the tile's buildings, `bid` = project `building_id`.
2. `dsm.tif`: 1 m DSM over those footprints plus 250 m around them, from the CityGML roof
   planes, flat LoD1 roofs where CityGML has none, and ground interpolated from
   `qt_suolo`.
3. The service steps, logged in as `ali`: `upload-real-dsm`, `dsm-smooth-and-slope-aspect`
   (`smoothing=none`: the DSM's roofs are exact CityGML planes), `horizon` (20 deg, 250 m), `solar-radiation`, `points-static-parquet`,
   `suitable-areas-parquet` (`building_id_column_in_footprints=bid`; pitched cells with
   slope 10-45 deg and aspect 230-320 deg = facing south +-45 deg, plus flat cells with
   slope < 10 deg in any direction unless `--no-flat-roofs`),
   `area-clearsky-means-parquet`.
4. Results kept in `results/city_tiles/tiles/<tile>/`: `suitable_areas.parquet` (areas with
   geometry) and `areas.parquet` (per area: `building_id`, `roof_type`, `effective_area_m2`,
   slope, azimuth, clear-sky irradiation per representative day and per year).
5. The session's GRASS mapset and intermediate files are deleted, so the run never holds
   more than one tile on disk.

`tiles/<tile>/DONE` (stats) or `FAILED` (traceback) marks each tile; a restarted run skips
finished tiles. Tiles run nearest-first from `--first-center` (the PED Torino centre).

## Suitable-area rule

A roof cell (inside a footprint) is PV-suitable when it is

- **pitched**: slope 10-45 deg and facing south +-45 deg (GRASS aspect 230-320 deg), or
- **flat**: slope < 10 deg, any direction (`--flat-slope-max`): panels go on tilted racks.

The first city run (started 2026-11-23, `results/city_tiles`) used the pitched rule only;
flat roofs were added to the service afterwards. Runs with the current code count both and
mark each area `roof_type` = `pitched` or `flat`. `--no-flat-roofs` gives the old rule.

Flat areas: `effective_area_m2` is the whole flat roof minus about 1 m along its edges
(the slope window sees the wall there). Their clear-sky irradiation is on the flat roof,
so it underestimates south-facing racked panels a little; and racked panels need row
spacing, so the panel area on a flat roof is well below its roof area.

## Operating it (on eclab3, in `~/solar-api`)

Start (detached; survives SSH disconnects):

```bash
docker compose -f docker-compose.yml -f docker-compose.eclab3.yml run -d --name solar-city-tiles --no-deps \
  -v $HOME/solar-api/tools:/work/tools:ro -v $HOME/solar-api/inputs:/work/inputs:ro \
  -v $HOME/solar-api/credentials:/work/credentials:ro -v $HOME/solar-api/results:/work/results \
  backend python /work/tools/run_city_tiles.py run \
    --csv /work/inputs/buildings_with_addresses.csv --roofs /work/inputs/roofs.parquet \
    --credentials /work/credentials/actinia-ali.txt --out /work/results/city_tiles \
    --first-center 394338,4990824
```

| Task | Command |
|---|---|
| Follow progress | `docker logs -f solar-city-tiles` |
| Tiles finished / failed | `ls results/city_tiles/tiles/*/DONE \| wc -l` / `ls results/city_tiles/tiles/*/FAILED` |
| Stop after the current tile | `touch results/city_tiles/STOP` |
| Stop now | `docker stop solar-city-tiles` (the current tile is redone next time; delete its leftover mapset with the next run's cleanup or by hand) |
| Resume | `rm -f results/city_tiles/STOP; docker rm solar-city-tiles`, then the start command again |
| Retry failed tiles | add `--retry-failed` to the start command |
| Build the per-building table | `docker compose -f docker-compose.yml -f docker-compose.eclab3.yml run --rm -T --no-deps -v $HOME/solar-api/tools:/work/tools:ro -v $HOME/solar-api/results:/work/results backend python /work/tools/run_city_tiles.py merge --out /work/results/city_tiles` |
| Copy the merged results to the workstation (from the solar API folder; QGIS reads the `.gpkg`, so copy it too, then remove and re-add its layers) | `scp eclabuser@130.192.238.11:'solar-api/results/city_tiles/pv_by_building.*' results/city_tiles/` |

The run waits (checking every 30 min) whenever less than 15 GB of disk is free.

`docker ps` shows the container as `unhealthy`: it inherits the backend image's health
check, which polls a web server this batch job does not run. It has no effect.

Timing on eclab3: the densest tiles (500-560 buildings) take about 21 min each
(`r.sun` 7.5 min, points-static 9.5 min); the whole city is about 2-3 days.

### Rerun with the flat-roof rule

The first run's tiles cannot be redone cheaply: each tile's GRASS session (with its `r.sun`
rasters) is deleted when the tile finishes, so the new rule needs a full run (another 2-3
days). Once the first run has printed `finished` in `docker logs solar-city-tiles`:

1. Merge and copy the first run's results (commands above); they stay in
   `results/city_tiles`.
2. From the workstation's solar API folder, copy the updated code:
   `scp -r backend tools solar_webgis.html eclabuser@130.192.238.11:solar-api/`
3. On eclab3, rebuild and restart the backend:
   `docker compose -f docker-compose.yml -f docker-compose.eclab3.yml up -d --build backend`
4. `docker rm solar-city-tiles`, then the start command above with
   `--out /work/results/city_tiles_flat`, so the two runs stay apart (merge and copy with
   `city_tiles_flat` in place of `city_tiles`).

## Output: `results/city_tiles/pv_by_building.csv` and `.gpkg`

`merge` rebuilds both from the finished tiles. All geometries are 2D, EPSG:32632.

`pv_by_building.csv` has one row per building of the finished tiles:

| Column | Meaning |
|---|---|
| `building_id`, `gml_id` | project id and CityGML id `b_<building_id>` |
| `tile` | the 750 m tile the building was computed in |
| `pv_areas` | number of suitable roof areas |
| `pv_area_m2` | suitable roof area, horizontal projection (1 m DSM cells) |
| `pv_area_pitched_m2`, `pv_area_flat_m2` | the same, split by roof type (tiles from the pitched-only run have flat 0) |
| `pv_area_inclined_m2` | the same area measured along the roof slope |
| `mean_slope_deg` | area-weighted roof slope of those areas (flat areas pull it down) |
| `clearsky_kwh_m2_yr` | clear-sky irradiation per m2 of roof surface, with shading from the DSM (r.sun, 12 representative days) |
| `clearsky_kwh_yr` | `clearsky_kwh_m2_yr` x `pv_area_inclined_m2` (r.sun irradiation is per m2 of the sloped surface; merges before 2026-12-16 used `pv_area_m2`, about 15 % too low) |
| `pv_area_geometry` | WKT MultiPolygon of the building's suitable areas (EPSG:32632); empty when there are none |

`pv_by_building.gpkg` holds the same results for GIS:

| Layer | One feature per | Geometry |
|---|---|---|
| `pv_area_by_building` | building with suitable areas | its suitable areas merged into one MultiPolygon; columns as in the CSV |
| `suitable_areas` | suitable roof area (`tile` + `suitable_area_id`) | the area polygon, with `building_id`, `roof_type`, `effective_area_m2`, `slope_mean`, `azimuth_deg` (180 for flat areas), `area_inclined_m2`, `clearsky_kwh_m2_yr`, `clearsky_kwh_yr` |
| `buildings` | analysed building | its project footprint; columns as in the CSV, 0 where nothing is suitable |

`suitable_area_id` restarts at 1 in every tile, so an area is identified by `tile` +
`suitable_area_id`.

Clear-sky values are an upper bound of the real irradiation (no clouds). Suitable area is
roof surface, not panel area: setbacks and obstacles are not removed.

`suitable_areas_city.parquet` (geometries) and `areas_city.parquet` (per area, with the
clear-sky irradiation per representative day) hold the raw per-area results.

## Results in the CIM integrated database

`tools/export_solar_to_cim_db.py` turns a finished run into one SQL file for schema
`cim_solar` of `cim_wizard_integrated` (container `cim-integrateddb` on eclab3, port
15432). Every row carries a `run_id`; loading a `run_id` again replaces only that run, so a
later run (for example with flat roofs) can sit next to the first one.

```bash
python tools/export_solar_to_cim_db.py --results results/city_tiles \
  --csv ../../env_info_modeler/core_logic/buildings_with_addresses.csv \
  --roofs results/citygml_roofs/roofs.parquet --run-id torino_2026_11_pitched \
  --out cim_solar_torino_2026_11_pitched.sql.gz
zcat cim_solar_torino_2026_11_pitched.sql.gz | ssh eclabuser@130.192.238.11 \
  docker exec -i cim-integrateddb psql -U cim_wizard_user -d cim_wizard_integrated -q -v ON_ERROR_STOP=1
```

`--results` needs the run's `areas_city.parquet`, `suitable_areas_city.parquet`,
`state.jsonl` and `tiles.csv` (copy them from eclab3 after `merge`). The load is one
transaction (about 2 minutes); the tables and columns carry `COMMENT`s with units.

| Table / view | One row per | Content |
|---|---|---|
| `pv_run` | run | method, suitable-area rule and DSM / horizon / r.sun parameters (jsonb), start and end, counts |
| `pv_tile` | tile | status (`done`, `no_suitable_areas`), buildings, areas, run time, DSM size, tile square |
| `pv_area` | suitable roof area | `building_id`, `roof_type`, `effective_area_m2` (horizontal), `area_inclined_m2`, slope, GRASS aspect, azimuth, `clearsky_kwh_m2_yr`, `clearsky_kwh_yr`, polygon in EPSG:4326 (`geom`) and 32632 (`geom_32632`) |
| `pv_area_month` | area and month | representative day (`representative_doy`), its irradiation in Wh/m2, monthly kWh/m2 and kWh |
| `pv_building` | project building (all 70 509) | PV area (all, pitched, flat, areas >= 4 m2 only), mean slope and azimuth, yearly kWh/m2 (mean, min, max) and kWh, share of footprint, footprint and PV MultiPolygon (4326), link to `cim_vector.cim_wizard_building` |
| `pv_building_month` | building with PV and month | monthly kWh |
| `v_cim_building_pv` | `cim_wizard_building` | sums over the project buildings linked to it, with the CIM geometry |

Link to the CIM buildings: the CIM DB has its own building polygons (UUID ids), often a
block of several project buildings (median 2.1 times larger). `pv_building.cim_building_id`
is the CIM building holding most of the project footprint (at least 50 %);
`cim_overlap_share` and `cim_match_iou` say how well they agree. Run
`torino_2026_11_pitched`: 56 134 project buildings link to 35 800 CIM buildings (89 % of the
energy); 9 408 lie outside every CIM building.

Totals of run `torino_2026_11_pitched` (pitched roofs facing south +-45 deg, no flat roofs):
99 160 areas on 36 200 buildings, 1.144 km2 horizontal (1.305 km2 along the slope),
clear-sky 2 708 GWh/yr, median 2 061 kWh/m2/yr. That is irradiation, not electricity: PV
output is roughly irradiation x module efficiency x performance ratio, and lower with
real (cloudy) weather.

```sql
-- yearly clear-sky energy and PV area of one building
SELECT pv_area_m2, pv_area_inclined_m2, clearsky_kwh_m2_yr, clearsky_kwh_yr
FROM cim_solar.pv_building WHERE run_id = 'torino_2026_11_pitched' AND building_id = 38216;

-- monthly profile of one building
SELECT month, clearsky_kwh_month FROM cim_solar.pv_building_month
WHERE run_id = 'torino_2026_11_pitched' AND building_id = 38216 ORDER BY month;

-- PV per CIM building
SELECT cim_building_id, project_buildings, pv_area_m2, clearsky_kwh_yr
FROM cim_solar.v_cim_building_pv WHERE run_id = 'torino_2026_11_pitched';
```

To let the CIM Wizard backend assign the polygons to scenario buildings
(`POST /api/v1/building/assign_pv`), copy the run into `cim_vector.pv` with
`cim-database/migrations/pv_from_cim_solar.sql` (`-v run_id=<run>`). Each
polygon keeps its tilt, azimuth, areas and yearly and monthly clear-sky
values. Guide: `cim_wizard_integrated_2026/docs/pv_and_energy_citygml.md`.

## Backend changes made for this run

Checked on the San Salvario test sessions; outputs are identical to the old code:

- `points-static-parquet`: the time series sample all of a day's `r.sun` rasters at the
  roof points with `r.what` (8 time steps per call) instead of `v.what.rast` per raster,
  which rewrote every point's SQLite row 1 752 times. 2 477 s -> 218 s.
- `area-clearsky-means-parquet`: per-area staging shards are written every 146 time
  steps instead of every time step (324 000 tiny files for 370 areas). 1 054 s -> 24 s.
- `area-clearsky-means-parquet` bug: a rerun in the same session appended its rows to the
  previous run's per-area files (duplicates, or rows of other polygons after recomputing
  suitable areas). Earlier per-area results are now removed at the start of a run.
- `dsm-smooth-and-slope-aspect` takes an optional `smoothing` field (default unchanged:
  `average:7,median:3`). This run uses `none`; see
  [terrain_and_solar_radiation.md](./terrain_and_solar_radiation.md#smooth-slope-and-aspect).

## Quick estimate without the service

`tools/citygml_roof_pv.py` (about 80 s for the whole city, or seconds with `--roofs` on an
earlier `roofs.parquet`) applies the same rule (pitched south +-45 deg, or flat) directly to
the CityGML roof faces, without shading. Buildings missing from the CityGML (the
non-residential stock) get their footprint as one flat roof, as in the service run
(`--no-footprint-roofs` to leave them out, `--no-flat` for the pitched-only rule). Outputs
in `results/citygml_roofs/`, all geometries 2D in EPSG:32632:

`roof_pv_by_building.csv` has one row per project building (all 70 509):

| Column | Meaning |
|---|---|
| `building_id`, `gml_id` | project id and CityGML id `b_<building_id>` |
| `in_citygml` | the building has roof surfaces in the CityGML (False for the non-residential stock, whose roof is then its footprint, flat) |
| `roof_faces` | number of roof polygons: LoD2 `bldg:RoofSurface` polygons (1 = flat roof, 2 = gable roof, the two pitches), or 1 for a footprint roof |
| `roof_area_3d_m2`, `roof_area_2d_m2` | all roof faces, along the slope / horizontal projection |
| `pv_faces` | how many of those faces pass the PV rule (pitched: tilt 10-45 deg facing 130-220 deg; flat: tilt < 10 deg) |
| `pv_area_3d_m2`, `pv_area_2d_m2` | area of those faces, along the slope / horizontal projection |
| `pv_area_pitched_3d_m2`, `pv_area_flat_m2` | the PV area split into pitched faces (along the slope) and flat roofs |
| `pv_pitched_mean_tilt_deg` | area-weighted tilt of the pitched PV faces |
| `pv_area_geometry` | WKT MultiPolygon of the PV faces (horizontal projection); empty when there are none |

`roof_pv.gpkg` holds the same results for GIS: layer `pv_area_by_building` (one
MultiPolygon per building with PV faces), `pv_roof_faces` (one feature per PV face, with
`roof_type`, `source` = `citygml`/`footprint`, `roof_id` = the CityGML polygon id, tilt and
azimuth) and `buildings` (every project footprint with the columns above).

Whole city with this rule: 1.88 km2 pitched (inclined) + 14.1 km2 flat, of which 4.7 km2
are CityGML flat roofs and 9.4 km2 footprint roofs of non-residential buildings (4.5 km2
industrial). Treating every non-residential roof as flat is an assumption: sheds with
sawtooth roofs, churches and other pitched roofs are counted as flat. The CityGML roof faces include the eaves overhang, so
they reach slightly beyond the CSV footprints (median 98 % of a PV face lies inside its
footprint).
