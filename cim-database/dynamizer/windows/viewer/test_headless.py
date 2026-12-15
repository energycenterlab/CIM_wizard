"""Headless check of the window-lights viewer (real 3DCityDB client, SwiftShader WebGL).

    python cim-database/dynamizer/windows/viewer/test_headless.py [out_dir]

Opens /data/window-time/index.html with every Torino layer over the centre, then for several Torino
clock times (day, evening, late evening, night, a Sunday evening): moves the clock, checks that the
state of every light class in the page is the one the gateway gives for that time
(GET /dynamizer/appearance?at=...), that the window models carry their class shader, and saves a
screenshot.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "viewer"))
from test_headless import CDP, wait  # noqa: E402  (the Energy Center viewer test)

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
GW = "http://130.192.238.11:8012/api/v1"
LINEAGE = "dyn_window_lights_torino"
PORT = 9336
CAMERA = {"la": "45.0595", "lo": "7.6905", "h": "190", "hd": "345", "p": "-22", "r": "0"}  # Piazza Vittorio, from the south
TIMES = [("noon", "2026-11-30T11:00:00Z"), ("evening", "2026-11-30T17:30:00Z"),
         ("late_evening", "2026-11-30T21:30:00Z"), ("night", "2026-12-01T01:00:00Z"),
         ("sunday_evening", "2026-12-06T18:00:00Z")]


def page_url(at: str | None, camera: dict | None = None) -> str:
    global CAMERA
    if camera:
        CAMERA = {**CAMERA, **camera}
    link = next(l for l in (HERE.parents[1] / "trees/viewer/viewer_link_tree_time.txt").read_text().splitlines()
                if l.startswith("http"))
    base, query = link.split("?", 1)
    params = urllib.parse.parse_qsl(query, keep_blank_values=True)
    # the street-lamp layer (cim-database/public_lighting), configured like the tree 3D Tiles layer
    trees = next(v for k, v in params if k.startswith("l_") and "torino_trees_3dtiles" in v)
    lamps = trees.replace("torino_trees_3dtiles", "torino_street_lamps_3dtiles")
    n = max(int(k[2:]) for k, _ in params if k.startswith("l_")) + 1
    params = [(k, CAMERA.get(k, v)) for k, v in params] + [(f"l_{n}", lamps)]
    if at:
        params.append(("dayTime", at))
    return base.replace("/tree-time/", "/window-time/") + "?" + urllib.parse.urlencode(params, safe="")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="windowtime-chrome-")
    chrome = subprocess.Popen([
        "systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=5G", "-p", "MemorySwapMax=0",
        "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1400,900", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report = {}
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
        cdp.call("Page.navigate", url=page_url(TIMES[0][1]))
        wait(cdp, "!!(window.windowLights && windowLights.state.classes.length && document.querySelector('#window-lights-panel'))",
             150, "add-on never started")
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        cdp.js("cesiumViewer.clock.shouldAnimate = false; true")
        time.sleep(25)  # let the KML tiles of the view load

        def shaded():
            return cdp.js("""(() => { const lid = windowLights.state.layer.layerId, dss = cesiumViewer.dataSources;
                let models = 0, withShader = 0, other = 0;
                for (let i = 0; i < dss.length; i++) { const ds = dss.get(i);
                  ds.entities.values.forEach(e => { if (!e.model) return;
                    if (ds._layerId === lid) { models++; if (e.model.customShader) withShader++; }
                    else if (e.model.imageBasedLightingFactor) other++; }); }
                return {windowModels: models, withShader: withShader, otherModelsDimmable: other}; })()""")

        for name, at in TIMES:
            cdp.js(f"cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('{at}'); true")
            time.sleep(1.0)
            wait(cdp, "cesiumViewer.scene.globe.tilesLoaded", 60, "globe tiles not loaded")
            time.sleep(6)
            got = cdp.js("Object.fromEntries([...windowLights.state.current].map(([k, p]) => [k, p.state]))")
            expected = json.load(urllib.request.urlopen(
                f"{GW}/dynamizer/appearance?lineage={LINEAGE}&at={urllib.parse.quote(at)}"))
            exp = {d["attributes"]["colourClass"]: d["valueAt"]["comment"] for d in expected["dynamizers"]}
            wrong = {c: (got.get(c), s) for c, s in exp.items() if got.get(c) != s}
            panel = cdp.js("document.querySelector('#window-lights-panel').innerText").splitlines()
            shot = f"windows_{name}.png"
            cdp.shot(OUT / shot)
            report[name] = {"at": at, "states": exp, "wrong": wrong, "models": shaded(),
                            "panel": [panel[1]] + [l for l in panel if "%" in l or l.endswith("daylight")],
                            "night": cdp.js("windowLights.state.night"), "screenshot": shot}
            print(name, json.dumps(report[name], ensure_ascii=False), flush=True)
        bad = [n for n, r in report.items() if r["wrong"] or not r["models"]["withShader"]
               or r["models"]["withShader"] < 0.95 * r["models"]["windowModels"]]
        print("RESULT", "FAIL " + str(bad) if bad else "OK")
        (OUT / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
