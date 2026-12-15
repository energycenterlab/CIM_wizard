# Architecture: metro, tram and bus in the Torino digital twin

Add GTT's public transport to the Torino twin: lines, stops, tram tracks and metro line 1 as CityGML
2.0 objects on the live 3DCityDB 4.4.0 (65432), and moving vehicles from the GTT GTFS-Realtime feed
on the `torino-time` page. It follows the pattern of the street lamps and window lights (cloud
session branch `citydb5-torino-stack-3vsv3c`): open data → loader with `--commit/--replace/--revert`
→ CityGML objects + Dynamizer → instanced 3D Tiles → add-on JS on one clock.

## 1. Short answer

- **Use GTT's official feeds; they work without a key.** Static GTFS is rebuilt every night. The
  GTFS-RT VehiclePositions, TripUpdates and Alerts answer over **HTTPS** (plain http times out).
- **Metro is not in the realtime feed.** Line 1 is driverless (VAL) and sends no positions, so metro
  trains come from the timetable. Trams and buses come from GPS, with the timetable filling gaps.
- **Vehicles are observations, not city objects.** CityGML 2.0 has no vehicle class. Lines, routes,
  stops, tram tracks and the metro go into 3DCityDB. GPS fixes go into a `cim_transit` schema in the
  same Postgres, as the Energy Center values went into `cim_ts`. A Dynamizer on each line links the
  two through its `SensorConnection`.
- **Start the archiver first.** Replay only works for days the archiver has recorded, so it should
  run while the rest is being built.
- **Licence: non-commercial only.** Research use is fine. Attribution "Data source: GTT S.p.A. –
  Gruppo Torinese Trasporti" plus a link to https://www.gtt.to.it must show in the viewer.

```
gtt_gtfs.zip (nightly) ─► load_gtfs.py ─► cim_transit.gtfs_* ─► load_transit_network.py ─► 65432 CityGML
                                               │                     grp:CityObjectGroup (lines), route curves,
                                               │                     frn:CityFurniture (stops), tran:Railway (tram, metro)
GTFS-RT vehicle_position (10 s) ─► transit-archiver ─► cim_transit.vehicle_fix ─► per-line 1-min aggregates ─► cim_ts
                                         (eclab3)            │                                    ▲
                                                             │                     dym:Dynamizer + SensorConnection
citydb_gateway :8012  /api/v1/transit/*  ◄───────────────────┘  (live: proxy + snap to shape; replay; schedule)
        ▲
torino-time page + transit.js (Cesium clock: live / replay / schedule)
```

## 2. Facts (checked 2026-12-01)

**Static GTFS**
- Official file: https://www.gtt.to.it/open_data/gtt_gtfs.zip
  - 16.4 MB, `Last-Modified` 2026-12-01 02:10 UTC, so it is rebuilt nightly.
  - aperTO lists it as dataset `feed-gtfs-trasporti-gtt`.
  - Contents: agency, stops, routes, trips, stop_times, calendar, calendar_dates, fare_*, **shapes**,
    feed_info.
- The current calendar runs to 2027-01-31.
- Profiled on 2026-12-01 (feed version 20261201) with `cim-database/transit/profile_gtfs.py`. Results
  are in §2a.

## 2a. Phase 0 profile (feed 20261201)

Report, `routes.csv`, `fleet.csv` and `preview.png` are in `cim-database/transit/data/profile/`
(git-ignored). Reproduce with `python cim-database/transit/profile_gtfs.py --download --rt-check`.
It takes 13 s and under 1 GB of RAM.

**Lines**

| Agency | Mode | Lines | Enter the Comune | Trips Tue / Sat / Sun |
|---|---|---:|---:|---|
| U urbano | metro | 1 | 1 | 588 / 544 / 416 |
| U urbano | tram | 8 | 8 | 1,811 / 1,453 / 1,100 |
| U urbano | bus | 130 | 108 | 9,761 / 7,903 / 5,193 |
| E extraurbano | bus | 73 | 19 | 1,762 / 853 / 224 |
| T turistico | historic tram 7, Superga rack tramway 79, 2 buses | 4 | 4 | weekends only |

- **140 of 216 lines enter the Comune.** All metro and tram lines are among them.
- Agency F (GTT railway) is in `agency.txt` but has no routes. So SFM trains are not in this feed.
- **Metro M1:** Fermi (Collegno) – Bengasi.
  - 23 stations, 21 of them in the Comune.
  - Service 05:22–24:00. Peak headway is 2 min, with up to 37 trains running at 08:55.
- **Trams:** lines 3, 4, 9, 10, 13, 15, 16 CD and 16 CS. Up to 98 run at once (Tue 08:15).
- **Buses:** up to 691 run at once (Tue 07:40), all agencies.
- **Stops:** 7,027 in the feed; **2,301 inside the Comune**.

