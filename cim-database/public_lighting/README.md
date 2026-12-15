# Torino public lighting from OpenStreetMap

There is no open dataset of Torino's street lights: not on the city portal aperTO, not on dati.gov.it.
Iren runs the network (roughly 94,000–115,000 light points), and its inventory is not public.
OpenStreetMap is the open fallback. [osm_street_lamps.py](osm_street_lamps.py) downloads what OSM has
for the Comune di Torino through the Overpass API and reports which attributes the lights carry.

```bash
python cim-database/public_lighting/osm_street_lamps.py --lit-roads                   # download + report
python cim-database/public_lighting/osm_street_lamps.py --from-raw cim-database/public_lighting/data/overpass_raw.json   # report only
```

- **Outputs** (in `data/`, git-ignored): `torino_street_lamps.geojson` and `.csv` (one point per
  light, all tags), `tag_coverage.csv`, `report.md`, and, with `--lit-roads`, `lit_roads.csv`.
- **Licence:** OSM data is ODbL. Credit "© OpenStreetMap contributors" wherever it is shown.
- **Overpass:** the script sends a descriptive User-Agent. overpass-api.de answered 406 to plain
  curl and browser user agents on 30 Nov 2026.

## What OSM has (snapshot 30 Nov 2026)

**833 street lamps** (`highway=street_lamp`): under 1% of the real network, mapped in patches.
- The largest clusters are around Porta Palazzo, Mirafiori and Santa Rita.
- Most edits are recent (469 in 2026).
- 389 lamps (47%) have no tag beyond `highway=street_lamp`.

| Asked for | OSM key | Lamps with it | Values |
|---|---|---:|---|
| Height | `height` | 37 (4%) | 2 m or 4 m |
| Lamp type | `lamp_type` | 176 (21%) | electric 134, led 32, sodium 10 |
| Light technology | `light:method` | 0 | the LED / sodium information sits in `lamp_type` instead |
| Power (W) | `light:power`, `power`, `wattage` | 0 | — |
| Luminous flux (lm) | `light:lumen`, `luminous_flux` | 0 | — |
| Pole / mount shape | `lamp_mount` | 388 (47%) | bent_mast 216, straight_mast 109, pole 45, suspended 10, bollard 4 |
| Support | `support` | 324 (39%) | pole 314, wire 10 |
| Heads per lamp | `light:count` | 18 (2%) | 6 or 1 |
| Head shape | `light:shape` | 12 (1%) | spherical |
| ID, operator | `ref`, `operator` | 0 | — |

**The 833 are all there is, not a query gap** (checked 30 Nov 2026):
- Every way and relation is counted too, and so are the other tagging schemes (`man_made=street_lamp`,
  `light_source=*`, `light:method=*`, `street_lamp=*`, `light=*`): no more lamps.
- A bounding box around the city gives 1,435 (it takes in parts of the neighbouring comuni). The whole
  Città metropolitana has 6,826.
- Mapping is growing, from a low base: 57 lamps in Jan 2018, 209 in Jan 2023, 833 now. No large set
  was ever imported and then deleted.
- Other cities are also far from complete: Roma 12,853, Bologna 7,269, Milano 3,522, Firenze 2,036,
  Napoli 922.

**Roads are better covered than lamps.** 16,130 of 36,422 road segments (44%) carry `lit=*`, and
15,775 of them say `lit=yes`: residential, tertiary, secondary and primary streets, footways and
cycleways. So OSM can tell which streets are lit, but not the lamps' positions, power or flux.

## Estimated lamps along the lit roads

[place_lamps_on_lit_roads.py](place_lamps_on_lit_roads.py) fills the gap with an estimate: it puts lamps
along every lit road and keeps the 833 real ones.

```bash
python cim-database/public_lighting/place_lamps_on_lit_roads.py --preview    # --refresh to download OSM again
```

**Result (30 Nov 2026):** 51,090 lamps (833 mapped + 50,257 estimated) along 1,421 km of lit road, in
`data/torino_lamps_estimated.geojson` / `.csv` (WGS84 lon/lat plus EPSG:32632 x/y), with
`estimated_report.md` and two preview maps.

