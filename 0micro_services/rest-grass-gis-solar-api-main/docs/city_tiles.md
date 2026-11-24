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
| `clearsky_kwh_m2_yr` | clear-sky irradiation on those areas, with shading from the DSM (r.sun, 12 representative days) |
| `clearsky_kwh_yr` | `clearsky_kwh_m2_yr` x `pv_area_m2` |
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
