# Torino digital twin: daytime fly-over, ending at eye level by the Po

`torino_video.py` renders a 79-second, 1280×720, 25 fps video from the live 3DCityDB web client. It
ends at the viewpoint of a photo taken on the Po, and compares the two. Storyboard v3:

| Time (s) | Shot | Data shown |
|---|---|---|
| 0–14 | Bird's view over the centre, tilting to the horizon; Piazza Castello to the Mole Antonelliana | LoD2 buildings, windows, roads, water, relief; 3D Tiles landmarks |
| 14–29 | South along the Po to Parco del Valentino; orbit the castle | 104,969 street trees through a year, July back to July (36 tree-colour Dynamizers) |
| 29–44 | West to the Energy Center; orbit while a July day runs, 07:00–20:00 | 41 thermal zones coloured by air temperature (zone → Dynamizer → SensorConnection → `cim_ts`) |
| 44–50 | East-south-east across the city and the Po to the hill | tree colours run on to 30 November; the light turns into sunlight |
| 50–62 | Orbit in front of the hill's west slope, 1.6 km out and 700 m up | 30 November, the sun from dawn (08:15) to the photo's time, with shadows |
| 62–67.5 | Down to eye level (1.7 m) on the west bank, facing the hill | the photo's viewpoint |
| 69–71 | Wipe from the model to the photo, inside the photo's frame | — |
| 72–79 | Photo and model side by side | — |

```bash
cd cim-database/dynamizer/video
mkdir -p build/v3 && cp <the photo> build/v3/po_photo.jpg   # or PHOTO=<path>; build/po_photo.jpg also works
python torino_video.py stills build/v3     # one frame per camera keyframe + a few more: check them first
python torino_video.py frames build/v3     # all 1,975 frames (about 3–4 hours)
python torino_video.py encode build/v3     # build/v3/torino_digital_twin_v3.mp4 (H.264)
python torino_video.py compare build/v3    # build/v3/po_photo_vs_model.jpg (the two side by side)
```

- **Output:** `torino_digital_twin_v3.mp4` (1280×720). It is git-ignored, and so is the photo.
  - v2 (`build/torino_digital_twin.mp4`, 67.5 s) went centre → Energy Center → Valentino → Po.
  - v1 (29 Nov 2026, night sky) is kept as `torino_digital_twin_v1_night_sky*.mp4`.
- **Render time:**
  - 2.7–8 s per frame; more at eye level, where many more tiles load.
  - More again from 49 s on, where the shadow map is rendered too.
  - SwiftShader is CPU-bound (about 10 of 12 cores), so a second Chrome would not speed it up.
- **Frames only:** `START=` and `END=` render a range of frames.
- **Waits:** `PREROLL` sets the seconds before frame 0 (default 45), `MIN_WAIT` the minimum seconds
  per frame (default 0.6), and `ARRIVE_WAIT` the extra seconds at the eye-level view (default 40).
- **Light:**

  | Variable | Default | What it sets |
  |---|---|---|
  | `LIGHT` | 1.25 | intensity of the camera light |
  | `SUN_LIGHT` | 1.8 | intensity of the noon sun (lower when the sun is low) |
  | `PHOTO_TIME` | the photo's EXIF time, else 12:00 | the time the daylight shot runs to and the final view is lit for (local, clamped to 09:15–16:20) |
  | `SUN=0` | — | keeps the v2 camera light throughout: no sunlight, no shadows |
  | `SHADOWS=0` | — | sunlight without shadows |
  | `SHADOW_DARKNESS` | 0.45 | how dark the shadows are (0 is black) |

- **Needs:** google-chrome, websocket-client, scipy, Pillow, and an ffmpeg binary (`FFMPEG=` or the
  `imageio-ffmpeg` package).

## How it works

**The page**
- It opens the deployed all-in-one page `/data/torino-time/` with every Torino layer: trees,
  windows, street lamps and Energy Center zones, each driven by its Dynamizers.
- It adds `win_night=0`, so the windows add-on never darkens the scene.
- It hides the client UI and adds its own captions.
- Nothing on the server changes.

**Each frame**
1. The script sets the camera: an orbit around a target, interpolated with PCHIP, plus the lens
   angle.
2. It sets two clocks:
   - The Cesium clock drives the zones, windows and lamps, and from 47.5 s the sun. It holds at
     21 July 2025 07:00, runs 07:00 → 20:00 over the Energy Center, jumps to Monday 30 Nov 2026
     08:15 once the Energy Center is out of view, and runs to the photo's time over the hill.
   - A separate tree time drives the crown colours. At Valentino it runs a year from 21 July back
     to 21 July, so the trees are in leaf for the July day at the Energy Center. On the way to the
     hill it runs on to 30 November.
