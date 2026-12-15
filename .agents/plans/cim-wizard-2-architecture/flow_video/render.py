"""Render page.html frame by frame in headless Chrome and encode an MP4 (H.264, 1920x1080, 30 fps).

    python render.py stills <out_dir> 8 20 33 45 60 75 86 97   # PNG stills at these seconds
    python render.py frames <out_dir>                          # every frame (JPEG)
    python render.py encode <out_dir>                          # frames -> cim_wizard_2_flow.mp4 (+ 960x540 copy)

Needs google-chrome, websocket-client, and an ffmpeg binary (FFMPEG env var, or imageio-ffmpeg on PYTHONPATH).
The page is a pure function of time: render(t) draws the scene at t seconds, so frames are deterministic.
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websocket

HERE = Path(__file__).resolve().parent
FPS, DURATION, W, H, PORT = 30, 101.0, 1920, 1080, 9341


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=120)
        self.n = 0

    def call(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def js(self, expr):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")


def write_scenario_js():
    data = (HERE / "scenario.json").read_text()
    (HERE / "scenario.js").write_text("window.SCN = " + data + ";\n")


def launch():
    profile = tempfile.mkdtemp(prefix="cimw2-flow-chrome-")
    cmd = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=4G", "-p", "MemorySwapMax=0",
           "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
           f"--window-size={W},{H}", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
           "--force-device-scale-factor=1", "about:blank"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
            page = next(t for t in tabs if t["type"] == "page")
            cdp = CDP(page["webSocketDebuggerUrl"])
            cdp.call("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            cdp.call("Page.enable")
            cdp.call("Page.navigate", url=(HERE / "page.html").as_uri())
            for _ in range(100):
                if cdp.js("window.READY === true"):
                    break
                time.sleep(0.2)
            cdp.js("document.fonts.ready.then(() => true)")
            return proc, cdp, profile
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("chrome did not start")


def shot(cdp, t, path, fmt="jpeg"):
    cdp.js(f"render({t:.4f}); true")
    kw = {"format": fmt}
    if fmt == "jpeg":
        kw["quality"] = 92
    path.write_bytes(base64.b64decode(cdp.call("Page.captureScreenshot", **kw)["data"]))


def ffmpeg_exe():
    if os.environ.get("FFMPEG"):
        return os.environ["FFMPEG"]
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def main():
    mode, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    if mode == "encode":
        ff = ffmpeg_exe()
        mp4 = out / "cim_wizard_2_flow.mp4"
        subprocess.run([ff, "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(out / "f%05d.jpg"),
                        "-c:v", "libx264", "-preset", "slow", "-crf", "21", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str(mp4)], check=True)
        subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(mp4), "-vf", "scale=960:540", "-c:v", "libx264",
                        "-crf", "24", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out / "cim_wizard_2_flow_960.mp4")],
                       check=True)
        print(mp4, mp4.stat().st_size // 1024, "KB")
        return
    write_scenario_js()
    proc, cdp, profile = launch()
    try:
        if mode == "stills":
            for s in sys.argv[3:]:
                shot(cdp, float(s), out / f"still_{float(s):05.1f}.png", "png")
        else:
            n = int(DURATION * FPS)
            t0 = time.time()
            for i in range(n):
                shot(cdp, i / FPS, out / f"f{i:05d}.jpg")
                if i % 300 == 0:
                    print(f"frame {i}/{n} {time.time() - t0:.0f}s", flush=True)
    finally:
        proc.terminate()
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    main()
