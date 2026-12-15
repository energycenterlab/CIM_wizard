# Torino digital twin: daytime fly-over, ending at eye level by the Po

`torino_video.py` renders a 67.5-second, 1280×720, 25 fps video from the live 3DCityDB web client. It
ends at the viewpoint of a photo taken on the Po, and compares the two:

| Time (s) | Shot | Data shown |
|---|---|---|
| 0–8 | Over the centre, tilting to the horizon | LoD2 buildings, windows, roads, water, relief |
| 8–14 | Piazza Castello to the Mole Antonelliana | 3D Tiles landmarks |
| 14–30 | West to the Energy Center; orbit while a July day runs, 07:00–20:00 | 41 thermal zones coloured by air temperature (zone → Dynamizer → SensorConnection → `cim_ts`) |
| 30–46 | South-east to Parco del Valentino; orbit | 104,969 street trees from 21 July through a year to 30 November (36 tree-colour Dynamizers) |
| 46–56.5 | Down the Po over Ponte Isabella, round to the west bank, down to eye level (1.7 m) | the photo's viewpoint |
| 57.6–61 | Wipe from the model to the photo, inside the photo's frame | — |
| 61–67.5 | Photo and model side by side | — |

```bash
cd cim-database/dynamizer/video
cp <the photo> build/po_photo.jpg          # or PHOTO=<path>
python torino_video.py stills build        # one frame per camera keyframe, to check the framing
python torino_video.py frames build        # all 1,688 frames (about 2 hours)
python torino_video.py encode build        # build/torino_digital_twin.mp4 (H.264)
python torino_video.py compare build       # build/po_photo_vs_model.jpg (the two side by side)
```

- **Output:** `torino_digital_twin.mp4` (1280×720) and a 960×540 copy. They are git-ignored, and so is
  the photo. The first version (29 Nov 2026, night sky) is kept as `torino_digital_twin_v1_night_sky*.mp4`.
- **Render time:** 2.7–8 s per frame, more at eye level, where many more tiles load.
  SwiftShader is CPU-bound (about 10 of 12 cores), so a second Chrome would not speed it up.
- **Frames only:** `START=` and `END=` render a range of frames.
- **Waits:** `PREROLL` sets the seconds before frame 0 (default 45), `MIN_WAIT` the minimum seconds
  per frame (default 0.6), and `ARRIVE_WAIT` the extra seconds at the eye-level view (default 40).
- **Light:** `LIGHT` sets the light intensity (default 1.25).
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
   - The Cesium clock drives the zones, windows and lamps. It runs 21 July 2025 07:00 → 20:00 over
     the Energy Center, then holds at Monday 30 Nov 2026, 12:00.
   - A separate tree time drives the crown colours. It stays in July while the zones run, then runs
     a year and four months to 30 November.
3. It waits until the globe, every 3D Tiles layer and every KML/glTF model is loaded, and the zone
   add-on has its frames.
4. It takes a screenshot.

**Daytime**
- The sky and the globe no longer follow the sun (`enableLighting` and dynamic atmosphere lighting
  are off), so the sky stays a daytime sky whatever the clock says.
  - The first version held the clock at midnight for 39 s, so its horizon showed a night sky.
- The light follows the camera at a lower intensity than before, so the faces in view are lit and
  the colours are not washed out.

**Eye level**
- The client's KML tiling manager chooses tiles where the screen corners hit the bare globe at
  height 0, about 200 m below a camera standing on the relief. Seen from eye level, that point is
  hundreds of metres ahead, so the tiles around the viewer never load.
- From 52 s on, the script replaces that frame with the view wedge, from 300 m behind the camera to
  2.5 km ahead, nearest tiles first (`EYE_FRAME_JS`). The page on the server is unchanged.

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
