# Torino public transport (GTT): metro, tram and bus

Work towards GTT's lines, stops and moving vehicles in the Torino twin. The plan is
[.agents/plans/arch-torino-transit.md](../../.agents/plans/arch-torino-transit.md).

**Data:** GTT GTFS and GTFS-RT. Use is **non-commercial only**. Credit "Data source: GTT S.p.A. – Gruppo Torinese
Trasporti" with a link to https://www.gtt.to.it.

| Feed | URL |
|---|---|
| Static GTFS (rebuilt nightly) | https://www.gtt.to.it/open_data/gtt_gtfs.zip |
| VehiclePositions | https://percorsieorari.gtt.to.it/das_gtfsrt/vehicle_position.aspx |
| TripUpdates | https://percorsieorari.gtt.to.it/das_gtfsrt/trip_update.aspx |
| Alerts | https://percorsieorari.gtt.to.it/das_gtfsrt/alerts.aspx |

The realtime feeds need no key. They answer over https only; plain http times out.

## Profile the static feed

```bash
python cim-database/transit/profile_gtfs.py --download --rt-check    # fetch the zip, profile, check one live snapshot
python cim-database/transit/profile_gtfs.py                          # profile the zip already in data/gtfs_raw/
```

- **Run time:** 13 s, under 1 GB of RAM.
- **Outputs** (in `data/profile/`, git-ignored):
  - `report.md`: lines by agency and mode, metro and tram lines, vehicles running over the day,
    shapes, fleet, `cim_transit` size, and the live check;
  - `routes.csv`: one row per line;
  - `fleet.csv`: vehicle categories with length and capacity;
  - `preview.png`: a map of shapes and stops in the Comune, and the trips running per mode over the day.
- **Stops inside the Comune:** decided against `cim-database/torino_boundary.geojson`.
- **`--rt-check`:** decodes one VehiclePositions snapshot without the gtfs-realtime bindings (wire
  format). It reports:
  - whether trip, route and vehicle ids match the static feed;
  - how far the GPS points sit from their shapes;
  - live vs scheduled vehicles per mode.

**Findings for feed 20261201:** see §2a of the plan. In short:
- 140 of 216 lines enter the Comune.
- Metro M1 has 23 stations, but no GPS in the realtime feed.
- All trams report GPS; about 70% of buses do.
- `shape_dist_traveled` is empty.
- `vehicles.txt` gives every live vehicle's model and length.

## Phase 1: the network in 3DCityDB and the web client (loaded 1 Dec 2026)

Run from the repo root in the `webgis` env. The password comes from PGPASSWORD or `citydb_gateway/.env`.

```bash
python cim-database/transit/load_gtfs.py --commit                    # GTFS -> cim_transit.gtfs_* (~1 min)
python cim-database/transit/osm_transit.py                           # OSM tracks, metro, stop shelters -> data/osm/
python cim-database/transit/load_transit_network.py --commit         # CityGML objects (~45 s); --replace, --revert
python cim-database/transit/transit_to_3dtiles.py cim-database/transit/data/web   # stop tiles + network JSON (4 s)
python cim-database/transit/transit_vehicle_models.py cim-database/transit/data/web  # vehicle GLBs (phase 2; publish needs them)
cim-database/transit/viewer/publish.sh cim-database/transit/data/web
cim-database/dynamizer/torino-time/publish.sh                        # the page that loads transit.js
python cim-database/transit/viewer/test_headless.py <out> overview,porta_nuova   # then: <out> metro_nizza
```

### 1. `cim_transit` schema (`load_gtfs.py`)

- The whole GTT feed: 216 lines, 47,934 trips, 7,027 stops and 1.39 M stop_times, 174 MB.
- Tables `gtfs_*` hold one feed version at a time; `gtfs_feed` says which. `--replace` drops only the
  `gtfs_*` tables, so the realtime tables of phase 2 can share the schema.
