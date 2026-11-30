# Torino digital twin: fly-over video

`torino_video.py` renders a 56-second, 1280×720, 25 fps fly-over from the live 3DCityDB web client:

| Time (s) | Shot | Data shown |
|---|---|---|
| 0–8 | Over the centre, tilting to the horizon | LoD2 buildings, windows, roads, water, relief |
| 8–16 | Piazza Castello to the Mole Antonelliana | 3D Tiles landmarks |
| 17–33 | Orbit of Parco del Valentino | 104,969 street trees through one year, from the 36 tree-colour Dynamizers |
| 33–39 | West across the city | — |
| 39–50 | Orbit of the Energy Center | 41 thermal zones coloured by air temperature over 21 July 2025 (zone → Dynamizer → SensorConnection → `cim_ts`) |
| 50–56 | Pull-out over the city | — |

```bash
cd cim-database/dynamizer/video
python torino_video.py stills <out>   # one frame per camera keyframe, to check the framing
python torino_video.py frames <out>   # all 1,400 frames (about an hour)
python torino_video.py encode <out>   # <out>/torino_digital_twin.mp4 (H.264)
```

- **Output:** the video rendered on 29 Nov 2026 is `torino_digital_twin.mp4` (1280×720, 66 MB), with a 960×540 copy, `torino_digital_twin_960p.mp4` (22 MB). Both are git-ignored.
- **Render time:** 2.7–8 s per frame, depending on scene density, so the full render takes about 1.5 h. SwiftShader is CPU-bound (about 10 of 12 cores), so a second Chrome would not speed it up.
- **Frames only:** `START=` and `END=` render a range of frames.
- **`PREROLL`** sets the seconds to wait before frame 0 (default 45).
- **`MIN_WAIT`** sets the minimum seconds per frame (default 0.6).
- **Needs:** google-chrome, websocket-client, scipy, and an ffmpeg binary (`FFMPEG=` or the `imageio-ffmpeg` package).

## How it works

**The page**
- It opens the deployed tree-time page with every Torino layer.
- It injects the Energy Center add-on (`/data/ec-time/dynamizer-time.js`).
- It hides the client UI and adds its own captions.
- Nothing on the server changes.

**Each frame**
1. The script sets the camera (an orbit around a target, interpolated with PCHIP) and two clocks:
   - the Cesium clock drives the zones;
   - a separate tree time drives the crown colours. The tree calendars repeat every year, so the trees can run a full year and still be in July colours when the zones scene starts.
2. It waits until the globe, every 3D Tiles layer and every KML/glTF model is loaded, and the zone add-on has its frames.
3. It takes a screenshot.

**Light**
- The light follows the camera, so the faces in view are always lit and the clock never darkens the scene.

**Not waited for**
- The client's KML tiling managers prefetch tiles forever, so the script cannot wait for them. Instead it waits a fixed minimum per frame.
- As a result, buildings far from the camera are not loaded in wide shots. The client caps the visible KML tiles at 200 per layer (`ac`).

**Zone colours**
- The legend is fixed at 25–29 °C. The 28 cooled zones have a cooling setpoint of 26 °C by day and 28 °C at night, so they read blue by day and orange at night; the whole-run range would leave them all pale. The other 13 zones have no cooling.
