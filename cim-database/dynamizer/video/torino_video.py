"""Render a short fly-over video of the Torino digital twin from the live 3DCityDB web client.

    python cim-database/dynamizer/video/torino_video.py stills  <out_dir>   # one frame per keyframe
    python cim-database/dynamizer/video/torino_video.py frames  <out_dir>   # every frame (JPEG)
    python cim-database/dynamizer/video/torino_video.py encode  <out_dir>   # frames -> MP4 (H.264)

The page is the deployed tree-time client (:28000/data/tree-time/, all Torino layers, with the
seasonal tree add-on); the Energy Center add-on (/data/ec-time/dynamizer-time.js) is injected
into it. Frames are rendered deterministically in headless Chrome (SwiftShader WebGL): for each
frame the camera and the Cesium clock are set, the script waits until every layer has loaded its
tiles and both add-ons have applied their colours, then takes a screenshot. Nothing on the server
changes.

Needs: google-chrome, websocket-client, scipy, and an ffmpeg binary (FFMPEG env var, or the
imageio-ffmpeg package on PYTHONPATH).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "viewer"))
from test_headless import CDP, wait  # noqa: E402

FPS = 25
WIDTH, HEIGHT = 1280, 720
PORT = 9335
MIN_WAIT = float(os.environ.get("MIN_WAIT", "0.6"))
LINK_FILE = HERE.parent / "trees" / "viewer" / "viewer_link_tree_time.txt"
EC_SCRIPT = "/data/ec-time/dynamizer-time.js"


# ---------------------------------------------------------------------------------------------
# Storyboard. Camera keyframes orbit a target: (t [s], lon, lat, alt [m], heading, pitch [deg],
# range [m]). Every channel is interpolated with PCHIP (smooth, no overshoot); range in log.
# ---------------------------------------------------------------------------------------------
CAMERA = [
    # establishing: almost top-down over the centre, turning and tilting towards the horizon
    (0.0,   7.6800, 45.0665, 240, 10,  -50, 2000),
    (6.0,   7.6835, 45.0685, 245, 40,  -40, 1600),
    # Piazza Castello and the Mole
    (10.0,  7.6870, 45.0700, 260, 70,  -27, 1100),
    (14.0,  7.6915, 45.0695, 290, 105, -18, 620),
    # south along the Po to Parco del Valentino; slow orbit while the trees run through a year
    (18.5,  7.6880, 45.0580, 245, 165, -30, 900),
    (23.0,  7.6862, 45.0535, 240, 210, -28, 620),
    (31.0,  7.6855, 45.0530, 240, 285, -27, 600),
    # west across the city to the Energy Center (Politecnico); orbit while a July day runs
    (35.0,  7.6700, 45.0620, 260, 260, -42, 1400),
    (39.0,  7.6566, 45.0675, 255, 215, -33, 185),
    (50.0,  7.6564, 45.0675, 255, 140, -31, 170),
    # pull out over the city
    (56.0,  7.6660, 45.0680, 250, 95,  -52, 2300),
]
DURATION = 56.0

# Cesium clock (drives the Energy Center zones): (t0, t1, iso0, iso1) linear pieces, held between.
# It stays inside the EnergyPlus run (2025), so the zone add-on loads a single week of frames.
CLOCK = [
    (0.0,  39.0, "2025-07-20T23:00:00Z", "2025-07-20T23:00:00Z"),
    (39.0, 50.0, "2025-07-20T23:00:00Z", "2025-07-21T23:00:00Z"),   # 21 July 00:00 -> 24:00 UTC+1
    (50.0, 56.0, "2025-07-21T23:00:00Z", "2025-07-21T23:00:00Z"),
]
# Tree time (drives the crown colours, yearly cycle): one full year from June back to July, so
# the trees are in summer colours again when the zones scene starts.
TREE_CLOCK = [
    (0.0,  17.0, "2025-06-14T11:00:00Z", "2025-06-14T11:00:00Z"),
    (17.0, 20.0, "2025-06-14T11:00:00Z", "2025-09-20T11:00:00Z"),
    (20.0, 26.0, "2025-09-20T11:00:00Z", "2025-12-10T11:00:00Z"),   # autumn colours, slower
    (26.0, 28.0, "2025-12-10T11:00:00Z", "2026-03-10T11:00:00Z"),   # bare
    (28.0, 31.5, "2026-03-10T11:00:00Z", "2026-05-25T11:00:00Z"),   # blossom and leaf-out
    (31.5, 33.0, "2026-05-25T11:00:00Z", "2026-07-20T11:00:00Z"),
]

# Captions: (t_in, t_out, heading, detail). Fade 0.6 s.
CAPTIONS = [
    (0.6, 8.5, "Torino digital twin",
     "3DCityDB 4.4 · CityGML 2.0 · Energy ADE 3.0 · Dynamizer ADE"),
    (9.0, 16.0, "Buildings, windows, roads and landmarks",
     "LoD2 city model + 3D Tiles landmarks: Piazza Castello, Mole Antonelliana"),
    (17.0, 33.0, "104,969 street trees through the year",
     "36 crown colour classes · one Dynamizer each (TimeseriesML keyframes)"),
    (37.0, 50.5, "Energy Center: 41 thermal zones, 21 July 2025",
     "Zone air temperature (EnergyPlus) · zone → Dynamizer → SensorConnection → cim_ts"),
    (51.5, 56.0, "One database, static and dynamic",
     "3DCityDB 4.4.2 on PostgreSQL · gateway :8012 · TUM 3DCityDB web client"),
]
TREE_CHIP = (17.0, 33.5)       # date + season chip with tree swatches
EC_CHIP = (37.0, 50.5)         # time chip with temperature legend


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


def build_frames() -> list[Frame]:
    k = np.array(CAMERA, dtype=float)
    ts = k[:, 0]
    chans = [k[:, 1], k[:, 2], k[:, 3], np.unwrap(np.radians(k[:, 4])), k[:, 5], np.log(k[:, 6])]
    interps = [PchipInterpolator(ts, c) for c in chans]
    frames = []
    n = int(round(DURATION * FPS))
    for i in range(n):
        t = i / FPS
        lon, lat, alt, hd, pitch, lr = (float(f(t)) for f in interps)
        cam = (lon, lat, alt, float(np.degrees(hd)) % 360, pitch, float(np.exp(lr)))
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
        frames.append(Frame(i, t, cam, clock_at(t), clock_at(t, TREE_CLOCK), cap, ca, chip, cha))
    return frames


# ---------------------------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------------------------
def page_url(first: Frame) -> str:
    link = next(l.strip() for l in LINK_FILE.read_text().splitlines() if l.startswith("http"))
    base, query = link.split("?", 1)
    params = [p for p in query.split("&") if not p.startswith(("la=", "lo=", "h=", "hd=", "p=", "r=", "dayTime="))]
    params += ["la=45.06", "lo=7.68", "h=3000", "hd=30", "p=-35", "r=0", "dyn_min=25", "dyn_max=29", f"dayTime={first.clock}"]
    return base + "?" + "&".join(params)


OVERLAY_CSS = """
#uiMenu, .cesium-viewer-toolbar, .cesium-viewer-animationContainer, .cesium-viewer-timelineContainer,
.cesium-viewer-fullscreenContainer, #loadingIndicator, .navigation-controls, .compass, .distance-legend,
#tree-phenology-panel, #dynamizer-time-panel, [id^=citydb_][id$=Inspector], .cesium-infoBox,
.cesium-selection-wrapper, [id*=plash] { display: none !important; }
.cesium-credit-textContainer, .cesium-credit-expand-link { display: none !important; }
.cesium-viewer-bottom { bottom: 4px !important; left: auto !important; right: 8px !important; opacity: .55; transform: scale(.8); transform-origin: right bottom; }
#film { position: fixed; inset: 0; pointer-events: none; z-index: 10000; font-family: 'Inter', 'Helvetica Neue', Arial, sans-serif; color: #fff; }
#film .cap { position: absolute; left: 48px; bottom: 54px; max-width: 760px; padding: 14px 20px 14px 18px;
  background: linear-gradient(90deg, rgba(10,14,20,.78), rgba(10,14,20,.45)); border-left: 4px solid #4fc3f7; border-radius: 3px; }