- Times are `arrival_s` / `departure_s`: seconds after the service day's midnight, and they may pass 86,400.
- Shapes are LineStrings in 32632 and 4326. Stops carry `in_comune` and `stop_city`.
- Routes carry `mode` and `enters_comune`.
- `gtfs_vehicles.vehicle_category_id` gets the agency suffix, so it matches the categories file.

### 2. CityGML 2.0 objects on 65432 (`load_transit_network.py`)

| Lineage | Objects | CityGML |
|---|---:|---|
| `torino_transit_lines` | 140 lines + `network_tram`, `network_metro` | `grp:CityObjectGroup` with members (role `route`, `stop`, `station`, `entrance`, `track`) |
| `torino_transit_routes` | 674 route variants (GTFS shapes) | `gen:GenericCityObject`, 3D curve in `lod1_other_geom` |
| `torino_transit_stops` | 2,278 stops (1,143 shelters) | `frn:CityFurniture` with implicit `proto_stop_shelter` / `proto_stop_pole` |
| `torino_tram_tracks` | 867 tracks + 867 track beds (24,356 strips) | `tran:Railway` (lod0Network) + `tran:TrafficArea` (lod2MultiSurface) |
| `torino_metro` | 43 tracks, 23 stations, 91 entrances | `tran:Railway`; `gen:GenericCityObject` station halls; `frn:CityFurniture` entrances |

- **Heights:**
  - Everything is draped on the `torino_v2_relief` TIN with `transit_common.Relief`. It rebuilds the
    20 m grid from the database and matches the triangles exactly (checked: 0.0000 m).
  - Route curves sit 0.35 m above the relief, track beds 0.32 m and stops 0.30 m (the road surface).
- **Metro:**
  - Its rail level is 18 m below the relief. This is an assumption: no open data gives the depth.
  - Station halls are 60 × 16 × 8 m.
  - Both are listed in each object's `estimated` attribute.
- **Stops:**
  - The shelter comes from OSM (`ref` = GTT `stop_code`, 2,201 matches). 340 stops have no OSM tag and get a pole.
  - Each stop is turned towards the road of its nearest route.
  - 4 stops in the far north (Centro Commerciale Nord, San Giorgio) lie outside the relief. They take the
    nearest relief height and say so in `estimated`.
- **Attributes:**
  - Lines carry `route_id`, names, mode, GTFS colour, agency and `trips_weekday`.
  - Stops carry `stop_id`, `stop_code`, lines, modes, `departures_weekday`, shelter, bench, wheelchair and the OSM node.
  - Weekday counts are for Tue 1 Dec 2026.
- **Not in the model:**
  - 172 shapes of suburban lines that never enter the Comune;
  - stops outside the Comune, except the 2 metro stations in Collegno;
  - the tram depots' inspection pits;
  - metro depot tracks.
- **Deleting groups:** with the 3DCityDB delete functions, deleting a `grp:CityObjectGroup` also deletes
  members that are in no other group. So `--revert` deletes the members first and the groups last.
  `--test-remove` gave identical row counts.

### 3. Web client (`transit_to_3dtiles.py`, `viewer/transit.js`)

- `webmap-data/torino_transit_stops_3dtiles`: 2,369 stops and metro entrances in 415 tiles, 6.8 MB.
  - It is instanced, and the glass is translucent.
  - A click shows the stop's attributes.
- `webmap-data/torino_transit/transit_network.json`, 2.9 MB:
  - route curves, tram and metro tracks, and stations;
  - simplified in 3D at 0.2 m, from 507 k to 97 k vertices.
- `transit.js` runs on http://130.192.238.11:28000/data/torino-time/:
  - lines in GTT's colours: metro red, trams ochre, urban buses orange, suburban buses blue, tourist lines green;
  - the metro twice: dashed on the street above the tunnel, and at rail level;
  - metro station names, and tram tracks closer than 3 km;
  - a "Public transport (GTT)" panel with a switch per mode, for stops and for tracks;
  - a click on a line, stop or station shows its attributes.
