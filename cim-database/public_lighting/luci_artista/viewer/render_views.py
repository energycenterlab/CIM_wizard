"""Render views of Noi in the real 3DCityDB client (headless Chrome, SwiftShader) for checking and for comparison
with a photo of the street.

    python cim-database/public_lighting/luci_artista/viewer/render_views.py <out_dir> [--at 2026-12-02T18:00:00Z]

Opens the "Via Garibaldi" link of cim-database/dynamizer/torino-time/viewer_link_torino_time.txt and saves:
  noi_eye_level.png   eye level in the street, looking along it towards Piazza Statuto and up, with the field of
                      view of an iPhone at 2x (38 degrees across 4:3), as the photo the model was drawn from.
                      The client loads no KML tiles near a camera at street level, so the page gets the view-wedge
                      tiling patch of cim-database/dynamizer/video/torino_video.py (EYE_FRAME_JS), only here.
                      --night-sky hides the (daytime) sky atmosphere for that view, as at night.
  noi_link_<k>.png    the cameras in CAMERAS (candidates for the link; no patch, as a visitor sees it).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DYN = HERE.parents[2] / "dynamizer"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_ec = _load("ec_headless", DYN / "viewer/test_headless.py")
CDP, wait = _ec.CDP, _ec.wait
_video = (DYN / "video/torino_video.py").read_text()   # only its EYE_FRAME_JS string (no import: heavy, dataclasses)
EYE_FRAME_JS = _video.split('EYE_FRAME_JS = r"""', 1)[1].split('"""', 1)[0]
_t = _load("noi_headless", HERE / "test_headless.py")
PORT = 9341
GROUND = 239.7   # street surface at the eye-level camera (between arches 2 and 3)
EYE = {"lon": 7.6830538, "lat": 45.0719261, "h": GROUND + 1.6, "heading": 297.4, "pitch": 12.0, "fov": 37.9}
CAMERAS = [  # lon, lat, height, heading, pitch
    (7.68455, 45.07138, 239 + 50, 296.4, -24.0),    # the Via Garibaldi link's camera (lower or flatter: no KML near)
]


def set_view(cdp, lon, lat, h, heading, pitch, fov=None):
    cdp.js(f"""(() => {{ const c = cesiumViewer.camera;
        {'c.frustum.fov = Cesium.Math.toRadians(%s);' % fov if fov else ''}
        c.setView({{destination: Cesium.Cartesian3.fromDegrees({lon}, {lat}, {h}),
                   orientation: {{heading: Cesium.Math.toRadians({heading}), pitch: Cesium.Math.toRadians({pitch}), roll: 0}}}});
        return true; }})()""")


def settle(cdp, seconds: float):
    cdp.js("cesiumViewer.camera.moveEnd.raiseEvent(); true")   # let the KML tiling manager pick its tiles
    time.sleep(seconds)
    wait(cdp, "cesiumViewer.scene.globe.tilesLoaded", 90, "globe tiles not loaded")
    time.sleep(3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--at", default="2026-12-02T18:00:00Z")
    ap.add_argument("--eye-only", action="store_true")
    ap.add_argument("--night-sky", action="store_true", help="eye-level view: no sky atmosphere (stars), as at night")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="noi-views-")
    chrome = subprocess.Popen([
        "systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=5G", "-p", "MemorySwapMax=0",
        "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1344,1008", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")) if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        cdp = CDP(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", url=_t.page_url().replace("dayTime=", "x_dayTime=") + f"&dayTime={a.at}")
        wait(cdp, "!!(window.torinoTime && torinoTime.state.ready && window.noiLights && noiLights.state.pts)", 180)
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        cdp.js("cesiumViewer.clock.shouldAnimate = false; true")
        cdp.js(f"cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('{a.at}'); true")
        time.sleep(20)
        if not a.eye_only:
            for k, (lon, lat, h, hd, p) in enumerate(CAMERAS):
                set_view(cdp, lon, lat, h, hd, p)
                settle(cdp, 25)
                cdp.shot(a.out / f"noi_link_{k}.png")
                print("link camera", k, (lon, lat, h, hd, p), flush=True)
        cdp.js("window.__eyeFrame = {ground: %s, range: 1500}; true" % GROUND)
        cdp.js(EYE_FRAME_JS)
        cdp.js("document.querySelectorAll('[id$=\"-panel\"]').forEach(p => p.style.display = 'none'); true")
        if a.night_sky:
            cdp.js("cesiumViewer.scene.skyAtmosphere.show = false; true")
        set_view(cdp, EYE["lon"], EYE["lat"], EYE["h"], EYE["heading"], EYE["pitch"], EYE["fov"])
        settle(cdp, 40)
        cdp.shot(a.out / "noi_eye_level.png")
        print("eye level", EYE, "noi on:", cdp.js("noiLights.state.on"), flush=True)
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