**Shapes**
- 1,456 shapes, 202,841 points (median spacing 49 m). Every trip has a shape.
- **`shape_dist_traveled` is empty.** Stops have to be projected on the shapes to get their distance
  along the route.
- 2.5% of stop_times are after 24:00.

**Fleet**
- `vehicles.txt` and `vehicle_categories.txt` list 1,208 urban vehicles, with model, length and
  capacity.
- The category ids lack the agency suffix (`34` vs `34U`); the script adds it.
- Every live vehicle id is in `vehicles.txt`, so each moving vehicle can get the right length of 3D
  model:

| Group | Models |
|---|---|
| trams | Hitachi Rail 28 m (70), T.P.R. 22 m (54), T.P.I.R. 34 m (51), 2800 series 20 m (22) |
| buses | mostly 12 m and 18 m, plus 7–8 m minibuses |

**Live check** (13:15, 399 vehicles)
- `trip_id` matches trips.txt for 94% of vehicles; 24 have none.
- GPS points sit a median 4 m from their trip's shape (p90 12 m). Snapping within ~50 m is safe.
- 6 points were more than 10 km off, up to 5,071 km, so the outlier filter is needed.
- **Coverage by mode:**

| Mode | GPS vs scheduled running |
|---|---|
| trams | 72 / 66 (all of them) |
| buses | 327 / 468 (70%) |
| metro | 0 / 16 |

**Size**
- The lines that enter the Comune hold 1.25 M stop_times rows (90% of the file), about 140 MB in
  Postgres.
- Loading them all into `cim_transit` is cheap. Clipping is only needed for the 3D objects.