#film .cap h1 { margin: 0 0 4px; font-size: 30px; font-weight: 700; letter-spacing: .2px; text-shadow: 0 1px 3px #0009; }
#film .cap p { margin: 0; font-size: 16px; color: #d7e3ea; }
#film .brand { position: absolute; left: 48px; top: 30px; padding: 6px 12px; font-size: 13px; letter-spacing: 3px; text-transform: uppercase;
  color: #e8f4fa; background: rgba(10,14,20,.6); border-radius: 3px; }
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
"""

OVERLAY_JS = r"""
(() => {
  const st = document.createElement('style'); st.textContent = %CSS%; document.head.appendChild(st);
  const f = document.createElement('div'); f.id = 'film';
  f.innerHTML = '<div class="brand"><b>CIM</b> · Torino · 3DCityDB</div>' +
    '<div class="cap"><h1></h1><p></p></div><div class="chip"><div class="when"></div><div class="sub"></div><div class="extra"></div></div>';
  document.body.appendChild(f);
  const cap = f.querySelector('.cap'), chip = f.querySelector('.chip');
  const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const MONTHS_LONG = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  const SEASON = ['winter','winter','spring','spring','spring','summer','summer','summer','autumn','autumn','autumn','winter'];
  const SHOW = [['plane','Plane tree'],['linden','Lime / linden'],['maple_yellow','Maple'],['horse_chestnut','Horse chestnut'],
                ['red_maple','Red maple'],['cherry_blossom','Ornamental cherry'],['ginkgo','Ginkgo'],['pine','Pine']];
  const PAL = ['#313695','#4575b4','#74add1','#abd9e9','#fee090','#fdae61','#f46d43','#d73027','#a50026'];
  function local(ms) { return new Date(ms + 3600e3); }   // UTC+1, as both add-ons
  window.__film = {
    set(o) {
      cap.style.opacity = o.capAlpha; chip.style.opacity = o.chipAlpha;
      if (o.caption) { cap.querySelector('h1').textContent = o.caption[0]; cap.querySelector('p').textContent = o.caption[1]; }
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

SETUP_JS = r"""
(() => {
  const v = cesiumViewer, s = v.scene;
  v.clock.shouldAnimate = false;
  // the tree add-on follows the Cesium clock; here the trees get their own time (TREE_CLOCK),
  // so remove its onTick listener and call treePhenology.update() per frame instead
  const ev = v.clock.onTick;
  for (let i = ev._listeners.length - 1; i >= 0; i--)
    if (/lastMs/.test(String(ev._listeners[i])) && /3600e3/.test(String(ev._listeners[i])))
      ev.removeEventListener(ev._listeners[i], ev._scopes[i]);
  s.postProcessStages.fxaa.enabled = true;
  v.entities.values.forEach(e => { if (e.rectangle) e.show = false; });   // blue layer extents
  // no specular sky light on the zones (it washes their colours out to pastels); full diffuse sky
  // light, so the faces turned away from the light keep their colour
  if (window.dynamizerTime && dynamizerTime.state.tileset)
    dynamizerTime.state.tileset.imageBasedLighting.imageBasedLightingFactor = new Cesium.Cartesian2(1.0, 0.0);
  // a light that follows the camera (set per frame), so the clock, which drives the colours, never
  // darkens the scene at night and the faces in view are always lit
  s.light = new Cesium.DirectionalLight({direction: new Cesium.Cartesian3(0, 0, -1), intensity: 2.0});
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
    if (l._citydbKmlTilingManager && l._citydbKmlTilingManager.isDataStreaming()) out.push('kml:' + n);
  }
  if (window.dynamizerTime && dynamizerTime.state.loadingKey) out.push('ec');
  return out.join(',');
})()
"""

FRAME_JS = r"""
((o) => {
  const v = cesiumViewer, cam = v.camera, c = o.cam;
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
  const jd = Cesium.JulianDate.fromIso8601(o.clock);
  v.clock.currentTime = jd;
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


def open_scene(cdp: CDP, first: Frame) -> None:
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    cdp.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT, deviceScaleFactor=1, mobile=False)
    cdp.call("Page.navigate", url=page_url(first))
    wait(cdp, "!!(window.treePhenology && treePhenology.state.classes.length && treePhenology.state.tileset.style)",
         180, "tree add-on never styled its layer")
    cdp.js(f"(() => {{ const s = document.createElement('script'); s.src = '{EC_SCRIPT}'; document.body.appendChild(s); return true; }})()")
    wait(cdp, "!!(window.dynamizerTime && dynamizerTime.state.frames && dynamizerTime.state.options.length)",
         120, "Energy Center add-on never loaded frames")
    cdp.js("try { splashController.closeSplashWindow(jQuery) } catch (e) {} true")
    cdp.js(SETUP_JS)
    cdp.js(OVERLAY_JS.replace("%CSS%", json.dumps(OVERLAY_CSS)))


def render(cdp: CDP, fr: Frame, path: Path, settle_timeout: float = 25.0) -> dict:
    t0 = time.time()
    args = {"cam": fr.cam, "clock": fr.clock, "tree": fr.tree}
    cdp.js(FRAME_JS.replace("%ARGS%", json.dumps(args)))
    cdp.js("window.__film.set(%s); true" % json.dumps({
        "caption": fr.caption, "capAlpha": round(fr.cap_alpha, 3), "chip": fr.chip,
        "chipAlpha": round(fr.chip_alpha, 3), "clock": fr.clock, "tree": fr.tree}))
    time.sleep(MIN_WAIT)  # the KML tiling managers react to a view change after 100-200 ms
    ok = False
    while time.time() - t0 < settle_timeout:
        if cdp.js(READY_JS):
            ok = True
            break
        time.sleep(0.08)
    # two more animation frames so add-on colours and the last tiles are on screen
    cdp.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    if fr.chip:
        cdp.js("window.__film.set(%s); true" % json.dumps({
            "caption": fr.caption, "capAlpha": round(fr.cap_alpha, 3), "chip": fr.chip,
            "chipAlpha": round(fr.chip_alpha, 3), "clock": fr.clock, "tree": fr.tree}))
    why = "" if ok else cdp.js(WHY_JS)
    data = cdp.call("Page.captureScreenshot", format="jpeg", quality=93)["data"]
    path.write_bytes(base64.b64decode(data))
    return {"i": fr.i, "s": round(time.time() - t0, 2), "settled": ok, "waiting_on": why}


def ffmpeg_exe() -> str:
    if os.environ.get("FFMPEG"):
        return os.environ["FFMPEG"]
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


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

    if mode == "stills":
        keys = [int(round(c[0] * FPS)) for c in CAMERA] + [int(round(t * FPS)) for t in (22.0, 25.0, 27.0, 29.5, 44.0)]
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
        open_scene(cdp, todo[0])
        # first frame: give the whole scene, including the KML building tiles, time to stream in
        render(cdp, todo[0], dest / "warmup.jpg", settle_timeout=90)
        time.sleep(float(os.environ.get("PREROLL", "45")))
        for fr in todo:
            name = f"t{fr.t:05.1f}.jpg" if mode == "stills" else f"f{fr.i:05d}.jpg"
            info = render(cdp, fr, dest / name, settle_timeout=60 if mode == "stills" else 12)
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