- **Headless test (1 Dec):**
  - 2,537 entities, and the stop tiles load;
  - the switches work and the panel does not overlap the others;
  - clicking Metro Porta Nuova and the stop "Fermata 40 - PORTA NUOVA" shows their attributes.
  - One Chrome for all three views passes its 3.5 GB cap, so the test takes the views as an argument.

## Phase 2: live trams and buses (1 Dec 2026)

Trams and buses move live on http://130.192.238.11:28000/data/torino-time/ (on by default; `&transit_live=0`
turns them off). Three pieces:

```bash
python cim-database/transit/transit_vehicle_models.py cim-database/transit/data/web --preview   # 7 GLBs (<1 s)
cim-database/transit/viewer/publish.sh cim-database/transit/data/web                            # + transit.js
# gateway: rsync citydb_gateway/ (without .env) to eclab3, then docker compose up -d --build (see its README)
python cim-database/transit/viewer/test_headless.py <out> live_overview    # then: <out> live_close
```

### 1. Vehicle models (`transit_vehicle_models.py`)

Generic low-poly GLBs in `webmap-data/torino_transit/vehicles/`: boxes, prisms and cylinders in neutral greys, not a
manufacturer's design or GTT's livery.

| Model | Size (m) | Triangles | Stands for |
|---|---|---:|---|
| `bus_8m` | 8.0 × 2.3 | 280 | fleet categories up to 9.5 m (minibuses) |
| `bus_12m` | 12.0 × 2.55 | 292 | 9.5–14.5 m, and categories without a real length |
| `bus_18m` | 18.0 × 2.55 | 442 | articulated buses (bellows between two sections) |
| `tram_22m` | 22.0 × 2.4 | 308 | trams up to 24 m (2800 series, T.P.R., historic cars), 3 sections |
| `tram_28m` | 28.0 × 2.4 | 460 | 24–31 m (Hitachi Rail), 5 sections |
| `tram_34m` | 34.0 × 2.4 | 596 | over 31 m (T.P.I.R., 7 sections) |
| `metro_2car` | 26.3 × 2.1 | 202 | driverless metro train, for phase 3 |

- Buses have a large windscreen and an amber sign at the front, and doors on the right; trams have a pantograph
  and signs at both ends. So the direction of travel reads from the model.
- The gateway picks the model from `gtfs_vehicles` → `gtfs_vehicle_categories.length_m`. Five placeholder
  categories say 50 m and a test bench says 1 m; those take the usual size of their mode. No live vehicle is in
  them.
- Axes: glTF +Z forward, +Y up; origin at the centre of the footprint on the ground.

### 2. Gateway routes (`citydb_gateway`, :8012)

- `GET /api/v1/transit/vehicles/live?mode=&bbox=`:
  - **Feed:** GTT VehiclePositions over https, at most once per 10 s for the whole container (file cache + flock,
    shared by the uvicorn workers). The protobuf is decoded from the wire format (`app/transit/gtfsrt.py`), so
    the image needs no protobuf package. A GTT failure is retried once; after that the last feed is served for
    up to 2 min, marked `stale`.
  - **Join:** `gtfs_trips` (line, headsign, shape), `gtfs_routes` (short name, mode, GTFS colour),
    `gtfs_vehicles` + `gtfs_vehicle_categories` (category, length, capacity, model).
  - **Snap:** GTFS shapes are densified to 10 m; a fix within 50 m of its trip's shape moves onto it. Where a
    shape passes the same place twice (loops, both directions of a street), the pass that agrees with the GPS
    bearing wins. A fix without a trip is matched to the nearest shape of its line (`shape_guessed`).
  - **Height:** from the draped route curve `route_<shape_id>` (`h_source` = `route`, relief + 0.35 m). The curves
    are clipped to the Comune, so outside it the height is carried along the shape (`extended`); a shape that
    never enters the Comune takes the nearest route curve (`nearest_route`).
  - **Dropped:** fixes at 0,0 (about 9 per snapshot), outside the GTT network + 5 km, more than 5 km from their
    shape, or older than 15 min.
  - First request after a restart: about 8–10 s (each worker builds the shapes it needs); then about 0.1 s.