**Realtime GTFS-RT** (aperTO dataset `feed-gtfs-real-time-trasporti-gtt`, licence "Other
(Non-Commercial)")

| Feed | URL | Size |
|---|---|---|
| VehiclePositions | https://percorsieorari.gtt.to.it/das_gtfsrt/vehicle_position.aspx | 33 KB |
| TripUpdates | https://percorsieorari.gtt.to.it/das_gtfsrt/trip_update.aspx | 70 KB |
| Alerts | https://percorsieorari.gtt.to.it/das_gtfsrt/alerts.aspx | 150 KB |

One VehiclePositions snapshot (Tue 1 Dec 2026, 12:44 CET):
- 392 vehicles on 88 routes.
  - Route ids carry a `U` suffix (`4U`, `15U`, `16CDU`, `68U`).
  - Tram line numbers such as 3, 4, 9, 10, 15 and 16 are among them.
  - No metro route.
- Fields:
  - lat/lon and bearing on every vehicle;
  - `trip_id` on 363 of them (93%);
  - no speed, no occupancy.
- Fix age: median 16 s, p90 26 s, max 297 s. Polling every 10 s and keeping only new
  `(vehicle, timestamp)` pairs is enough.
- Coverage is partial. BusOne expected 713 trips at the same moment, so about half the running
  vehicles report.
- GPS outliers exist: a 2024 analysis of GTT positions found trams jumping to Genoa. Filter by
  distance from the city and from the route shape.

**BusOne proxy** (https://proxy.busone.app/gtt/)
- What it is: a re-publication of the same GTT feeds.
  - Its positions are **synthesized** between real fixes and projected on the shape, about every 5 s.
  - Its TripUpdates are model predictions.
  - It also offers a WebSocket and a learned `blocks.txt`.
- Status at the check: health "stalled".
- **Terms:** free only for private people, non-profits and NGOs, for non-commercial use. "Other
  organisations" need prior written consent, even without revenue, which probably covers a
  university. Clients must also send `X-BusOne-Client` (organisation, app, contact) and
  `X-BusOne-Use` headers.
- **Plan:** don't depend on it. Archive real GPS from GTT and do the shape projection ourselves.

**Other open data**
- aperTO `linee-metropolitana`: metro line geometry, SHP/CSV, 2019, CC BY.
- aperTO `fermate-metropolitana`: metro stops, CSV, 2020.
- aperTO `caratteristiche-metropolitana-linea-1`: line 1 characteristics, including sections under
  construction.
- OSM: `railway=tram` and `railway=subway` for track geometry, `railway=subway_entrance` for metro
  entrances, and `shelter=*` on stops.

**What 65432 has today**
- 6,508 `tran:Road` + 6,508 `TrafficArea`, lineage `torino_v2_roads`, from BDTRE polygons.
- No Railway, Track or Square objects.
- 51,090 lamps as `frn:CityFurniture`.

**Server eclab3:** 108 GB free (57% used).

**The pasted notes, corrected**

| The notes say | What we found |
|---|---|
| GTT has no documented feed URLs | aperTO lists all three GTFS-RT URLs and the static zip. They work without a key, over https only. |
| Static GTFS changes weekly or monthly | The zip is rebuilt nightly. |
| Use BusOne because raw feeds lack normalization | The official feed has WGS84 positions, bearing and trip ids (93%). BusOne's positions are synthesized, and its terms need written consent for organisations. |
| Poll vehicle positions every 10 s | Fine. GPS fixes arrive every ~20–30 s, so dedupe. |
| Metro is in the realtime feed (implied) | Not in VehiclePositions. Metro comes from the timetable. |

## 3. Data model

**CityGML 2.0 on 65432**

| Real thing | CityGML 2.0 on 65432 | Source | Lineage |
|---|---|---|---|
| A line (tram 4, bus 68, metro M1) | `grp:CityObjectGroup`. Gen attrs: `route_id`, `short_name`, `mode`, `colour`, `agency`. | GTFS routes | `torino_transit_lines` |
| One route variant (shape) | `gen:GenericCityObject` with a 3D curve, draped on relief/roads (metro at tunnel depth); member of its line | GTFS shapes + trips | `torino_transit_routes` |
| Stop | `frn:CityFurniture` with function `bus stop` / `tram stop`. Prototypes: pole, shelter. Ground z as for the lamps. | GTFS stops, OSM shelter tags | `torino_transit_stops` |
| Tram track | `tran:Railway` (function `tram`) + TrafficArea track-bed polygons at road height | OSM `railway=tram` | `torino_tram_tracks` |
| Metro line 1 | `tran:Railway` with `lod0Network` at tunnel depth. A `tun:Tunnel` can come later. | aperTO SHP / GTFS shape | `torino_metro` |
| Metro station | station object + entrances (points) | aperTO stops, OSM entrances | `torino_metro` |
| Line state over time | `dym:Dynamizer` on each line group: `vehicles_in_service`, `mean_delay_s`, `mean_speed_kmh` | archive aggregates in `cim_ts` | `dyn_transit_torino` |

- **The Dynamizers' `SensorConnection`:**
  - `serviceType`: `GTFS-RT VehiclePositions`
  - `baseURL`: the official feed
  - `linkToObservation`: the gateway route for that line
  - So the semantic link to the live data lives in the CityGML.

**`cim_transit` schema (same Postgres)**
- `gtfs_*` tables with a `feed_version`.
  - As built (phase 1): the whole feed, 174 MB. Shapes are 2D LineStrings in 32632 and 4326 with
    `length_m`. Distances of stops along shapes are still to compute (phase 3).
- `vehicle_fix(ts, vehicle_id, trip_id, route_id, geom, bearing, shape_dist_m, snapped)`.
  - Primary key `(vehicle_id, ts)`.
  - Expected volume: about 1 M rows a day, ~100 MB a day with indexes.
- Optional: `trip_delay(observed_at, trip_id, stop_sequence, delay_s)` from TripUpdates.

## 4. Three clocks

| Source | Covers | Used for |
|---|---|---|
| **Schedule** | any date in the feed, all modes | Metro always. Vehicles without GPS, drawn differently ("scheduled"). Future dates. |
| **Live** | now | Gateway polls GTT every 10 s and snaps to the shape. The browser renders ~30 s behind real time, so it can interpolate between fixes instead of jumping. |
| **Replay** | days since the archiver started | The `torino-time` clock, together with trees, windows, lamps and EC zones |

Vehicles move **along the shape**, not in straight lines between fixes. Their z comes from the
draped shape, so buses sit on the road and the metro runs at depth.

## 5. Components

**Folder `cim-database/transit/`** (README, git-ignored `data/`, `viewer/`):
- `profile_gtfs.py`: profile report (phase 0).
- `load_gtfs.py`: zip → `cim_transit.gtfs_*`.
- `osm_transit.py`: OSM tram and metro tracks, stations, entrances, stop shelters.
- `load_transit_network.py`: CityGML objects, with `--commit/--replace/--revert`.
- `transit_to_3dtiles.py`: stop tiles and the network JSON for `viewer/transit.js`.
- `transit_vehicle_models.py`: the generic vehicle GLBs (phase 2).
- `archiver/`: poller container on eclab3 (not started; needs the user's go-ahead).
- What phase 1 built is in `cim-database/transit/README.md`.

**Gateway `/api/v1/transit/*`** (citydb_gateway, :8012)

| Route | Returns |
|---|---|
| `GET /routes?mode=` | lines with colour and route geometry (GeoJSON). Not built: the viewer reads `transit_network.json`. |
| `GET /vehicles/live?mode=&bbox=` | **Built (phase 2).** Current vehicles: snapped position, z, heading, distance along the shape, line, headsign, fleet category and model, fix age. GTT is fetched at most every 10 s for the whole container (cached). CORS. No delay yet (TripUpdates, phase 3). |
| `GET /shapes?shape_id=` | **Built (phase 2).** GTFS shapes in 3D (10 m, z from the route curves, extended outside the Comune) with the distance along the shape per vertex: the paths the viewer moves vehicles along. Needed because the route curves in 3DCityDB are cut by the Comune clip at every self-crossing of a shape (674 shapes → 1,602 parts, 569 of them not in shape order). |
| `GET /vehicles?from=&to=&bbox=&source=archive\|schedule` | per-vehicle `[t, x, y, z]` samples for Cesium `SampledPositionProperty`, capped like `/dynamizer/frames` |
| `GET /stops/{stop_id}/departures?at=` | scheduled and predicted departures for a clicked stop |

**Viewer `transit.js`** (an add-on on the torino-time page, like `street-lamps.js`)
- Panel:
  - toggles for metro / tram / bus;
  - source: live, replay or schedule;
  - a line filter;
  - the GTT attribution.
- Static layers:
  - route lines coloured by mode;
  - stops as instanced 3D Tiles;
  - tram tracks.
- Vehicles:
  - Generic low-poly glTF prototypes, chosen by `vehicles.txt` length: 8 m, 12 m and 18 m buses;
    20–22 m, 28 m and 34 m trams; a 2-car metro.
  - Cesium entities with sampled positions and orientation along the path. As built: callback positions, 30 s behind
    real time, interpolated along the 3D shape between two fixes, eased so a late fix causes no jump.
  - Points when far away.
  - Expect 400–700 vehicles at peak.

## 6. Phases

| # | Phase | Deliverable | First visible result |
|---|---|---|---|
| 0 | **Intake** | Static GTFS profiled (done 2026-12-01, §2a). Archiver running on eclab3 (10 s, dedupe, retention): not started. | report + growing `vehicle_fix` |
| 1 | **Static network** | Done 2026-12-01: `cim_transit.gtfs_*`; 4,985 CityGML objects on 65432 (140 lines, 674 routes, 2,278 stops, 867 tram tracks, metro tracks, stations and entrances); stop 3D Tiles; `transit.js` on torino-time | lines and stops in the web client |
| 2 | **Live** | Done 2026-12-01: gateway `/transit/vehicles/live` + `/transit/shapes` on :8012; `transit.js` live mode (10 s polls, 30 s behind real time, moving along the 3D shapes); 7 generic GLB prototypes. Not built: `/transit/routes` (the viewer reads `transit_network.json`). See `cim-database/transit/README.md` | trams and buses moving now |
| 3 | **Time** | schedule engine (metro + gaps); replay on the torino-time clock; delays and departures on click | metro running; replay of a past rush hour |
| 4 | **Dynamizers and use** | per-line aggregates in `cim_ts` + Dynamizers; speed and delay maps per segment; a rush-hour shot in `torino_video.py` | line state through the Dynamizer chain |

## 7. Open decisions

1. **Archiver now?** It needs a container on eclab3 next to `citydb-gateway`.
   - Retention: everything (~3 GB a month), or 30 days of fixes plus daily aggregates forever.
2. **Extent.** Options:
   - Comune di Torino only;
   - every line that enters it, clipped;
   - the whole GTT network (suburban lines).
   - Recommended: lines that enter the Comune, clipped to it.
   - **Applied in phase 1:** route curves and stops are clipped to the Comune. Metro line 1 is whole,
     including its 2 Collegno stations. `cim_transit` holds the whole feed.
3. **Metro display.** Options:
   - at depth, with the ground made translucent when the metro layer is on (Cesium globe
     translucency; buildings and relief tiles still hide it);
   - as a ghost line at street level.
   - Recommended: ghost line first, depth later.
   - **Applied in phase 1:** both. The CityGML holds the metro at rail level (assumed 18 m below the
     relief). `transit.js` draws a dashed ghost on the street above it, plus the rail-level line.
4. **BusOne.** Options:
   - ignore it;
   - ask BusOne for written consent and use it as a backup or reference.
   - Recommended: ignore it for now.
5. **Trains (SFM, Trenitalia).** They are not in the GTT feeds.
   - Recommended: out of scope for this plan.

## 8. Risks

- **Licence.** GTT's terms are non-commercial only, even though aperTO labels the static dataset CC
  BY (its own text points to the GTT licence). A commercial deliverable, for example for project
  partners, needs written authorisation from GTT.
- **GTT may change or suspend the feeds without notice** (licence clause 5). The archiver should alert
  when the feed goes stale (header age > 90 s) or empty.
- **Partial realtime coverage** (~50% of trips). Without the schedule fallback the network looks
  empty. Mark scheduled vehicles clearly so they are not mistaken for GPS.
- **Viewer load.** Hundreds of glTF entities, plus trees, lamps and windows, on SwiftShader for video
  rendering. Use points when far, and cap vehicles to the view.
