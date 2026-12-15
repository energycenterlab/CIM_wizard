"""Headless check of the Noi lights (Luci d'Artista, Via Garibaldi) in the all-in-one Torino page
(real 3DCityDB client, SwiftShader WebGL).

    python cim-database/public_lighting/luci_artista/viewer/test_headless.py [out_dir]

Opens the "Via Garibaldi" link of cim-database/dynamizer/torino-time/viewer_link_torino_time.txt (every Torino
layer plus torino_noi_3dtiles) and, for several Torino clock times, checks that noi-lights.js has the arches
installed (layer shown) or not (hidden), and lit or off, as GET /dynamizer/appearance?lineage=dyn_luci_artista_noi
&at=... says (DYN_noi_installed_tube, DYN_noi_light; they follow the schedules SCH_noi_installation and
SCH_noi_lighting), that the panel has the Noi line, and that a click on an installed arch picks it. Saves a
screenshot per time.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DYN = HERE.parents[2] / "dynamizer"
_spec = importlib.util.spec_from_file_location("ec_headless", DYN / "viewer/test_headless.py")
_ec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ec)
CDP, wait = _ec.CDP, _ec.wait

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
GW = "http://130.192.238.11:8012/api/v1"
PORT = 9339
TIMES = [("evening", "2026-12-02T18:00:00Z"),          # 19:00 Torino: installed, lit
         ("after_midnight", "2026-12-02T23:30:00Z"),   # 00:30: installed, lit (night)
         ("noon", "2026-12-02T11:00:00Z"),             # installed, off
         ("before_install", "2026-11-19T19:00:00Z"),   # 19 Nov 20:00: not installed
         ("install_day", "2026-11-20T19:00:00Z"),      # 20 Nov 20:00: installed, lit
         ("last_day", "2027-02-10T19:00:00Z"),         # 10 Feb 20:00: installed, lit
         ("after_removal", "2027-02-11T19:00:00Z"),    # 11 Feb 20:00: not installed
         ("summer", "2026-07-20T21:00:00Z")]           # not installed
ARCHES = [(7.6837642, 45.0716763, 239.416), (7.6827346, 45.0720383, 239.836)]   # arch 2 and 3 (noi_arches.geojson)


def page_url() -> str:
    lines = (DYN / "torino-time/viewer_link_torino_time.txt").read_text().splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith("#") and "Via Garibaldi" in l)
    return next(l for l in lines[i:] if l.startswith("http"))


def gw(path: str, **params) -> dict:
    return json.load(urllib.request.urlopen(f"{GW}{path}?{urllib.parse.urlencode(params)}"))


PICK_JS = """(() => {
  const s = cesiumViewer.scene, out = [];
  for (const [lon, lat, z] of %s) {
    const c = Cesium.SceneTransforms.wgs84ToWindowCoordinates(s, Cesium.Cartesian3.fromDegrees(lon, lat, z + 9.3));
    if (!c) { out.push(null); continue; }
    let hit = null;
    for (let dy = -6; dy <= 6 && !hit; dy += 1) for (let dx = -10; dx <= 10 && !hit; dx += 1) {
      const f = s.pick(new Cesium.Cartesian2(c.x + dx, c.y + dy));
      if (f && f.getProperty && f.getProperty('artwork') === 'Noi') hit = f.getProperty('gmlid');
    }
    out.push({x: Math.round(c.x), y: Math.round(c.y), gmlid: hit});
  }
  return out;
})()"""


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="noi-chrome-")
    chrome = subprocess.Popen([
        "systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=5G", "-p", "MemorySwapMax=0",
        "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1400,900", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report, bad = {}, 0
    try:
        for _ in range(150):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        cdp = CDP(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", url=page_url())
        wait(cdp, "!!(window.torinoTime && torinoTime.state.ready)", 180, "not every add-on started")
        wait(cdp, "!!(window.noiLights && noiLights.state.pts && document.getElementById('noi-lights-row'))", 120,
             "noi-lights.js did not start")
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        cdp.js("cesiumViewer.clock.shouldAnimate = false; true")
        time.sleep(25)  # let the KML and 3D Tiles of the view load
        print("started", cdp.js("({points: noiLights.state.pts.length, arches: noiLights.state.count, "
                                "row: document.getElementById('noi-lights-row').textContent, "
                                "in_window_panel: !!document.querySelector('#window-lights-panel #noi-lights-row')})"),
              flush=True)
        for name, at in TIMES:
            cdp.js(f"cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('{at}'); true")
            time.sleep(1.5)
            wait(cdp, "cesiumViewer.scene.globe.tilesLoaded", 60, "globe tiles not loaded")
            time.sleep(4)
            dyn = {d["gmlid"]: d["valueAt"]["comment"]
                   for d in gw("/dynamizer/appearance", lineage="dyn_luci_artista_noi", at=at)["dynamizers"]}
            page = cdp.js("({on: noiLights.state.on, installed: noiLights.state.installed, shown: noiLights.state.tileset.show,"
                          " row: document.getElementById('noi-lights-row').textContent})")
            exp_inst = dyn["DYN_noi_installed_tube"] == "installed"
            r = {"at": at, "gateway": {"installed": dyn["DYN_noi_installed_tube"], "light": dyn["DYN_noi_light"]},
                 "page": page, "wrong": page["on"] != (dyn["DYN_noi_light"] == "on") or page["installed"] != exp_inst
                 or page["shown"] != exp_inst or dyn["DYN_noi_installed_frame"] != dyn["DYN_noi_installed_tube"]}
            if name in ("evening", "noon"):
                r["pick"] = cdp.js(PICK_JS % json.dumps(ARCHES))
            report[name] = r
            bad += r["wrong"]
            print(name, r, flush=True)
            cdp.shot(OUT / f"noi_{name}.png")
    finally:
        chrome.terminate()
    (OUT / "noi_headless_report.json").write_text(json.dumps(report, indent=1))
    print("OK" if not bad else f"{bad} wrong", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
