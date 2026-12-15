# Window lights: Torino weather (EPW) + EUReCA schedules → Dynamizers

The windows of every Torino building change colour with the time of day:

| State | Colour | When |
|---|---|---|
| daylight | light blue `#a8cfe8` | the EPW's outdoor illuminance is at least 1,000 lx |
| lights on | yellow `#ffc94d` | dark outside, and EUReCA's lighting schedule has the building's lights on |
| lights off | dark blue `#1e2e52` | dark outside, and the lights are off |

The weather file, the schedules and the window colours are all in the live 3DCityDB (65432), as
CityGML 2.0 + Energy ADE 3.0 + Dynamizer ADE objects. The web client page
http://130.192.238.11:28000/data/window-time/ shows them (links in
[viewer/viewer_link_window_time.txt](viewer/viewer_link_window_time.txt)).

## Inputs

**Weather.** `ITA_PM_Torino-Caselle.AP.160590_TMYx.2011-2025.epw` from
[climate.onebuilding.org](https://climate.onebuilding.org/WMO_Region_6_Europe/ITA_Italy/index.html).
- It is the latest Torino file there: a typical year (TMYx) built from the hourly records of
  2011–2025 (NCEI ISD, gaps filled from ERA5).
- Caselle airport (WMO 160590) is Torino's reference station. Torino Aeritalia (160595) has a
  2011–2025 file too; pass `--epw` to use it.
- The loader downloads the file once to `weather/` (git-ignored).

**Schedules.** EUReCA's `Schedules_total.xlsx`, sheets `residential`, `services` and `school`,
columns `Lighting` and `Occupancy (Total)`. They are copied to [eureca_lighting.csv](eureca_lighting.csv)
(`python lights.py extract <xlsx>` rewrites it).
- Rows are hour-ending, as in the workbook: hour 1 is 00:00–01:00.
- Buildings map to sheets by `bldg:function`: residential building → `residential`, office building →
  `services`, building for education and research → `school`.
- In this workbook the non-residential sheets have the residential weekday hours, half of them on
  Saturday, and nothing on Sunday. So offices and schools are lit on weekday evenings like homes, and
  dark all Sunday.

## How a state is decided

Everything is in [lights.py](lights.py); the loader and the viewer only carry its result.

1. **Day or night:** from the EPW's global horizontal illuminance for that hour (≥ 1,000 lx = day).
   EPW hours are in local standard time (UTC+1).
2. **Lights on or off:** EUReCA gives a lighting power (W/m²), not on/off. The power is read as the
   share of buildings with the lights on: the use's highest value is every building, three quarters
   of it is three buildings in four.
   - Each building is in one of 4 groups (a hash of its number `b_<n>`).
   - Group *k* (1–4) has its lights on while the share is at least (*k* − 0.5) / 4.
   - Schedules are read in Torino clock time (Europe/Rome, with summer time) and by day type
     (weekday, Saturday, Sunday).
3. **Result for homes:** lights on from dusk, a quarter of the buildings dark from 22:00, all dark
   from midnight to 06:00, three quarters lit again from 06:00 until it is light.

So there are 12 light classes (3 uses × 4 groups). Every building's windows follow their class.
In homes, groups 1–3 come out the same, because the residential profile only has the shares 0, ¼,
¾ and 1.

## In the database

| Object | gml:id | Lineage |
|---|---|---|
| `nrg3:WeatherStation` with 10 `nrg3:WeatherData`, each a `RegularTimeSeries` of 8,760 hourly values | `WS_Torino_Caselle_160590`, `WD_…_<type>` | `weather_torino_epw` |
| `nrg3:ScheduleLibrary` with 18 `AtomicSchedule` (24 hourly values each) and 6 `CompositeSchedule` weeks | `SL_eureca`, `SCH_eureca_<use>_<lighting\|occupancy>_<day type\|week>` | `eureca_schedules` |
| Global appearance with 12 `app:X3DMaterial`, linked to every window polygon of the class's buildings | `window_lights`, `mat_window_<class>` | — |
| Building attribute `window_light_class` (`residential_g3`, `services_g1`, …) | on the 52,002 `b_<n>` buildings | — |
| 12 `dym:Dynamizer` + `dym:AtomicTimeseries` | `DYN_window_light_<class>`, `TS_window_light_<class>_2026` | `dyn_window_lights_torino` |

- The weather data types are the Energy ADE codes: `airTemperature`, `humidity`,
  `globalSolarIrradiance`, `directSolarIrradiance` (horizontal: GHI − DHI), `diffuseSolarIrradiance`,
  `downwardTerrestrialRadiation`, `daylightIlluminance`, `windSpeed`, `windDirection` and `cloudiness`
  (oktas).
- Each WeatherData also has the yearly mean (`yearly_value`).
- The typical year is placed in 2026.
- Each Dynamizer targets its material's `diffuseColor`.
  - Its series has one TimeseriesML point per state change (about 1,000–1,400 a year), with
    interpolation `ConstSucc`: a colour holds until the next point. The state name is in each point's
    comment.
  - Generic attributes name its inputs: `weatherStation`, `schedule` (the EUReCA lighting week),
    `buildingCount` and `windowCount`.
  - The series is one year with `cycle=P1Y`, so any date maps onto 2026; weekdays are exact for 2026
    only.
- Nothing else changes: the window geometry, walls and roofs stay as they were.

The gateway serves the Dynamizers: `GET /api/v1/dynamizer/appearance?lineage=dyn_window_lights_torino&at=<time>`.
Its `valueAt` holds the step value (not a blend) for `ConstSucc` series.

## Run

From the repo root, in the `webgis` env:

```bash
python cim-database/dynamizer/windows/lights.py summary                       # states per class, no database
python cim-database/dynamizer/windows/load_window_lights.py                   # dry run: load, check, roll back
python cim-database/dynamizer/windows/load_window_lights.py --replace --commit --classes-json cim-database/dynamizer/windows/viewer/window_light_classes.json
python cim-database/dynamizer/windows/load_window_lights.py --revert          # dry run of removing it all
cim-database/dynamizer/windows/viewer/publish.sh cim-database/dynamizer/windows/viewer/window_light_classes.json
python cim-database/dynamizer/windows/viewer/test_headless.py <out_dir>       # checks the page in headless Chrome
```

- A load takes about 20 minutes. Most of it is linking the 1.4 M window polygons to their material;
  the server's disk (WAL writes) is the limit.
- `--revert --commit` removes everything the loader wrote.
- `--test-remove` (dry run only) loads, checks, removes again and reports any row count that differs.

## Viewer

[viewer/window-lights.js](viewer/window-lights.js) is loaded into the stock TUM web client, next to
the tree colours.
- It reads the 12 Dynamizers from the gateway, and which class each building is in from
  `window_light_classes.json`.
- Each building's window model (KML/glTF layer `torino_windows_v2.4`, one model per building) gets
  its class shader.
- Each clock tick sets the 12 class colours. Lit windows are emissive, so they glow at night.
- At night it also darkens the city, so the lit windows stand out. Add `win_night=0` to the URL to
  keep the scene lit.
  - The sun light is swapped for a fixed, dim, bluish light from high in the south-east. Cesium's sun
    keeps lighting walls that face it even when it is below the horizon.
  - The sky light on the KML layers and the 3D Tiles layers is turned down.
- The panel (bottom left) plays the day, jumps to a time, shows the share of buildings in each state
  per use, and names the class of the building under the mouse.
- The same page shows the 51,090 street lamps lit from dusk to dawn (`street-lamps.js`, see
  `cim-database/public_lighting/README.md`).
- http://130.192.238.11:28000/data/torino-time/ shows the windows together with the trees, the lamps
  and the Energy Center zones on one clock (`../torino-time/`, section 9 of `../README.md`).

## Limits

- The EPW is hourly, so colours change on the hour, not at the exact sunset minute.
- Lights are per building, not per window: all windows of a building change together.
- No public holidays: EUReCA's holiday list is not used.