**How lamps are placed:**
- **Spacing:** the median distance between neighbouring real OSM lamps on each road class: 28 m on
  primary, 26 m on secondary, 21 m on residential streets, 18–22 m on footways and cycleways.
  - Tertiary uses 24 m. Its real lamps measure 14 m, because they stand on both sides of the road.
- **Position:** one row per way, on the right of the way's direction, half the carriageway width +
  0.5 m from its centre line. The real lamps sit a median 4.5 m out; the estimated ones 3.8 m.
  - Divided roads are two oneway ways in OSM, so they get a row on each side.
  - Squares mapped as areas get lamps on their outline.
- **Overlaps:** a lamp is dropped when another lamp (placed or real) is closer than 0.6 × its class
  spacing. So a path beside a street, or a real lamp, does not get a second lamp.
- **Left out:** tunnels and covered or indoor ways (ceiling lights), railway and bus platforms
  (station lighting), crossings, traffic islands and separately mapped sidewalks (the street lamps
  light them). Lamps outside the city boundary are dropped too.
- **Attributes:** every lamp has `source` (`osm` or `estimated`), its road (`osm_way_id`, `highway`,
  `road_name`), `offset_m` and `arm_azimuth_deg` (the arm points back to the road centre).
  - Estimated lamps also get class defaults for LED road lighting: `est_height_m` 4.5–12,
    `est_power_W` 25–120, `est_flux_lm` 2,800–15,000, `est_mount` bent or straight mast. These
    are assumptions, not data: about 2.3 MW in total.

