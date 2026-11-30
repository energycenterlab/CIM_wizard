"""Render a daytime fly-over of the Torino digital twin that ends at eye level by the Po, next to a photo.

    python cim-database/dynamizer/video/torino_video.py stills  <out_dir>   # one frame per keyframe
    python cim-database/dynamizer/video/torino_video.py frames  <out_dir>   # every frame (JPEG)
    python cim-database/dynamizer/video/torino_video.py encode  <out_dir>   # frames -> MP4 (H.264)
    python cim-database/dynamizer/video/torino_video.py compare <out_dir>   # photo | model still, full size

The page is the deployed all-in-one Torino page (:28000/data/torino-time/: street trees, window
lights, street lamps and the Energy Center zones, each driven by its Dynamizers). Frames are
rendered deterministically in headless Chrome (SwiftShader WebGL): for each frame the camera and
the clocks are set, the script waits until every layer has loaded its tiles and the add-ons have
applied their colours, then takes a screenshot. Nothing on the server changes.

The flight ends on the west bank of the Po near Ponte Balbis, 1.7 m above the riverside path,
looking at Ponte Isabella and the hill: the viewpoint of the photo in <out_dir>/po_photo.jpg (PHOTO=
to use another file). The camera pose and lens were fitted to the photo (EYE below). The last
seconds wipe from the model to the photo and show both side by side.

Needs: google-chrome, websocket-client, scipy, Pillow, and an ffmpeg binary (FFMPEG env var, or the
imageio-ffmpeg package on PYTHONPATH).
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator

HERE = Path(__file__).resolve().parent


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_ec_test = _load("ec_headless", HERE.parent / "viewer" / "test_headless.py")
_tt_test = _load("torino_time_headless", HERE.parent / "torino-time" / "test_headless.py")
CDP, wait = _ec_test.CDP, _ec_test.wait

FPS = 25
WIDTH, HEIGHT = 1280, 720
PORT = 9335
MIN_WAIT = float(os.environ.get("MIN_WAIT", "0.6"))

# ---------------------------------------------------------------------------------------------
# The photo's viewpoint, fitted on the model (see README): camera on the west bank, 4 m from the
# water and 600 m from the east end of Ponte Isabella; the bridge's east end and the far waterline
# land on their pixels in the photo. Lens: iPhone 2x, f = 2934 px on the 2016 x 1512 photo
# (37.9 deg wide, 28.9 deg high). In the 16:9 video the same vertical angle is 49.2 deg wide, so
# the centre 960 x 720 of the frame is the photo's frame.
# ---------------------------------------------------------------------------------------------
EYE = {"lon": 7.678601, "lat": 45.042403, "z": 216.97, "heading": 69.0, "pitch": 4.36,
       "target": (7.685702, 45.044329, 262.58), "range": 600.0, "fov": 49.22, "ground": 215.27}
PHOTO_BOX = (160, 0, 960, 720)       # x, y, w, h of the photo's frame inside the video frame

# ---------------------------------------------------------------------------------------------
# Storyboard. Camera keyframes orbit a target: (t [s], lon, lat, alt [m], heading, pitch [deg],
# range [m], horizontal fov [deg]). Every channel is interpolated with PCHIP (smooth, no
# overshoot); range in log. From the Energy Center on, the camera keeps turning left.
# ---------------------------------------------------------------------------------------------
CAMERA = [
    # establishing: almost top-down over the centre, turning and tilting towards the horizon
    (0.0,  7.6800, 45.0665, 240, 10,   -50, 2000, 60),
    (6.0,  7.6835, 45.0685, 245, 40,   -40, 1600, 60),
    # Piazza Castello and the Mole
    (10.0, 7.6870, 45.0700, 260, 70,   -27, 1100, 60),
    (14.0, 7.6915, 45.0695, 290, 105,  -18, 620,  60),
    # west across the city to the Energy Center (Politecnico); orbit while a July day runs
    (17.5, 7.6740, 45.0670, 260, 190,  -48, 1150, 60),
    (21.0, 7.6566, 45.0675, 255, 215,  -33, 185,  60),
    (30.0, 7.6564, 45.0675, 255, 140,  -31, 170,  60),
    # south-east to Parco del Valentino; slow orbit while the trees run through a year
    (32.5, 7.6730, 45.0600, 250, 50,   -52, 1250, 60),
    (35.0, 7.6862, 45.0545, 240, -30,  -30, 800,  60),
    (40.5, 7.6862, 45.0535, 240, -100, -28, 640,  60),
    (46.0, 7.6855, 45.0515, 238, -170, -30, 700,  60),
    # down the Po over Ponte Isabella, round to the west bank, down to eye level
    (50.0, 7.6849, 45.0450, 222, -210, -28, 750,  60),
    (53.5, *EYE["target"], -285, -12, 600, 56),
    (56.5, *EYE["target"], EYE["heading"], EYE["pitch"], EYE["range"], EYE["fov"]),
    (57.8, *EYE["target"], EYE["heading"], EYE["pitch"], EYE["range"], EYE["fov"]),
]
T_ARRIVE = 56.5
EYE_TILES = (52.0, EYE["ground"])    # from this time on, load the KML tiles around a low camera
DURATION = 67.5

# Cesium clock (Energy Center zones, windows, street lamps): (t0, t1, iso0, iso1) linear pieces,
# held between. Daytime throughout; the sky and the light do not follow it (see SETUP_JS).
CLOCK = [
    (0.0,  19.5, "2025-07-21T06:00:00Z", "2025-07-21T06:00:00Z"),   # 21 July 2025, 07:00 UTC+1
    (19.5, 30.0, "2025-07-21T06:00:00Z", "2025-07-21T19:00:00Z"),   # zones 07:00 -> 20:00
    (30.5, DURATION, "2026-11-30T11:00:00Z", "2026-11-30T11:00:00Z"),   # Mon 30 Nov 2026, 12:00
]
# Tree time (crown colours, yearly cycle): July while the zones run, then a year and four months
# to 30 November, the date the model is compared with the photo.
TREE_CLOCK = [
    (0.0,  33.5, "2025-07-21T11:00:00Z", "2025-07-21T11:00:00Z"),
    (33.5, 34.5, "2025-07-21T11:00:00Z", "2025-09-15T11:00:00Z"),
    (34.5, 37.5, "2025-09-15T11:00:00Z", "2025-12-10T11:00:00Z"),   # autumn colours, slower
    (37.5, 38.5, "2025-12-10T11:00:00Z", "2026-03-10T11:00:00Z"),   # bare
    (38.5, 41.0, "2026-03-10T11:00:00Z", "2026-05-25T11:00:00Z"),   # blossom and leaf-out
    (41.0, 42.0, "2026-05-25T11:00:00Z", "2026-09-15T11:00:00Z"),
    (42.0, 45.5, "2026-09-15T11:00:00Z", "2026-11-30T11:00:00Z"),   # autumn again, to 30 Nov
]

# Captions: (t_in, t_out, heading, detail). Fade 0.6 s.
CAPTIONS = [
    (0.6, 8.5, "Torino digital twin",
     "3DCityDB 4.4 · CityGML 2.0 · Energy ADE 3.0 · Dynamizer ADE"),
    (9.0, 15.5, "Buildings, windows, roads and landmarks",
     "LoD2 city model + 3D Tiles landmarks: Piazza Castello, Mole Antonelliana"),
    (19.5, 30.0, "Energy Center: 41 thermal zones, 21 July 2025",
     "Zone air temperature 07:00–20:00 (EnergyPlus) · zone → Dynamizer → SensorConnection → cim_ts"),
    (33.5, 46.5, "104,969 street trees through the year",
     "36 crown colour classes · one Dynamizer each (TimeseriesML keyframes)"),
    (47.5, 57.8, "Down to eye level by the Po",
     "West bank near Ponte Balbis, 1.7 m above the path · Ponte Isabella and the hill ahead"),
]
TREE_CHIP = (33.5, 46.8)       # date + season chip with tree swatches
EC_CHIP = (19.5, 30.0)         # time chip with temperature legend
WIPE = (58.0, 60.0)            # model -> photo, inside the photo's frame
SPLIT = (61.0, 61.6)           # fade to photo | model side by side, held to the end

COMPARE_TEXT = {
    "title": "Photo and digital twin from the same viewpoint",
    "sub": "Po, west bank near Ponte Balbis · eye height 1.7 m · heading 69° · 38° lens (phone 2×)",
    "photo": "late November",
    "model": "30 November, tree colours from the Dynamizers",
    "notes": ["In both: the river and its banks, the far bank and the hill with its villas; "
              "Ponte Isabella is in the same place, but the model has only its flat road deck",
              "Not in the model: the woods on the hill (only the 104,969 street trees are mapped), "
              "the bridge's arches, reflections and clouds"],
}


@dataclass
class Frame:
    i: int
    t: float
    cam: tuple
    clock: str
    tree: str
    caption: tuple | None
    cap_alpha: float
    chip: str | None
    chip_alpha: float
    eye: float | None        # ground height for the eye-level tile frame, or None
    compare: dict | None     # {"wipe": 0..1, "shade": 0..1, "split": 0..1} in the last seconds


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def clock_at(t: float, pieces=None) -> str:
    pieces = CLOCK if pieces is None else pieces
    last = pieces[0][2]
    for t0, t1, a, b in pieces:
        if t < t0:
            return last
        if t <= t1:
            if t1 == t0:
                return b
            f = (t - t0) / (t1 - t0)
            da, db = _parse(a), _parse(b)
            return _iso(da + (db - da) * f)
        last = b
    return last


def fade(t: float, t_in: float, t_out: float, d: float = 0.6) -> float:
    if t < t_in or t > t_out:
        return 0.0
    return max(0.0, min(1.0, (t - t_in) / d, (t_out - t) / d))


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def compare_at(t: float) -> dict | None:
    if t < WIPE[0] - 0.4:
        return None
    return {"shade": ease((t - (WIPE[0] - 0.4)) / 0.4),
            "wipe": ease((t - WIPE[0]) / (WIPE[1] - WIPE[0])),
            "split": ease((t - SPLIT[0]) / (SPLIT[1] - SPLIT[0]))}


def build_frames() -> list[Frame]:
    k = np.array(CAMERA, dtype=float)
    ts = k[:, 0]
    chans = [k[:, 1], k[:, 2], k[:, 3], np.unwrap(np.radians(k[:, 4])), k[:, 5], np.log(k[:, 6]), k[:, 7]]
    interps = [PchipInterpolator(ts, c) for c in chans]
    frames = []
    n = int(round(DURATION * FPS))
    for i in range(n):
        t = i / FPS
        tc = min(t, ts[-1])
        lon, lat, alt, hd, pitch, lr, fov = (float(f(tc)) for f in interps)
        cam = (lon, lat, alt, float(np.degrees(hd)) % 360, pitch, float(np.exp(lr)), fov)
        cap, ca = None, 0.0
        for c in CAPTIONS:
            a = fade(t, c[0], c[1])
            if a > 0:
                cap, ca = (c[2], c[3]), a
        chip, cha = None, 0.0
        if fade(t, *TREE_CHIP) > 0:
            chip, cha = "tree", fade(t, *TREE_CHIP)
        elif fade(t, *EC_CHIP) > 0:
            chip, cha = "ec", fade(t, *EC_CHIP)
        eye = EYE_TILES[1] if t >= EYE_TILES[0] else None
        frames.append(Frame(i, t, cam, clock_at(t), clock_at(t, TREE_CLOCK), cap, ca, chip, cha, eye, compare_at(t)))
    return frames


def camera_height(cam: tuple) -> float:
    """Height of the camera itself (the orbit target is at cam[2])."""
    return cam[2] - cam[5] * math.sin(math.radians(cam[4]))


# ---------------------------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------------------------
def page_url(first: Frame) -> str:
    """The torino-time page with every Torino layer; windows stay in day mode (no darkening)."""
    url = _tt_test.page_url(first.clock, {"la": "45.06", "lo": "7.68", "h": "3000", "hd": "30", "p": "-35", "r": "0"})
    return url + "&win_night=0&dyn_min=25&dyn_max=29"


OVERLAY_CSS = """
#uiMenu, .cesium-viewer-toolbar, .cesium-viewer-animationContainer, .cesium-viewer-timelineContainer,
.cesium-viewer-fullscreenContainer, #loadingIndicator, .navigation-controls, .compass, .distance-legend,
#tree-phenology-panel, #dynamizer-time-panel, #window-lights-panel, #street-lamps-panel,
[id^=citydb_][id$=Inspector], .cesium-infoBox, .cesium-selection-wrapper, [id*=plash] { display: none !important; }
.cesium-credit-textContainer, .cesium-credit-expand-link { display: none !important; }
.cesium-viewer-bottom { bottom: 4px !important; left: auto !important; right: 8px !important; opacity: .55; transform: scale(.8); transform-origin: right bottom; }
#film { position: fixed; inset: 0; pointer-events: none; z-index: 10000; font-family: 'Inter', 'Helvetica Neue', Arial, sans-serif; color: #fff; }
#film .cap { position: absolute; left: 48px; bottom: 54px; max-width: 760px; padding: 14px 20px 14px 18px; z-index: 3;
  background: linear-gradient(90deg, rgba(10,14,20,.78), rgba(10,14,20,.45)); border-left: 4px solid #4fc3f7; border-radius: 3px; }