3. It waits until the globe, every 3D Tiles layer and every KML/glTF model is loaded, and the zone
   add-on has its frames.
4. It takes a screenshot.

**Light**
- Until 47.5 s, as in v2:
  - The light follows the camera at a lower intensity, so the faces in view are lit and the colours
    are not washed out.
  - The sky and the globe do not follow the sun (`enableLighting` and dynamic atmosphere lighting
    are off), so the sky is a daytime sky whatever the clock says. The first version held the clock
    at midnight for 39 s, so its horizon showed a night sky.
- From 47.5 to 50 s, on the way to the hill, the light turns into the sunlight at the Cesium clock
  time. The sun direction is computed as Cesium computes its own sun.
- From then on:
  - The globe and the sky are lit by that light (`enableLighting`, dynamic atmosphere lighting from
    the scene light), so the sky glows at dawn and is a day sky by mid-morning.
  - Shadows are on, with a 4096 shadow map. At 2048, the relief striped itself with shadow acne
    under the low November sun.
  - Near the horizon the sun is weaker and warmer.
- The clock never leaves daylight: the sun is 3° up at 08:15 and 23° at 12:00, and sets at about
  16:45.
- The sun chip shows the time, the sun's height and azimuth, and where the time sits in the day.

**Low camera**
- The client's KML tiling manager chooses tiles where the screen corners hit the bare globe at
  height 0, about 200 m below a camera standing on the relief. From a low camera, that point is
  hundreds of metres ahead, so the tiles around the viewer never load.
- The script replaces that frame with the view wedge from 300 m behind the camera, nearest tiles
  first (`EYE_FRAME_JS`):
  - from 48 s, the wedge reaches 3 km ahead while the camera is less than 700 m above the river,
    so the hill's slope loads during the daylight orbit;
  - from 64.5 s, at eye level, it reaches 2.5 km, as in v2.
- The page on the server is unchanged.

**Checked without the server.** The hill shots were checked in two stand-ins, since the server
cannot be reached from outside its network:
- **Camera path:** checked against the Copernicus GLO-30 surface model. The camera stays at least
  87 m above the surface, at the Energy Center orbit kept from v2, and 416 m above it over the hill.
- **JavaScript:** run in headless Chromium on Cesium 1.110, with that DEM as terrain:
  - the setup, overlay and per-frame JavaScript run without errors;
  - Cesium's sun is 3.4° up at azimuth 126° at 08:15, and 23.2° up at 175° at 12:00;
  - the sky, the shadows and the chip behave as intended.

**Not waited for**
- The client's KML tiling managers prefetch tiles forever, so the script cannot wait for them.
  Instead it waits a fixed minimum per frame.
- As a result, buildings far from the camera are not loaded in wide shots. The client caps the
  visible KML tiles at 200 per layer (`ac`).

**Zone colours**
- The legend is fixed at 25–29 °C.
- The 28 cooled zones are held at 26 °C by day; they switch to the 28 °C night setpoint at about
  19:30–20:00 (UTC+1), which the shot shows before sunset. The whole-run range would leave them all
  pale.

## The photo's viewpoint

The photo has no GPS data, so the viewpoint was worked out from what it shows.

**The bridge is Ponte Isabella:**
- it has five brick arches with white roundels, and is 160 m long;
- Ponte Balbis, the next bridge upstream, is three concrete spans.

**Which bank:**
- The far bank is the hill, so the photographer is on the west bank, facing north-east.

**Lens and distance** (the photo is 2016×1512):
- Two measurements fit only a 2× lens (f ≈ 2934 px, 37.9° wide): the arch size, and the hill's
  height compared with the model.
- With that lens, the 11.4 m from the bridge deck down to the water puts the camera 600 m from the
  bridge's east end. That point is just north of Ponte Balbis, which is why Balbis is not in the
  photo.

**The pose:**
- The camera stands 4 m from the water, at relief height + 1.7 m (217.0 m).
- Heading 69° and pitch +4.4° (tilted up) put two points of the model on their pixels in the photo:
  - the bridge's east end, at x = 0.347;
  - the far waterline, at y = 0.655.

**In the video:**
- The 16:9 frame keeps the photo's vertical angle (28.9°), so the centre 960×720 is the photo's frame.
- `EYE` in the script holds the pose.