**Limits:**
- It is a lower bound. Roads without a `lit` tag (56% of the city's segments) get no lamps, so the
  51k is about half of the real ~94k–115k. Most gaps are on the outskirts.
- Lamps hung on wires over the middle of the street, common in central Torino, are placed at the
  roadside.
- The spacing is the same along a whole road class. Real poles follow trees, junctions and driveways.

## In 3DCityDB and the web client

[load_street_lamps.py](load_street_lamps.py) loads the 51,090 lamps into the live 3DCityDB (65432) as
CityGML 2.0 city furniture, loaded on 30 Nov 2026.

| Object | gml:id | Lineage |
|---|---|---|
| 51,090 `frn:CityFurniture` (class "street lighting", function "street lamp") | `lamp_osm_n<node>`, `lamp_est_w<way>_<k>` | `torino_street_lamps` |
| 11 implicit-geometry prototypes: bent mast 7–12 m (1.8 m arm), straight mast 2–5 m (lantern on top), bollard, suspended head | `proto_lamp_<mount>_<height>` | — |
| 2 `app:X3DMaterial` in the global appearance `street_lamp_materials` | `mat_lamp_pole`, `mat_lamp_head` | — |
| 1 `dym:Dynamizer` + `AtomicTimeseries` on the head's `emissiveColor` | `DYN_street_lamp_light` | `dyn_street_lamps_torino` |

- **Ground height:** each lamp's reference point sits on the ground straight below it.
  - The ground is the relief TIN (`torino_v2_relief`), interpolated exactly on its 20 m triangles by
    `Relief` in [../transit/transit_common.py](../transit/transit_common.py).
  - A lamp on a road surface (`torino_v2_roads`, which is the relief lifted by 0.30 m) gets 0.30 m on
    top. 22,755 lamps stand on a road; 28,335 stand on the plain relief.
  - 19 lamps at the western city edge lie outside the relief grid and take the nearest relief point.
  - `Relief` caches the grid in `cim-database/transit/data/relief_grid.npz`. Delete the cache if
    the relief is ever reloaded.
- **Height fix (1 Dec 2026):** the first load placed the lamps with `ST_3DClosestPoint` on the first
  relief or road surface it found. That went wrong in two ways:
  - 14,155 of the lamps on a road got the relief instead, so they stood 0.30 m below the road. Their
    light pool, drawn 0.30 m above the lamp's foot, then lay in the road plane and flickered.
  - The closest point is not straight down. On steep triangles 207 lamps were off by more than
    0.25 m and 15 by more than 1 m, up to 1.66 m. Most of them are on the hill east of the Po.
  - Overall error was a median of 0 m, a p95 of 0.30 m and a max of 1.66 m.
  - `load_street_lamps.py --update-heights --commit` reset 24,745 reference points and their
    envelopes. A re-check then found every lamp within 1 mm of the ground, and the 3D Tiles were
    rebuilt and republished.
- **Orientation:** the transformation matrix turns the arm towards the road. Real OSM lamps point
  to the nearest lit road.
- **Generic attributes:** `lamp_source`, `osm_ref`, `road_class`, `road_name`, `mount`,
  `height_m`, `power_W` and `luminous_flux_lm`. A further attribute, `estimated`, lists which of
  these are assumptions.
- **The light:** `DYN_street_lamp_light` turns the head's emissive colour warm white (`#ffdb99`)
  while the daylight illuminance of the Torino weather station in the database
  (`WD_WS_Torino_Caselle_160590_daylightIlluminance`) is below 1,000 lx. That is the same rule that
  turns the windows to night.
  - The series has 732 switch points in 2026 and is lit 4,480 hours a year.
  - It is a step series (`ConstSucc`) with `cycle=P1Y`.
- **Gateway:** `GET /api/v1/dynamizer/appearance?lineage=dyn_street_lamps_torino&at=<time>` gives the
  state at any time.
- **Loading time:** a load takes about a minute. `--revert` removes it all; a dry-run remove test
  gave the same row counts as before.

**3D Tiles and viewer:**
- [lamps_to_3dtiles.py](lamps_to_3dtiles.py) exports the lamps from the database to an instanced 3D
  Tiles layer: 415 tiles of 500 m, 26 MB, published as `webmap-data/torino_street_lamps_3dtiles`.
  - Pole and head are features, so a click shows the lamp's attributes.
  - Each lamp also gets a light pool on the ground, transparent until lit. It is not part of the
    CityGML.
- [viewer/street-lamps.js](viewer/street-lamps.js) runs in the window-lights page
  http://130.192.238.11:28000/data/window-time/ (links in
  `cim-database/dynamizer/windows/viewer/viewer_link_window_time.txt`).
  - It reads the Dynamizer from the gateway.
  - With one shader, lamp heads glow and the light pools fade in from dusk to dawn.
  - The window panel gets a "street lamps" line.
- http://130.192.238.11:28000/data/torino-time/ shows the lamps with the trees, the windows and the
  Energy Center zones on one clock (`cim-database/dynamizer/torino-time/`).

```bash
python cim-database/public_lighting/load_street_lamps.py                 # dry run; --commit, --replace, --revert
python cim-database/public_lighting/load_street_lamps.py --update-heights   # only re-set ground z (dry run; --commit)
python cim-database/public_lighting/lamps_to_3dtiles.py <out_dir>         # about 4 min
cim-database/public_lighting/viewer/publish.sh <out_dir>                  # tiles + street-lamps.js
cim-database/dynamizer/windows/viewer/publish.sh cim-database/dynamizer/windows/viewer/window_light_classes.json   # the page
```

## Christmas lights: "Noi" in Via Garibaldi

[luci_artista/](luci_artista/README.md) adds *Noi* by Luigi Stoisa, the Luci d'Artista work in Via Garibaldi
(2026–2027 edition), to the same database and viewers:
- 15 red-tube arches as `frn:CityFurniture` (lineage `luci_artista_noi`);
- two Energy ADE schedules (`SL_luci_artista`): installed every year from 20 Nov to 10 Feb, lit at night while
  installed; the Dynamizers `DYN_noi_light` and `DYN_noi_installed_tube` / `_frame` follow them;
- the 3D Tiles layer `torino_noi_3dtiles`;
- `noi-lights.js`, which adds a "Noi" line under the street lamps on the window-time and torino-time pages.