#film .cap h1 { margin: 0 0 4px; font-size: 30px; font-weight: 700; letter-spacing: .2px; text-shadow: 0 1px 3px #0009; }
#film .cap p { margin: 0; font-size: 16px; color: #d7e3ea; }
#film .brand { position: absolute; left: 48px; top: 30px; padding: 6px 12px; font-size: 13px; letter-spacing: 3px; text-transform: uppercase;
  color: #e8f4fa; background: rgba(10,14,20,.6); border-radius: 3px; z-index: 4; }
#film .brand b { color: #4fc3f7; }
#film .chip { position: absolute; right: 40px; top: 30px; min-width: 300px; padding: 12px 16px; border-radius: 4px;
  background: rgba(10,14,20,.72); box-shadow: 0 2px 8px #0006; }
#film .chip .when { font-size: 26px; font-weight: 700; font-variant-numeric: tabular-nums; }
#film .chip .sub { font-size: 13px; color: #b9c9d2; margin-top: 2px; }
#film .sw { display: grid; grid-template-columns: repeat(2, 1fr); gap: 4px 14px; margin-top: 10px; font-size: 13px; }
#film .sw div { display: flex; align-items: center; gap: 7px; white-space: nowrap; }
#film .sw i { width: 16px; height: 16px; border-radius: 3px; border: 1px solid #0007; flex: none; }
#film .bar { height: 12px; margin-top: 10px; border-radius: 2px; }
#film .ticks { display: flex; justify-content: space-between; font-size: 12px; color: #d7e3ea; margin-top: 3px; font-variant-numeric: tabular-nums; }
#film .cmp { position: absolute; inset: 0; z-index: 2; }
#film .cmp .bars { position: absolute; inset: 0; background: #0b0f14; opacity: 0;
  -webkit-mask: linear-gradient(90deg, #000 160px, transparent 160px, transparent 1120px, #000 1120px); }
#film .cmp .wipe { position: absolute; left: 160px; top: 0; width: 960px; height: 720px; overflow: hidden; clip-path: inset(0 100% 0 0); }
#film .cmp .wipe img { width: 960px; height: 720px; display: block; }
#film .cmp .line { position: absolute; top: 0; height: 720px; width: 3px; margin-left: -1px; background: #fff; box-shadow: 0 0 8px #000a; opacity: 0; }
#film .cmp .tag { position: absolute; top: 300px; font-size: 13px; letter-spacing: 3px; text-transform: uppercase; color: #e8f4fa;
  padding: 6px 10px; background: rgba(10,14,20,.6); border-radius: 3px; opacity: 0; }
