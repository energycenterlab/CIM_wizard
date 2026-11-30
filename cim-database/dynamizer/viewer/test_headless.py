"""Headless check of the time-coloured viewer page (real 3DCityDB client, SwiftShader WebGL).

    python cim-database/dynamizer/viewer/test_headless.py [out_dir]

Opens /data/ec-time/index.html with only the energy_center layer at dayTime=2025-07-21T11:00Z,
then: reads the colour of every zone and compares it with the gateway value at that time, moves the
clock to a winter night and checks the colours change, and saves a screenshot of each state.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websocket

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
BASE = "http://130.192.238.11:28000/data/ec-time/index.html"
GW = "http://130.192.238.11:8012/api/v1"
EC = "bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6"
LAYER = ("u=http%3A%2F%2F130.192.238.11%3A28000%2Fdata%2Fenergy_center%2Ftileset.json&n=energy_center"
         "&ld=Cesium%203D%20Tiles&lp=false&lc=true&gv=2.0&a=true&tdu=&ds=Embedded&tt=Horizontal&gc=&il=0"
         "&al=1.7976931348623157e%2B308&ac=200&av=200&msse=16")
URL = (f"{BASE}?title=EC_time&t=ec&s=0&ts=0&la=45.0655&lo=7.6545&h=160&hd=35&p=-30&r=0"
       f"&l_0={urllib.parse.quote(LAYER, safe='')}&dayTime=2025-07-21T11:00:00Z")


class CDP:
    def __init__(self, ws_url: str):
        self.ws = websocket.create_connection(ws_url, timeout=120)
        self.n = 0

    def call(self, method: str, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def js(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")

    def shot(self, path: Path):
        data = self.call("Page.captureScreenshot", format="png")["data"]
        path.write_bytes(base64.b64decode(data))


def wait(cdp: CDP, expr: str, timeout: float = 90, what: str = ""):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cdp.js(expr):
            return
        time.sleep(1)
    raise TimeoutError(what or expr)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="ectime-chrome-")
    chrome = subprocess.Popen([
        "google-chrome", "--headless=new", "--remote-debugging-port=9333", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1400,900", "--no-first-run", "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        cdp = CDP(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Page.navigate", url=URL)
        wait(cdp, "!!(window.dynamizerTime && dynamizerTime.state.frames && dynamizerTime.state.k >= 0)",
             120, "add-on never got frames")
        # close the client's splash window (it blurs the scene) as a user would
        cdp.js("splashController.closeSplashWindow(jQuery); true")
        # look at the Energy Center so its tile (and the 41 zone features) gets loaded
        cdp.js("""cesiumViewer.zoomTo(dynamizerTime.state.tileset,
                    new Cesium.HeadingPitchRange(Cesium.Math.toRadians(210), Cesium.Math.toRadians(-38), 150)); true""")
        wait(cdp, "dynamizerTime.state.features.size === 41", 90, "zone features never loaded")
        time.sleep(4)

        def snapshot():
            return cdp.js("""(() => { const s = dynamizerTime.state, out = {};
                s.features.forEach((fs, id) => { const c = fs[0].color;
                  out[id] = [Math.round(c.red*255), Math.round(c.green*255), Math.round(c.blue*255)]; });
                return {k: s.k, time: s.frames.times[s.k], property: dynamizerTime.cfg.property,
                        range: s.range, colours: out, nfeat: s.features.size,
                        blend: s.tileset.colorBlendMode,
                        label: document.querySelector('#dynamizer-time-panel').innerText}; })()""")

        summer = snapshot()
        cdp.shot(OUT / "ec_time_summer_2025-07-21_12h.png")
        frames = json.load(urllib.request.urlopen(
            f"{GW}/dynamizer/frames?building={EC}&property=air_temperature"
            f"&from=2025-07-21T10:45:00Z&to=2025-07-21T11:00:00Z"))
        val = dict(zip(frames["zones"], [row[-1] for row in frames["values"]]))

        # legend over this week only (more contrast between zones)
        cdp.js("""(() => { const s = document.querySelector('#dynamizer-time-panel select:nth-of-type(2)')
                    || [...document.querySelectorAll('#dynamizer-time-panel select')][1];
                  s.value = 'week'; s.dispatchEvent(new Event('change')); return true; })()""")
        time.sleep(2)
        week = snapshot()
        cdp.shot(OUT / "ec_time_summer_2025-07-21_12h_week_range.png")
        camera = cdp.js("""(() => { const c = cesiumViewer.camera, p = c.positionCartographic;
            return {la: +Cesium.Math.toDegrees(p.latitude).toFixed(6), lo: +Cesium.Math.toDegrees(p.longitude).toFixed(6),
                    h: +p.height.toFixed(1), hd: +Cesium.Math.toDegrees(c.heading).toFixed(1),
                    p: +Cesium.Math.toDegrees(c.pitch).toFixed(1)}; })()""")

        cdp.js("cesiumViewer.clock.currentTime = Cesium.JulianDate.fromIso8601('2025-01-15T03:00:00Z'); true")
        wait(cdp, "dynamizerTime.state.frames.times[dynamizerTime.state.k] === '2025-01-15T03:00:00Z'", 60,
             "clock move not applied")
        time.sleep(3)
        winter = snapshot()
        cdp.shot(OUT / "ec_time_winter_2025-01-15_04h_week_range.png")

        hot = max(val, key=val.get)
        cold = min(val, key=val.get)
        changed = sum(summer["colours"][z] != winter["colours"][z] for z in summer["colours"])
        print(json.dumps({
            "features": summer["nfeat"], "summer_time": summer["time"], "winter_time": winter["time"],
            "range_year": summer["range"], "range_week_summer": week["range"], "range_week_winter": winter["range"],
            "blend_mode": summer["blend"],
            "hottest_zone": [hot, val[hot], summer["colours"][hot], week["colours"][hot]],
            "coldest_zone": [cold, val[cold], summer["colours"][cold], week["colours"][cold]],
            "zones_whose_colour_changed_summer_to_winter": changed,
            "camera": camera,
            "panel": week["label"].splitlines(),
        }, indent=1))
    finally:
        chrome.terminate()


if __name__ == "__main__":
    main()
