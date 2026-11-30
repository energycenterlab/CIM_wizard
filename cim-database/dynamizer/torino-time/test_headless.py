"""Headless check of the all-in-one Torino time page (real 3DCityDB client, SwiftShader WebGL).

    python cim-database/dynamizer/torino-time/test_headless.py [out_dir]

Opens /data/torino-time/index.html with every Torino layer (trees, windows, street lamps, Energy Center)
over the Energy Center. For several Torino clock times it moves the clock and checks each add-on
against citydb_gateway:
- trees: the crown colour of every class (GET /dynamizer/appearance?lineage=dyn_tree_phenology_torino);
- windows: the state of every light class (lineage dyn_window_lights_torino);
- street lamps: lit or off (lineage dyn_street_lamps_torino);
- Energy Center: the 2025 run day has the clock's weekday and time of day, at most 3 days from the
  same date, and the zone values in the page equal GET /dynamizer/frames at that time; the zones are
  coloured.
It also checks that the panels do not overlap, and saves a screenshot per time.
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("ec_headless", HERE.parent / "viewer/test_headless.py")
_ec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ec)
CDP, wait = _ec.CDP, _ec.wait

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
GW = "http://130.192.238.11:8012/api/v1"
EC_BUILDING = "bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6"
PORT = 9337
CAMERA = {"la": "45.0668", "lo": "7.6527", "h": "411", "hd": "75", "p": "-28", "r": "0"}  # Energy Center from the west, trees behind
TIMES = [("noon", "2026-11-30T11:00:00Z"), ("evening", "2026-11-30T17:30:00Z"),
         ("night", "2026-12-01T01:00:00Z"), ("spring_morning", "2026-04-15T08:00:00Z"),
         ("summer_evening", "2026-07-20T19:45:00Z"), ("new_year", "2026-12-31T22:30:00Z")]


def page_url(at: str | None, camera: dict | None = None) -> str:
    """The window-time link (every Torino layer, street lamps included) on the torino-time page."""
    cam = {**CAMERA, **(camera or {})}
    link = next(l for l in (HERE.parent / "windows/viewer/viewer_link_window_time.txt").read_text().splitlines()
                if l.startswith("http"))
    base, query = link.split("?", 1)
    params = [(k, cam.get(k, v)) for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True) if k != "dayTime"]
    if at:
        params.append(("dayTime", at))
    return base.replace("/window-time/", "/torino-time/") + "?" + urllib.parse.urlencode(params, safe="")


def gw(path: str, **params) -> dict:
    return json.load(urllib.request.urlopen(f"{GW}{path}?{urllib.parse.urlencode(params)}"))


def hex_close(a: str, b: str, tol: int = 2) -> bool:
    return max(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) for i in (1, 3, 5)) <= tol


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="torinotime-chrome-")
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
        wait(cdp, "!!(window.torinoTime && torinoTime.state.ready)", 180, "not every add-on started")
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        cdp.js("cesiumViewer.clock.shouldAnimate = false; true")
        time.sleep(25)  # let the KML and 3D Tiles of the view load
        started = cdp.js("""({trees: treePhenology.state.classes.length, windows: windowLights.state.classes.length,
            lamps: streetLamps.state.pts && streetLamps.state.pts.length, ec_cycle: dynamizerTime.cfg.cycle,
            ec_zones_in_view: dynamizerTime.state.features.size})""")
        print("started", started, flush=True)

        for name, at in TIMES:
            cdp.js(f"cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('{at}'); true")
            time.sleep(1.0)
            wait(cdp, "cesiumViewer.scene.globe.tilesLoaded", 60, "globe tiles not loaded")
            wait(cdp, "(() => { const s = dynamizerTime.state; if (s.k < 0 || Math.abs(s.clockMs - Date.parse('" + at + "')) > 1000) return false;"
                      " const e = Date.parse(s.frames.times[s.k]); return e >= s.runMs && e - 900e3 < s.runMs; })()", 60, "EC frames not loaded")
            time.sleep(5)
            r = {"at": at}

            # trees
            got = cdp.js("Object.fromEntries([...treePhenology.state.current].map(([k, c]) => [k, c.hex]))")
            exp = {d["attributes"]["colourClass"]: d["valueAt"]["hex"]
                   for d in gw("/dynamizer/appearance", lineage="dyn_tree_phenology_torino", at=at)["dynamizers"]}
            r["trees_wrong"] = [c for c, h in exp.items() if not got.get(c) or not hex_close(got[c], h)]

            # windows
            got = cdp.js("Object.fromEntries([...windowLights.state.current].map(([k, p]) => [k, p.state]))")
            exp = {d["attributes"]["colourClass"]: d["valueAt"]["comment"]
                   for d in gw("/dynamizer/appearance", lineage="dyn_window_lights_torino", at=at)["dynamizers"]}
            r["windows"] = dict(sorted({s: sum(1 for v in exp.values() if v == s) for s in exp.values()}.items()))
            r["windows_wrong"] = [c for c, s in exp.items() if got.get(c) != s]

            # street lamps
            lamp = gw("/dynamizer/appearance", lineage="dyn_street_lamps_torino", at=at)["dynamizers"][0]["valueAt"]["comment"]
            page_on = cdp.js("streetLamps.state.on")
            r["lamps"] = lamp
            r["lamps_wrong"] = page_on != (lamp == "on")

            # Energy Center
            ec = cdp.js("""(() => { const s = dynamizerTime.state, k = s.k, z = s.frames.zones;
                const coloured = [...s.features.values()].flat().filter(f => !Cesium.Color.equals(f.color, Cesium.Color.WHITE)).length;
                return {property: dynamizerTime.cfg.property, runMs: s.runMs, clockMs: s.clockMs, end: s.frames.times[k],
                        values: Object.fromEntries(z.map((id, i) => [id, s.frames.values[i][k]])), coloured: coloured,
                        note: (document.querySelector('#dynamizer-time-panel').innerText.split('\\n').find(l => l.startsWith('run day')) || '')}; })()""")
            run = datetime.fromtimestamp(ec["runMs"] / 1000, timezone.utc) + timedelta(hours=1)
            clk = datetime.fromtimestamp(ec["clockMs"] / 1000, timezone.utc) + timedelta(hours=1)
            same_date = clk.replace(year=2025) if not (clk.month == 2 and clk.day == 29) else clk.replace(year=2025, day=28)
            end = datetime.fromisoformat(ec["end"].replace("Z", "+00:00"))
            frame = gw("/dynamizer/frames", building=EC_BUILDING, property=ec["property"],
                       **{"from": (end - timedelta(hours=1)).isoformat(), "to": (end + timedelta(hours=1)).isoformat()})
            gk = [datetime.fromisoformat(t.replace("Z", "+00:00")) for t in frame["times"]].index(end)
            gvals = {z: frame["values"][i][gk] for i, z in enumerate(frame["zones"])}
            ec_bad = [z for z, v in gvals.items() if (v is None) != (ec["values"].get(z) is None)
                      or (v is not None and abs(v - ec["values"][z]) > 1e-6)]
            r["ec"] = {"run_day": run.strftime("%a %d %b %Y %H:%M"), "clock": clk.strftime("%a %d %b %Y %H:%M"),
                       "coloured_features": ec["coloured"], "note": ec["note"],
                       "mean": round(sum(v for v in gvals.values() if v is not None) / max(1, sum(v is not None for v in gvals.values())), 2)}
            r["ec_wrong"] = (ec_bad or run.weekday() != clk.weekday() or run.time() != clk.time()
                             or min(abs((run - same_date).days), 365 - abs((run - same_date).days)) > 3
                             or not ec["coloured"] or run.year != 2025)

            # panels: inside the window and not overlapping
            boxes = cdp.js("""Object.fromEntries(['window-lights-panel', 'tree-phenology-panel', 'dynamizer-time-panel'].map(id => {
                const b = document.getElementById(id).getBoundingClientRect(); return [id, [b.left, b.top, b.right, b.bottom]]; }))""")
            vals = list(boxes.values())
            overlap = any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
                          for i, a in enumerate(vals) for b in vals[i + 1:])
            r["panels_ok"] = not overlap and all(b[1] >= 0 for b in vals)
            r["timeline_ok"] = cdp.js("""(() => { const tl = cesiumViewer.timeline, t = cesiumViewer.clock.currentTime;
                return !Cesium.JulianDate.lessThan(t, tl._startJulian) && !Cesium.JulianDate.greaterThan(t, tl._endJulian); })()""")
            r["night"] = cdp.js("windowLights.state.night")
            r["night_look"] = cdp.js("""({ec_glow: torinoTime.state.ecShader && torinoTime.state.ecShader.uniforms.u_glow.value,
                tree_ibl: treePhenology.state.tileset.imageBasedLighting.imageBasedLightingFactor.x})""")
            r["night_look_wrong"] = (r["night_look"]["ec_glow"] > 0) != bool(r["night"])
            r["screenshot"] = f"torino_{name}.png"
            cdp.shot(OUT / r["screenshot"])
            report[name] = r
            print(name, json.dumps(r, ensure_ascii=False), flush=True)

        bad = [n for n, r in report.items()
               if r["trees_wrong"] or r["windows_wrong"] or r["lamps_wrong"] or r["ec_wrong"] or not r["panels_ok"]
               or r["night_look_wrong"] or not r["timeline_ok"]]
        print("RESULT", "FAIL " + str(bad) if bad else "OK")
        (OUT / "report.json").write_text(json.dumps({"started": started, "times": report}, indent=1, ensure_ascii=False))
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