#film .cmp .split { position: absolute; inset: 0; background: #0b0f14; opacity: 0; padding: 34px 0 0; text-align: center; }
#film .cmp .split h2 { margin: 26px 0 4px; font-size: 28px; font-weight: 700; }
#film .cmp .split .sub { font-size: 15px; color: #b9c9d2; }
#film .cmp .panes { display: flex; justify-content: center; gap: 16px; margin-top: 22px; }
#film .cmp figure { margin: 0; width: 592px; }
#film .cmp figure img { width: 592px; height: 444px; display: block; border-radius: 3px; }
#film .cmp figcaption { margin-top: 8px; font-size: 14px; color: #d7e3ea; text-align: left; }
#film .cmp figcaption b { color: #4fc3f7; font-weight: 700; margin-right: 6px; }
#film .cmp ul { list-style: none; margin: 14px auto 0; padding: 0; width: 1200px; text-align: left; font-size: 14px; color: #c9d6de; }
#film .cmp li { margin: 3px 0; }
"""

OVERLAY_JS = r"""
(() => {
  const st = document.createElement('style'); st.textContent = %CSS%; document.head.appendChild(st);
  const T = %TEXT%;
  const f = document.createElement('div'); f.id = 'film';
  f.innerHTML = '<div class="brand"><b>CIM</b> · Torino · 3DCityDB</div>' +
    '<div class="cap"><h1></h1><p></p></div><div class="chip"><div class="when"></div><div class="sub"></div><div class="extra"></div></div>' +
    '<div class="cmp"><div class="bars"></div><div class="wipe"><img class="ph"></div><div class="line"></div>' +
    '<div class="tag tl" style="left:178px">Photo</div><div class="tag tr" style="right:178px">Digital twin</div>' +
    '<div class="split"><h2></h2><div class="sub"></div><div class="panes">' +
    '<figure><img class="ph"><figcaption><b>Photo</b></figcaption></figure>' +
    '<figure><img class="mo"><figcaption><b>Model</b></figcaption></figure></div><ul></ul></div></div>';
  document.body.appendChild(f);
  f.querySelector('.split h2').textContent = T.title;
  f.querySelector('.split .sub').textContent = T.sub;
  const caps = f.querySelectorAll('.split figcaption');
  caps[0].appendChild(document.createTextNode(T.photo)); caps[1].appendChild(document.createTextNode(T.model));
  f.querySelector('.split ul').innerHTML = T.notes.map(n => '<li>' + n + '</li>').join('');
  const cap = f.querySelector('.cap'), chip = f.querySelector('.chip'), cmp = f.querySelector('.cmp');
  const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const MONTHS_LONG = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  const SEASON = ['winter','winter','spring','spring','spring','summer','summer','summer','autumn','autumn','autumn','winter'];
  const SHOW = [['plane','Plane tree'],['linden','Lime / linden'],['maple_yellow','Maple'],['horse_chestnut','Horse chestnut'],
                ['red_maple','Red maple'],['cherry_blossom','Ornamental cherry'],['ginkgo','Ginkgo'],['pine','Pine']];
  const PAL = ['#313695','#4575b4','#74add1','#abd9e9','#fee090','#fdae61','#f46d43','#d73027','#a50026'];
  function local(ms) { return new Date(ms + 3600e3); }   // UTC+1, as the add-ons
  window.__film = {
    images(photo, model) {
      if (photo) cmp.querySelectorAll('img.ph').forEach(i => i.src = photo);
      if (model) cmp.querySelectorAll('img.mo').forEach(i => i.src = model);
    },
    compare(c) {
      cmp.style.display = c ? '' : 'none';
      if (!c) return;
      const x = c.wipe;
      cmp.querySelector('.bars').style.opacity = 0.82 * c.shade;
      cmp.querySelector('.wipe').style.clipPath = 'inset(0 ' + (100 * (1 - x)).toFixed(2) + '% 0 0)';
      const line = cmp.querySelector('.line');
      line.style.left = (160 + 960 * x) + 'px';
      line.style.opacity = (x > 0.002 && x < 0.998) ? 1 : 0;
      cmp.querySelector('.tl').style.opacity = c.shade * Math.min(1, x * 6);
      cmp.querySelector('.tr').style.opacity = c.shade * Math.min(1, (1 - x) * 6);
      cmp.querySelector('.split').style.opacity = c.split;
    },
    set(o) {
      cap.style.opacity = o.capAlpha; chip.style.opacity = o.chipAlpha;
      if (o.caption) { cap.querySelector('h1').textContent = o.caption[0]; cap.querySelector('p').textContent = o.caption[1]; }
      this.compare(o.compare);
      const ms = Date.parse(o.chip === 'tree' ? o.tree : o.clock), d = local(ms), extra = chip.querySelector('.extra');
      if (o.chip === 'tree' && window.treePhenology) {
        chip.querySelector('.when').textContent = d.getUTCDate() + ' ' + MONTHS_LONG[d.getUTCMonth()];
        chip.querySelector('.sub').textContent = SEASON[d.getUTCMonth()] + ' · crown colour by species (yearly cycle)';
        const S = treePhenology.state;
        extra.innerHTML = '<div class="sw">' + SHOW.filter(x => S.byId.has(x[0])).map(x => {
          const cur = S.current.get(x[0]);
          return '<div><i style="background:' + (cur ? cur.hex : '#888') + '"></i>' + x[1] + '</div>'; }).join('') + '</div>';
      } else if (o.chip === 'ec' && window.dynamizerTime) {
        const S = dynamizerTime.state, k = S.k, fr = S.frames;
        let txt = '';
        if (fr && k >= 0) {
          const end = local(Date.parse(fr.times[k])), beg = new Date(end.getTime() - 15 * 60e3);
          const hm = x => ('0' + x.getUTCHours()).slice(-2) + ':' + ('0' + x.getUTCMinutes()).slice(-2);
          txt = beg.getUTCDate() + ' ' + MONTHS[beg.getUTCMonth()] + ' · ' + hm(beg) + '–' + hm(end);
        }
        chip.querySelector('.when').textContent = txt;
        chip.querySelector('.sub').textContent = 'zone air temperature (UTC+1) · cooled to 26 °C by day, 28 °C at night';
        const r = S.range;
        extra.innerHTML = '<div class="bar" style="background:linear-gradient(90deg,' + PAL.join(',') + ')"></div>' +
          '<div class="ticks"><span>' + r[0].toFixed(0) + ' °C</span><span>' + ((r[0] + r[1]) / 2).toFixed(0) +
          '</span><span>' + r[1].toFixed(0) + ' °C</span></div>';
      }
    }
  };
  return true;
})()
"""

# Eye-level shots: the client's KML tiling manager picks tiles where the screen corners hit the bare
# globe (height 0), hundreds of metres ahead of a camera standing on the relief, so the tiles
# around the viewer never load. While window.__eyeFrame = {ground, range} is set and the camera is
# within 450 m of that ground, the frame is the view wedge from 300 m behind the camera to `range`
# ahead, nearest tiles first.
EYE_FRAME_JS = r"""
(() => {
  if (CitydbKmlTilingManager.prototype.__eyePatched) return true;
  const orig = CitydbKmlTilingManager.prototype.createFrameBbox;
  CitydbKmlTilingManager.prototype.createFrameBbox = function () {
    const ef = window.__eyeFrame, cam = cesiumViewer.camera;
    if (!ef) return orig.call(this);
    const c = cam.positionCartographic;
    if (c.height - ef.ground > 450) return orig.call(this);
    const lon = Cesium.Math.toDegrees(c.longitude), lat = Cesium.Math.toDegrees(c.latitude);
    const mLat = 111320, mLon = 111320 * Math.cos(c.latitude), hd = cam.heading;
    const half = (cam.frustum.fov || 1.2) / 2 + 0.15, R = ef.range || 2500, back = 300;
    const pts = [[-back * Math.sin(hd), -back * Math.cos(hd)], [back * Math.cos(hd), -back * Math.sin(hd)],
                 [-back * Math.cos(hd), back * Math.sin(hd)]];
    for (let a = -half; a <= half + 1e-9; a += half / 4) pts.push([R * Math.sin(hd + a), R * Math.cos(hd + a)]);
    const xs = pts.map(p => lon + p[0] / mLon), ys = pts.map(p => lat + p[1] / mLat);
    return Promise.resolve({minX: Math.min(...xs), maxX: Math.max(...xs), minY: Math.min(...ys), maxY: Math.max(...ys),
                            refX: lon, refY: lat});
  };
  CitydbKmlTilingManager.prototype.__eyePatched = true;
  return true;
})()
"""

SETUP_JS = r"""
(() => {
  const v = cesiumViewer, s = v.scene;
  v.clock.shouldAnimate = false;
  v.clock.clockRange = Cesium.ClockRange.UNBOUNDED;
  // the tree add-on follows the Cesium clock; here the trees get their own time (TREE_CLOCK),
  // so remove its onTick listener and call treePhenology.update() per frame instead
  const ev = v.clock.onTick;
  for (let i = ev._listeners.length - 1; i >= 0; i--)
    if (/lastMs/.test(String(ev._listeners[i])) && /3600e3/.test(String(ev._listeners[i])))
      ev.removeEventListener(ev._listeners[i], ev._scopes[i]);
  s.postProcessStages.fxaa.enabled = true;
  v.entities.values.forEach(e => { if (e.rectangle) e.show = false; });   // blue layer extents
  // daytime sky whatever the clock: the sky and the globe do not follow the sun
  s.globe.enableLighting = false;
  s.globe.dynamicAtmosphereLighting = false;
  s.globe.dynamicAtmosphereLightingFromSun = false;
  if (s.skyAtmosphere) s.skyAtmosphere.show = true;
  // no specular sky light on the zones (it washes their colours out to pastels)
  if (window.dynamizerTime && dynamizerTime.state.tileset)
    dynamizerTime.state.tileset.imageBasedLighting.imageBasedLightingFactor = new Cesium.Cartesian2(1.0, 0.0);
  // a light that follows the camera (set per frame), so the faces in view are always lit
  s.light = new Cesium.DirectionalLight({direction: new Cesium.Cartesian3(0, 0, -1), intensity: %LIGHT%});
  return true;
})()
"""

READY_JS = r"""
(() => {
  const v = cesiumViewer, s = v.scene;
  if (!s.globe.tilesLoaded || !v.dataSourceDisplay.ready) return false;
  for (const l of webMap._layers) {
    if (l._active === false) continue;
    if (l._tileset && !l._tileset.tilesLoaded) return false;
  }
  if (window.dynamizerTime && dynamizerTime.state.loadingKey) return false;
  return true;
})()
"""

WHY_JS = r"""
(() => {
  const v = cesiumViewer, s = v.scene, out = [];
  if (!s.globe.tilesLoaded) out.push('globe');
  if (!v.dataSourceDisplay.ready) out.push('datasources');
  for (const l of webMap._layers) {
    if (l._active === false) continue;
    const n = l._name || l.name || l._url;
    if (l._tileset && !l._tileset.tilesLoaded) out.push('tiles:' + n);
  }
  if (window.dynamizerTime && dynamizerTime.state.loadingKey) out.push('ec');
  return out.join(',');
})()
"""

FRAME_JS = r"""
((o) => {
  const v = cesiumViewer, cam = v.camera, c = o.cam;
  window.__eyeFrame = o.eye === null ? null : {ground: o.eye, range: 2500};
  cam.frustum.fov = Cesium.Math.toRadians(c[6]);
  cam.lookAt(Cesium.Cartesian3.fromDegrees(c[0], c[1], c[2]),
             new Cesium.HeadingPitchRange(Cesium.Math.toRadians(c[3]), Cesium.Math.toRadians(c[4]), c[5]));
  cam.lookAtTransform(Cesium.Matrix4.IDENTITY);
  // light from above, behind and a little left of the camera
  const up = Cesium.Ellipsoid.WGS84.geodeticSurfaceNormal(cam.positionWC, new Cesium.Cartesian3());
  const d = cam.directionWC, r = cam.rightWC;
  const L = new Cesium.Cartesian3(d.x * 0.45 + r.x * 0.35 - up.x * 0.85,
                                  d.y * 0.45 + r.y * 0.35 - up.y * 0.85,
                                  d.z * 0.45 + r.z * 0.35 - up.z * 0.85);
  v.scene.light.direction = Cesium.Cartesian3.normalize(L, L);
  v.clock.currentTime = Cesium.JulianDate.fromIso8601(o.clock);
  if (window.treePhenology && treePhenology.state.classes.length) {
    treePhenology.state.lastStyle = 0; treePhenology.update(Date.parse(o.tree));
  }
  v.scene.requestRender();
  return true;
})(%ARGS%)
"""


def launch():
    profile = tempfile.mkdtemp(prefix="torino-video-chrome-")
    # cap Chrome so a runaway render cannot OOM the desktop session
    cmd = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=5G", "-p", "MemorySwapMax=0",
           "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
           "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
           f"--window-size={WIDTH},{HEIGHT}", "--hide-scrollbars", "--no-first-run",
           "--no-default-browser-check", "about:blank"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
            page = next(t for t in tabs if t["type"] == "page")
            return proc, CDP(page["webSocketDebuggerUrl"])
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("chrome did not start")


def photo_path(out: Path) -> Path:
    return Path(os.environ.get("PHOTO", out / "po_photo.jpg"))


def data_url(path: Path, size: tuple[int, int], crop_box=None) -> str:
    from PIL import Image
    im = Image.open(path).convert("RGB")
    if crop_box:
        im = im.crop(crop_box)
    im = im.resize(size, Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def open_scene(cdp: CDP, first: Frame, out: Path) -> None:
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    cdp.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT, deviceScaleFactor=1, mobile=False)
    cdp.call("Page.navigate", url=page_url(first))
    wait(cdp, "!!(window.torinoTime && torinoTime.state.ready && treePhenology.state.tileset.style && dynamizerTime.state.frames)",
         240, "the Torino add-ons never started")
    cdp.js("try { splashController.closeSplashWindow(jQuery) } catch (e) {} true")
    cdp.js(EYE_FRAME_JS)
    cdp.js(SETUP_JS.replace("%LIGHT%", os.environ.get("LIGHT", "1.25")))
    cdp.js(OVERLAY_JS.replace("%CSS%", json.dumps(OVERLAY_CSS)).replace("%TEXT%", json.dumps(COMPARE_TEXT)))
    photo = photo_path(out)
    if photo.exists():
        cdp.js("window.__film.images(%s, null); true" % json.dumps(data_url(photo, (960, 720))))
    else:
        print("no photo at", photo, "- the comparison shows the model only", flush=True)


def film_state(fr: Frame) -> dict:
    return {"caption": fr.caption, "capAlpha": round(fr.cap_alpha, 3), "chip": fr.chip,
            "chipAlpha": round(fr.chip_alpha, 3), "clock": fr.clock, "tree": fr.tree, "compare": fr.compare}


_model_shot: dict = {}


def model_snapshot(cdp: CDP, out: Path) -> None:
    """Capture the eye-level view without overlays and hand it to the side-by-side panel."""
    cdp.js("document.getElementById('film').style.visibility = 'hidden'; true")
    cdp.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    png = base64.b64decode(cdp.call("Page.captureScreenshot", format="png")["data"])
    cdp.js("document.getElementById('film').style.visibility = ''; true")
    path = out / "eye_model_1280.png"
    path.write_bytes(png)
    x, y, w, h = PHOTO_BOX
    cdp.js("window.__film.images(null, %s); true" % json.dumps(data_url(path, (592, 444), (x, y, x + w, y + h))))
    _model_shot["done"] = True


def render(cdp: CDP, fr: Frame, path: Path, out: Path, settle_timeout: float = 25.0, extra: float = 0.0) -> dict:
    t0 = time.time()
    args = {"cam": fr.cam, "clock": fr.clock, "tree": fr.tree, "eye": fr.eye}
    cdp.js(FRAME_JS.replace("%ARGS%", json.dumps(args)))
    cdp.js("window.__film.set(%s); true" % json.dumps(film_state(fr)))
    time.sleep(MIN_WAIT + extra)  # the KML tiling managers react to a view change after 100-200 ms
    ok = False
    while time.time() - t0 < settle_timeout + extra:
        if cdp.js(READY_JS):
            ok = True
            break
        time.sleep(0.08)
    # two more animation frames so add-on colours and the last tiles are on screen
    cdp.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    if fr.t >= T_ARRIVE and not _model_shot:
        model_snapshot(cdp, out)
    if fr.chip:
        cdp.js("window.__film.set(%s); true" % json.dumps(film_state(fr)))
    why = "" if ok else cdp.js(WHY_JS)
    data = cdp.call("Page.captureScreenshot", format="jpeg", quality=93)["data"]
    path.write_bytes(base64.b64decode(data))
    return {"i": fr.i, "s": round(time.time() - t0, 2), "settled": ok, "waiting_on": why,
            "cam_h": round(camera_height(fr.cam), 1)}


def ffmpeg_exe() -> str:
    if os.environ.get("FFMPEG"):
        return os.environ["FFMPEG"]
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def compare_still(out: Path) -> None:
    """A full-size photo | model figure from the eye-level frame (run after frames or stills)."""
    from PIL import Image, ImageDraw, ImageFont
    photo = Image.open(photo_path(out)).convert("RGB")
    x, y, w, h = PHOTO_BOX
    src = out / "eye_model_full.png" if (out / "eye_model_full.png").exists() else out / "eye_model_1280.png"
    model = Image.open(src).convert("RGB")
    if model.size == (WIDTH, HEIGHT):
        model = model.crop((x, y, x + w, y + h))
    W = 1008
    photo, model = photo.resize((W, W * 3 // 4), Image.LANCZOS), model.resize((W, W * 3 // 4), Image.LANCZOS)
    pad, top, foot = 24, 96, 96
    fig = Image.new("RGB", (2 * W + 3 * pad, top + W * 3 // 4 + foot), (11, 15, 20))
    fig.paste(photo, (pad, top)); fig.paste(model, (2 * pad + W, top))
    d = ImageDraw.Draw(fig)
    font = lambda s, b=False: ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if b else ""), s)
    d.text((pad, 22), COMPARE_TEXT["title"], font=font(30, True), fill=(255, 255, 255))
    d.text((pad, 62), COMPARE_TEXT["sub"], font=font(17), fill=(185, 201, 210))
    yb = top + W * 3 // 4 + 10
    d.text((pad, yb), "Photo, " + COMPARE_TEXT["photo"], font=font(17, True), fill=(79, 195, 247))
    d.text((2 * pad + W, yb), "Model, " + COMPARE_TEXT["model"], font=font(17, True), fill=(79, 195, 247))
    for k, line in enumerate(COMPARE_TEXT["notes"]):
        d.text((pad, yb + 30 + 22 * k), line, font=font(16), fill=(201, 214, 222))
    fig.save(out / "po_photo_vs_model.jpg", quality=92)
    print("wrote", out / "po_photo_vs_model.jpg")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "stills"
    out = Path(sys.argv[2] if len(sys.argv) > 2 else HERE / "build")
    out.mkdir(parents=True, exist_ok=True)
    frames = build_frames()

    if mode == "encode":
        mp4 = out / "torino_digital_twin.mp4"
        subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-framerate", str(FPS),
                        "-i", str(out / "frames" / "f%05d.jpg"),
                        "-vf", f"fade=t=in:st=0:d=0.8,fade=t=out:st={DURATION - 1.0}:d=1.0,"
                               "scale=in_range=pc:out_range=tv,format=yuv420p",   # JPEG frames are full range
                        "-c:v", "libx264", "-preset", "slow",
                        "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)], check=True)
        print("wrote", mp4, mp4.stat().st_size // 1024, "KiB")
        return
    if mode == "compare":
        compare_still(out)
        return

    if mode == "stills":
        keys = [int(round(c[0] * FPS)) for c in CAMERA]
        keys += [int(round(t * FPS)) for t in [float(x) for x in os.environ.get("EXTRA", "25 37 44 52 55 59 63").split()]]
        todo = [frames[min(k, len(frames) - 1)] for k in sorted(set(keys))]
        dest = out / "stills"
    else:
        start = int(os.environ.get("START", "0"))
        todo = frames[start:int(os.environ.get("END", len(frames)))]
        dest = out / "frames"
    dest.mkdir(parents=True, exist_ok=True)

    proc, cdp = launch()
    log = open(out / f"{mode}.log", "a")
    try:
        open_scene(cdp, todo[0], out)
        # first frame: give the whole scene, including the KML building tiles, time to stream in
        render(cdp, todo[0], dest / "warmup.jpg", out, settle_timeout=90)
        time.sleep(float(os.environ.get("PREROLL", "45")))
        arrived = False
        for fr in todo:
            name = f"t{fr.t:05.1f}.jpg" if mode == "stills" else f"f{fr.i:05d}.jpg"
            # at the eye-level view, let every near and far tile stream in before the hold
            extra = 0.0
            if fr.t >= T_ARRIVE and not arrived:
                extra, arrived = float(os.environ.get("ARRIVE_WAIT", "40")), True
            elif mode == "stills" and fr.eye is not None:
                extra = 20.0
            info = render(cdp, fr, dest / name, out, settle_timeout=60 if mode == "stills" else 12, extra=extra)
            info["t"] = round(fr.t, 2)
            log.write(json.dumps(info) + "\n")
            log.flush()
            if mode == "stills" or fr.i % 25 == 0:
                print(info, flush=True)
    finally:
        log.close()
        proc.terminate()
        subprocess.run(["pkill", "-f", f"remote-debugging-port={PORT}"], check=False)


if __name__ == "__main__":
    main()