- `GET /api/v1/transit/shapes?shape_id=a,b`: the 3D paths the viewer moves vehicles along (flat
  `[lon, lat, h, ...]` and the distance along the shape per vertex, simplified to 0.3 m). This is needed because the
  route curves in 3DCityDB cannot be followed: the Comune clip cuts them at every self-crossing of a shape (674
  shapes → 1,602 parts, 569 of them not in shape order).
- Tests: `tests/test_transit.py` (offline: decoder, feed cache, snapping, heights, model choice) and
  `tests/test_live_transit.py` (`pytest -m live`, needs GTT running).

**First live snapshot (Tue 1 Dec 2026, 14:09 CET):** 414 vehicles in the feed, 405 kept (68 trams, 337 buses), 398
snapped. GPS sits a median 3.2 m from the shape (p90 9.7 m, max 42 m).

### 3. Live mode in `viewer/transit.js`

- **Polling:** every 10 s, `vehicles/live?mode=tram,bus,funicular&bbox=<extent of the route curves>`; the shapes of
  new trips come from `/transit/shapes` in batches of 40.
- **Motion:** each vehicle is drawn `transit_delay` = 30 s behind real time (server clock), between two of its
  fixes, at the distance along the shape interpolated in time. So it follows the road, not a chord.
  - If the next fix is late, it keeps going at its last speed for up to 20 s, then waits.
  - A new target is eased in (time constant 1.5 s, at most 20 m/s on screen), so late fixes, frozen GPS positions
    and trip changes cause no jumps. A small step back (GPS noise) is not shown.
  - The body is turned along the path between its axles, with the slope.
- **Look:** a GLB of its length, up to 1.5 km away; a point in the line's colour beyond that; the line number
  closer than 700 m.
- **Click:** line → destination, vehicle, fleet model (length, places), 3D model, fix age, snap distance and
  distance along the route, height source, trip and shape.
- **Panel:** a "Live trams and buses (GPS)" switch with a status line (vehicles, trams, buses, last update, delay),
  a metro line ("no GPS in the feed (driverless trains) · timetable: phase 3") and the GTT credit with a link to
  www.gtt.to.it. The mode switches also hide that mode's vehicles.
- URL parameters: `transit_live`, `transit_gateway`, `transit_delay`, `transit_bbox` (see the header of `transit.js`).

### 4. Headless test (1 Dec, 14:34–14:37 CET)

Screenshots and logs are in `data/headless/live/` (git-ignored). Chrome runs one view at a time.

- `live_overview`: 368 vehicles from the gateway (67 trams, 301 buses), one entity each, 151 shapes loaded.
  - 350 were drawn between two fixes, 8 ahead of a late fix, and 10 waiting.
  - Over 25 s with three polls in between, 302 moved more than 10 m, and 341 stayed on their route's 3D path
    at every sample.
  - Largest step between samples taken about once a second: median 13 m, p95 31 m, max 33 m. The browser drew
    3.8 frames per second (SwiftShader, 368 vehicles), so a sample can land later than 1 s; the eased speed itself
    is capped at 20 m/s.
- `live_close`: a still camera waits where a moving vehicle will be ~20 s later. Tram 10 (34 m, T.P.I.R.) and the
  articulated bus 10N (18 m) arrived there.
  - A click hits the GLB, selects the vehicle, and the info box shows line → destination, fleet model, 3D model
    and fix age.
  - The model's forward axis matched the route direction (27.0° and 26.6°).
- **Before these settings:** the easing was not capped, and a camera that followed the vehicle (`trackedEntity`)
  kept restarting the client's tile loading, so the ground stayed empty.
- **Not working in the test:** the relief tile under the tram had not loaded when the screenshot was taken (it shows
  the satellite image there). The client's KML tiles load slowly in headless Chrome; the bus view has the relief
  and buildings.
- **Not tested:** a real GPU browser, and night service (fewer vehicles).
