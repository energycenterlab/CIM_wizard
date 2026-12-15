# Luci d'Artista: "Noi" in Via Garibaldi

*Noi* ("us"), by Luigi Stoisa (1998), is the Luci d'Artista Christmas light work in Via Garibaldi in the
2026–2027 edition (the 29th). It is a row of suspended arches over the street. Each arch is a man and a woman
drawn in red fluorescent tube. They lean towards each other with their feet towards the edges of the street,
and their heads interpenetrate at the top.

These scripts put the work into the live 3DCityDB (65432) as CityGML 2.0 city furniture, with two Energy ADE
schedules and the Dynamizers that follow them. It is installed every year from 20 November to 10 February, and
lit red at night while it is installed. The web client shows it as a 3D Tiles layer that follows the same schedules.

## What is known, what is estimated

| Value | Used | Source |
|---|---|---|
| Location | Via Garibaldi, 2026–2027 | Piemonte Weekend, Viaggiapiccoli, Italian Art Journal, Turinoise (2026/27 lists) |
| Number of arches | 15 | Guida Torino 2025/26: "quindici coppie di profili luminosi" |
| Arch width | 8 m, toe to toe | MuseoTorino: "arcate sospese, larghe 8 metri" |
| Light | red fluorescent tube | MuseoTorino: "tubi fluorescenti rossi" |
| Installed | every year 20 Nov – 10 Feb | **the user's scenario** (2 Dec 2026). The 2026–2027 edition runs 23 Oct 2026 – 10 Jan 2027 |
| Lit | at night while installed (dusk to dawn) | **the user's scenario**. Guides give 18:00–23:45, as indicative and "not guaranteed"; the city publishes none |
| Height | toes 5.3 m, heads 9.3 m above the street | **estimate**, from a photo of the street (iPhone 2x, arches 8 m wide as the scale) |
| Figure outline, frame, cables | stylised side profiles; a steel frame; cables to the facades | **estimate**, from the same photo |
| Where along the street | evenly over the usable length (below) | **estimate**: the sources name only the street |

