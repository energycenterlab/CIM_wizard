"""Headless check of the seasonal tree viewer (real 3DCityDB client, SwiftShader WebGL).

    python cim-database/dynamizer/trees/viewer/test_headless.py [out_dir]

Opens /data/tree-time/index.html with the instanced tree layer near Parco del Valentino (33 of the
36 colour classes within 400 m), then for several dates (one in another year, to check the yearly
cycle): moves the clock, checks that every loaded tree feature has the colour of its class given by
the gateway (GET /dynamizer/appearance?at=...), and saves a screenshot. Also picks a tree and checks
its properties, as a click in the client would.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "viewer"))
from test_headless import CDP, wait  # noqa: E402  (the Energy Center viewer test)

import subprocess  # noqa: E402
import tempfile  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
BASE = "http://130.192.238.11:28000/data/tree-time/index.html"
GW = "http://130.192.238.11:8012/api/v1"
LINEAGE = "dyn_tree_phenology_torino"
LAYER = ("u=http%3A%2F%2F130.192.238.11%3A28000%2Fdata%2Ftorino_trees_3dtiles%2Ftileset.json&n=torino_trees_3dtiles"
         "&ld=Cesium%203D%20Tiles&lp=false&lc=true&gv=2.0&a=true&tdu=&ds=Embedded&tt=Horizontal&gc=&il=0"
         "&al=1.7976931348623157e%2B308&ac=200&av=200&msse=16")
CAMERA = "la=45.0462&lo=7.6826&h=420&hd=35&p=-28&r=0"
DATES = ["2025-04-12T11:00:00Z", "2025-07-15T11:00:00Z", "2025-10-28T11:00:00Z",
         "2025-11-12T11:00:00Z", "2027-01-20T11:00:00Z"]


def url(day: str) -> str:
    return f"{BASE}?title=Tree_time&t=trees&s=0&ts=0&{CAMERA}&l_0={urllib.parse.quote(LAYER, safe='')}&dayTime={day}"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="treetime-chrome-")
    chrome = subprocess.Popen([
        "google-chrome", "--headless=new", "--remote-debugging-port=9334", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1400,900", "--no-first-run", "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report = {}
    try:
        for _ in range(150):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        cdp = CDP(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", url=url(DATES[0]))
        wait(cdp, "!!(window.treePhenology && treePhenology.state.classes.length && treePhenology.state.tileset.style)",
             120, "add-on never styled the layer")
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        wait(cdp, "treePhenology.state.tileset.tilesLoaded", 180, "tiles never finished loading")
        time.sleep(3)

        def loaded_features():
            return cdp.js("""(() => { const out = []; const ts = treePhenology.state.tileset;
                (function walk(t) { const c = t.content;
                  if (c && c.featuresLength) for (let i = 0; i < c.featuresLength; i++) {
                    const f = c.getFeature(i), col = f.color;
                    out.push([f.getProperty('crown_colour_class'), '#' + [col.red, col.green, col.blue]
                      .map(v => ('0' + Math.round(v * 255).toString(16)).slice(-2)).join('')]); }
                  (t.children || []).forEach(walk); })(ts.root);
                return out; })()""")

        for day in DATES:
            cdp.js(f"cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('{day}'); true")
            time.sleep(1.5)
            wait(cdp, "treePhenology.state.tileset.tilesLoaded", 120, "tiles not loaded")
            time.sleep(2.5)
            feats = loaded_features()
            expected = json.load(urllib.request.urlopen(
                f"{GW}/dynamizer/appearance?lineage={LINEAGE}&at={urllib.parse.quote(day)}"))
            exp = {d["attributes"]["colourClass"]: d["valueAt"]["hex"] for d in expected["dynamizers"]}
            bad = [(c, got, exp.get(c)) for c, got in feats
                   if exp.get(c) is None or max(abs(int(got[i:i + 2], 16) - int(exp[c][i:i + 2], 16)) for i in (1, 3, 5)) > 2]
            classes = sorted({c for c, _ in feats})
            panel = cdp.js("document.querySelector('#tree-phenology-panel').innerText")
            name = f"trees_{day[:10]}.png"
            cdp.shot(OUT / name)
            report[day] = {"features": len(feats), "classes_in_view": len(classes), "wrong_colour": len(bad),
                           "examples": bad[:3], "panel_date": panel.splitlines()[1], "screenshot": name}
            print(day, report[day], flush=True)

        pick = cdp.js("""(() => { const s = cesiumViewer.scene, w = s.canvas.clientWidth, h = s.canvas.clientHeight;
            for (let y = 0.35; y < 0.9; y += 0.05) for (let x = 0.2; x < 0.8; x += 0.05) {
              const p = s.pick(new Cesium.Cartesian2(w * x, h * y));
              if (p instanceof Cesium.Cesium3DTileFeature) {
                const o = {}; p.getPropertyIds().forEach(k => o[k] = p.getProperty(k)); return o; } }
            return null; })()""")
        report["picked_tree"] = pick
        print("picked", json.dumps(pick, ensure_ascii=False))
        failures = [d for d in DATES if report[d]["wrong_colour"] or not report[d]["features"]]
        print("RESULT", "FAIL " + str(failures) if failures or not pick else "OK")
        (OUT / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