Sources: [MuseoTorino](https://www.museotorino.it/view/s/554b148d59d64d78b5612211f2e46cbf),
[Guida Torino](https://www.guidatorino.com/luci-artista-torino-2025-mappa/),
[Piemonte Weekend](https://www.piemonteweekend.it/articoli/luci-artista-torino/),
[Turinoise](https://www.turinoise.it/luci-dartista-mappa/),
[Viaggiapiccoli](https://www.viaggiapiccoli.com/torino-le-luci-dartista-per-natale-dove-trovarle/) (read 2 Dec 2026).

## Geometry ([noi_geometry.py](noi_geometry.py))

The arch is drawn in its own plane: x across the street, z up from the street surface below the centre of the arch.

- **Tube:** each figure is a closed outline (head, face, chest, belly, thighs, knees, calves, pointed toes; the
  woman with a bust and wider hips). The bodies are narrowed to 85% below the neck, to match the photo. The outline
  is smoothed and resampled every 6 cm, then swept as a tube with a 3 cm square section. That gives 1,648 quads
  and 24.7 m of tube per arch.
- **Frame:** a back rail above each figure, a front rail below it, three cross bars, and a bar joining the two
  rails at the top. The bars have a 2.5 cm section.
- **Cables:** from the top of each back rail up to the facade, 1.5 m higher, and from each foot end level to the
  facade. They differ per arch, because the street width differs.
- `python noi_geometry.py preview.png` draws the arch.

## In 3DCityDB ([load_noi.py](load_noi.py))

Loaded on 2 Dec 2026:

| Object | gml:id | Lineage |
|---|---|---|
| 15 `frn:CityFurniture`: class "festive lighting", function "light art installation", usage "Luci d'Artista" | `noi_garibaldi_01` … `_15`, from Piazza Castello | `luci_artista_noi` |
| 1 implicit-geometry prototype (tube → `mat_noi_tube`, frame → `mat_noi_frame`) | `proto_noi_arch` | — |
| 15 lod2 MultiSurfaces of the cables, in world coordinates, one per arch | `noi_garibaldi_<nn>_cables` | — |
| 2 `app:X3DMaterial` in the global appearance `noi_materials` | `mat_noi_tube`, `mat_noi_frame` | — |
| `nrg3:ScheduleLibrary` with 2 `nrg3:AtomicSchedule` (type `typicalYear`), each on a `RegularTimeSeries` | `SL_luci_artista`, `SCH_noi_installation`, `SCH_noi_lighting` | `luci_artista_schedules` |
| 3 `dym:Dynamizer` + `AtomicTimeseries`: the tube's `emissiveColor`, the tube's and the frame's `transparency` | `DYN_noi_light`, `DYN_noi_installed_tube`, `DYN_noi_installed_frame` | `dyn_luci_artista_noi` |

**Placement:**
- The street is the OSM axis of Via Giuseppe Garibaldi (ways 667863901, 196500632, 152186221 and 395600341),
  1,064 m from Piazza Castello to Piazza Statuto.
- The facades are the ground surfaces of the buildings in the database. The street is 11.1–11.7 m wide at the arches.
- An arch can hang where both facades stand 9–16 m apart for 1.5 m either side, and no street lamp of the street
  is within 2.5 m. This leaves out the cross streets, the ends and the front of the Chiesa dei Santi Martiri.
  The church is not among the buildings in the database, so cables there would hang from nothing.
- The 15 arches are spread evenly over that usable length, from 25 m to 1,038 m. That is about 50–60 m apart,
  with longer gaps at the church (133 m), at Corso Valdocco / Corso Palestro (137 m) and at Via XX Settembre
  near Piazza Castello (90 m). The photo suggests about 50 m, which is consistent with this.
- Each arch hangs midway between the facades, across the street axis. Its reference point is on the street
  surface: the relief plus 0.30 m on `torino_v2_roads`, through `ground_heights()` of
  [../load_street_lamps.py](../load_street_lamps.py).
- The man is on the north-east side and the woman on the south-west side. This is an arbitrary choice.
- The positions are written to `../data/noi_arches.geojson`.

**Attributes:**
- Every arch has `artwork`, `artist`, `artwork_year`, `event`, `installed_period`, `installation_schedule`,
  `lighting_schedule`, `light_source`, `figures`, `arch_index`, `arch_count`, `street`, `street_width_m`, `span_m`, `toe_height_m`,
  `head_height_m`, `tube_length_m`, `distance_from_piazza_castello_m`, `dynamizer` and `source`.
- `estimated` lists the values that are assumptions.

**The two schedules** (Energy ADE, in `SL_luci_artista`, the same model as the EUReCA schedules of the windows):

| Schedule | Time series | 1 means | Per year |
|---|---|---|---|
| `SCH_noi_installation` | `TS_noi_installation_2026`: 365 daily values, Europe/Rome days | installed: 20 Nov – 10 Feb | 83 days (1 Jan – 10 Feb, 20 Nov – 31 Dec) |
| `SCH_noi_lighting` | `TS_noi_lighting_2026`: 8,760 hourly values, UTC+1 as the EPW | installed and night | 1,285 h, about 15.5 h a night |

- Night is the rule the street lamps and the windows use: the daylight illuminance of the Torino weather station in
  the database (`WD_WS_Torino_Caselle_160590_daylightIlluminance`) is below 1,000 lx. So the arches light up at
  dusk and go off at dawn.
- Both are typical years placed in 2026 (like the EPW) and repeat every year.
- Values are 0/1 (`constantInSucceedingInterval`, acquisition `estimation`).

**The Dynamizers** follow the schedules. Each one is a step series (`ConstSucc`, `cycle=P1Y`) with one point per change:
- `DYN_noi_light`: the tube's `emissiveColor` is red (`#ff2a14`) while `SCH_noi_lighting` is 1, and black
  otherwise. 170 points.
- `DYN_noi_installed_tube` and `DYN_noi_installed_frame`: the `transparency` of the tube and of the frame (which the
  cables share) is 0 while `SCH_noi_installation` is 1, and 1 otherwise, so the arches are not there. 4 points each.
- Their generic attributes name the schedule, the library and, for the light, the weather station.
- `GET /api/v1/dynamizer/appearance?lineage=dyn_luci_artista_noi&at=<time>` on the gateway gives the state at
  any time. The gateway needed no change.
- The first load (2 Dec 2026) used the published season and hours (23 Oct – 10 Jan, 18:00–23:45). The schedules
  replaced them the same day.

```bash
python cim-database/public_lighting/luci_artista/load_noi.py                    # dry run; --commit, --replace, --revert
python cim-database/public_lighting/luci_artista/load_noi.py --test-remove      # load, remove, compare row counts
```

A load takes about 5 s. A dry-run `--revert` brings every table, the schedule tables included, back to its row
count from before the first load.

## 3D Tiles and viewer

- [noi_to_3dtiles.py](noi_to_3dtiles.py) exports the arches to `webmap-data/torino_noi_3dtiles`: one 210 kB tile.
  - Tube and frame are GPU instances of the prototype; the cables are one mesh.
  - Each instance is turned in the tile's east-north-up frame, which includes the −0.9° UTM grid convergence.
    So the cables, which are in EPSG:32632, meet the frame.
  - Tube, frame and cables are pickable and show the arch's attributes. The layer needs `ds=Embedded`.
  - A halo ribbon (0.44 m wide) along each outline, transparent until lit, makes the 3 cm tube visible from a
    distance. It is not part of the CityGML.
- [viewer/noi-lights.js](viewer/noi-lights.js) reads the three Dynamizers from the gateway.
  - Outside the installation period it hides the layer.
  - While the light is on, one shader makes the tubes glow red with an orange core, as in the photo, fades the
    halo in and gives the frame a little of the red.
  - It adds a "Noi, Via Garibaldi" line under the street lamps in the window-lights panel: lit, off or not installed.
- The window-lights page (http://130.192.238.11:28000/data/window-time/) and the all-in-one page
  (http://130.192.238.11:28000/data/torino-time/) load it. Every link in
  `cim-database/dynamizer/windows/viewer/viewer_link_window_time.txt` and
  `cim-database/dynamizer/torino-time/viewer_link_torino_time.txt` has the layer. Both files also have a Via
  Garibaldi link at 19:00 on 2 Dec 2026, seen from 50 m above Piazza Castello. A lower or flatter camera loads no
  KML buildings near it (the client's tiling picks tiles where the screen corners meet the bare ellipsoid).
- Short link to that view with every layer: http://130.192.238.11:28000/data/torino-time/via-garibaldi.html.
  `cim-database/dynamizer/torino-time/publish.sh` writes it from the link file.
- [viewer/render_views.py](viewer/render_views.py) renders an eye-level view like the photo. It injects the
  view-wedge tiling patch of `cim-database/dynamizer/video/torino_video.py` into the test browser only.
- Checked on 2 Dec 2026 with [viewer/test_headless.py](viewer/test_headless.py). At 8 clock times the page
  agrees with the gateway on installed (layer shown) and lit:
  - 19:00, 00:30 and noon today;
  - 19 and 20 Nov, 10 and 11 Feb;
  - July.
  A click on an installed arch picks it. `cim-database/dynamizer/torino-time/test_headless.py` still passes.

```bash
python cim-database/public_lighting/luci_artista/noi_to_3dtiles.py <out_dir>    # about 1 s
cim-database/public_lighting/luci_artista/viewer/publish.sh <out_dir>           # tiles + noi-lights.js
cim-database/dynamizer/windows/viewer/publish.sh cim-database/dynamizer/windows/viewer/window_light_classes.json
cim-database/dynamizer/torino-time/publish.sh                                    # the two pages
python cim-database/public_lighting/luci_artista/viewer/test_headless.py <out_dir>   # lit/off vs the gateway
python cim-database/public_lighting/luci_artista/viewer/render_views.py <out_dir> --night-sky   # eye level, as the photo
```
