"""Headless check of the GTT transit layer on the torino-time page (real 3DCityDB client, SwiftShader WebGL).

    python cim-database/transit/viewer/test_headless.py [out_dir] [view,view]
    # one Chrome passes its 3.5 GB cap after about 2 views: run overview,porta_nuova / metro_nizza /
    # live_overview / live_close apart

Opens /data/torino-time/index.html with the buildings and relief only (the tree, window and lamp layers are left out
to keep memory low; their add-ons still load), and checks:
- transit.js started: lines, route parts, tracks and stations from transit_network.json are entities, the stop
  tileset loaded and the panel is there without overlapping the other panels;
- a click on a metro station label and on a stop (found by picking the screen) shows its attributes;
- the mode switches hide and show the lines.
It saves a screenshot per view (overview, Porta Nuova close up, metro under via Nizza).

Live vehicles (phase 2; GTT must be running, and citydb_gateway on :8012):
- live_overview: the vehicles arrived from the gateway (trams and buses, one entity each, shapes loaded), the
  panel's status line counts them, they move between polls (positions over 25 s, a poll in between), mostly along
  their route's 3D path and without jumps (largest step per second);
- live_close: a still camera waits for a moving tram, then an articulated bus, where it will be ~20 s later; a click
  on the vehicle selects it and
  the info box shows line, destination, model and fix age; the model's forward axis matches the route direction.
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
TT = HERE.parents[1] / "dynamizer/torino-time"
_spec = importlib.util.spec_from_file_location("tt_headless", TT / "test_headless.py")
_tt = importlib.util.module_from_spec(_spec)
sys.argv, _argv = sys.argv[:1], sys.argv
_spec.loader.exec_module(_tt)
sys.argv = _argv
CDP, wait = _tt.CDP, _tt.wait
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
ONLY = sys.argv[2].split(",") if len(sys.argv) > 2 else None   # run some views only (Chrome memory)
PORT = 9341
KEEP_LAYERS = ("torino_v2.5", "torino_relief")
VIEWS = {   # TUM client camera: la, lo, h (ellipsoidal m), hd heading, p pitch
    "overview": {"la": "45.0480", "lo": "7.6790", "h": "3200", "hd": "0", "p": "-50", "r": "0"},
    "porta_nuova": {"la": "45.0598", "lo": "7.6785", "h": "330", "hd": "20", "p": "-30", "r": "0"},
    "metro_nizza": {"la": "45.0480", "lo": "7.6740", "h": "420", "hd": "20", "p": "-35", "r": "0"},
    "live_overview": {"la": "45.0330", "lo": "7.6800", "h": "4200", "hd": "0", "p": "-55", "r": "0"},
    "live_close": {"la": "45.0598", "lo": "7.6785", "h": "330", "hd": "20", "p": "-30", "r": "0"},
}

LIVE_STATS = """(async () => { const L = transitLayer.live, st = {};
    const fps = await new Promise(r => { let n = 0; const f = () => n++; cesiumViewer.scene.postRender.addEventListener(f);
        setTimeout(() => { cesiumViewer.scene.postRender.removeEventListener(f); r(Math.round(n / 5 * 10) / 10); }, 5000); });
    const vs = Object.values(L.vehicles);
    vs.forEach(v => { st[v.state] = (st[v.state] || 0) + 1; });
    return {polls: L.polls, vehicles: vs.length, entities: L.ds.entities.values.length,
            shown: L.ds.entities.values.filter(e => e.show).length,
            trams: vs.filter(v => v.rec.mode === 'tram').length, buses: vs.filter(v => v.rec.mode === 'bus').length,
            snapped: vs.filter(v => v.rec.snapped).length, shapes: Object.keys(L.shapes).length,
            states: st, fps: fps, status: document.getElementById('transit-live-status').innerText,
            gateway: transitLayer.cfg.gateway, bbox: transitLayer.cfg.bbox, delay: transitLayer.cfg.delay, error: L.error}; })()"""

# positions of every vehicle once a second for 25 s (a gateway poll falls in between)
LIVE_MOTION = """(async () => { const L = transitLayer.live, ids = Object.keys(L.vehicles);
    const snap = () => { const o = {}; ids.forEach(id => { const v = L.vehicles[id];
        if (v && v.pose) o[id] = {p: Cesium.Cartesian3.clone(v.pose.pos), on: !!(v.disp && v.disp.shape !== undefined)}; }); return o; };
    const first = snap(), polls0 = L.polls, steps = {}, onShape = {};
    let prev = first;
    for (let k = 0; k < 25; k++) {
        await new Promise(r => setTimeout(r, 1000));
        const cur = snap();
        for (const id in cur) {
            if (!prev[id]) continue;
            (steps[id] = steps[id] || []).push(Cesium.Cartesian3.distance(cur[id].p, prev[id].p));
            onShape[id] = (onShape[id] || 0) + (cur[id].on ? 1 : 0);
        }
        prev = cur;
    }
    const moved = Object.keys(prev).filter(id => first[id] && Cesium.Cartesian3.distance(prev[id].p, first[id].p) > 10);
    const big = Object.values(steps).map(s => Math.max(...s)).sort((a, b) => a - b);
    const worst = Object.keys(steps).sort((a, b) => Math.max(...steps[b]) - Math.max(...steps[a])).slice(0, 3)
        .map(id => ({id: id, line: L.vehicles[id].rec.line, steps: steps[id].map(x => Math.round(x)), state: L.vehicles[id].state,
                     new_trip: L.vehicles[id].fixes.some(f => f.newTrip)}));
    const q = f => Math.round(10 * big[Math.min(big.length - 1, Math.floor(f * big.length))]) / 10;
    const always = Object.keys(onShape).filter(id => onShape[id] === steps[id].length).length;
    return {polls_during: L.polls - polls0, sampled: big.length, moved_10m: moved.length,
            always_on_route_path: always, max_step_p50: q(0.5), max_step_p95: q(0.95), max_step_max: q(1), worst: worst}; })()"""

# aim a still camera at the spot a moving vehicle will reach in `ahead` s, from ahead and to its right (60 degrees off
# its track, so it never drives under the camera), looking back at its front (a camera that follows the vehicle keeps restarting the client's tile loading, so the ground stays empty)
AIM = """((mode, minLen, ahead) => { const L = transitLayer.live;
    const speed = v => { const f = v.fixes, a = f[f.length - 2], b = f[f.length - 1]; return (b.d - a.d) / (b.t - a.t); };
    const cand = Object.values(L.vehicles).filter(v => v.rec.mode === mode && v.len >= minLen && v.entity && v.entity.show &&
        v.state === 'between' && v.rec.h_source === 'route' && v.disp && v.disp.shape !== undefined && v.fixes.length >= 2 &&
        speed(v) > 3 && speed(v) < 15 && v.disp.d + speed(v) * ahead < L.shapes[v.disp.shape].length - 50);
    if (!cand.length) return null;
    const v = cand[0], sh = L.shapes[v.disp.shape], d = v.disp.d + speed(v) * ahead;
    const p = transitLayer.poseOnShape(sh, d, v.len), c = Cesium.Cartesian3.fromDegrees(p.lon, p.lat, p.h + 2);
    cesiumViewer.trackedEntity = undefined;
    cesiumViewer.camera.lookAt(c, new Cesium.HeadingPitchRange((p.heading - 120) * Math.PI / 180, -0.6, 60));
    cesiumViewer.camera.lookAtTransform(Cesium.Matrix4.IDENTITY);
    return {id: v.id, line: v.rec.line, headsign: v.rec.headsign, model: v.rec.fleet.model, len: v.len,
            speed_ms: Math.round(speed(v) * 10) / 10, aim: [p.lon, p.lat, p.h], aim_d: Math.round(d), now_d: Math.round(v.disp.d)}; })"""

# metres from the vehicle to the aimed spot, and its place on the screen
WHERE = """((id, lon, lat, h) => { const v = transitLayer.live.vehicles[id];
    if (!v || !v.pose) return null;
    const s = Cesium.SceneTransforms.wgs84ToWindowCoordinates(cesiumViewer.scene, v.pose.pos);
    return {gap: Math.round(Cesium.Cartesian3.distance(v.pose.pos, Cesium.Cartesian3.fromDegrees(lon, lat, h))),
            screen: s ? [Math.round(s.x), Math.round(s.y)] : null, state: v.state}; })"""

# the model's forward axis (local +X after Cesium's glTF axis correction) vs the direction of travel
AXIS = """((id) => { const v = transitLayer.live.vehicles[id], p = v.pose;
    const m = Cesium.Matrix3.fromQuaternion(p.q), fwd = Cesium.Matrix3.getColumn(m, 0, new Cesium.Cartesian3());
    const enu = Cesium.Transforms.eastNorthUpToFixedFrame(p.pos), inv = Cesium.Matrix4.inverseTransformation(enu, new Cesium.Matrix4());
    const f = Cesium.Matrix4.multiplyByPointAsVector(inv, fwd, new Cesium.Cartesian3());
    const hd = (Math.atan2(f.x, f.y) * 180 / Math.PI + 360) % 360;
    return {model_heading: Math.round(hd * 10) / 10, route_heading: Math.round(p.heading * 10) / 10}; })"""

CLICK = """((id) => { const v = transitLayer.live.vehicles[id], sc = cesiumViewer.scene;
    const up = Cesium.Cartesian3.fromDegrees(v.pose.lon, v.pose.lat, v.pose.h + 1.6);
    const c = Cesium.SceneTransforms.wgs84ToWindowCoordinates(sc, up);
    if (!c) return {hit: null};
    const picked = sc.pick(c);
    transitLayer.onClick({position: c});
    const se = cesiumViewer.selectedEntity, d = se && se.description.getValue(cesiumViewer.clock.currentTime);
    const kind = !picked ? null : picked.primitive instanceof Cesium.Model ? 'Model' : picked.primitive instanceof Cesium.Label ? 'Label' : picked.primitive instanceof Cesium.PointPrimitive ? 'Point' : 'other';
    return {hit: kind, selected: se && se.id, name: se && se.name,
            has_age: !!d && /GPS fix.*s old/.test(d), has_model: !!d && d.includes('3D model'),
            has_destination: !!d && d.includes('→'), screen: [Math.round(c.x), Math.round(c.y)]}; })"""


def page_url(view: dict) -> str:
    url = _tt.page_url("2026-12-01T11:00:00Z", view)
    base, query = url.split("?", 1)
    params = []
    for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True):
        if k.startswith("l_") and not any(f"n={n}&" in v + "&" for n in KEEP_LAYERS):
            continue
        params.append((k, v))
    layers = [v for k, v in params if k.startswith("l_")]
    params = [(k, v) for k, v in params if not k.startswith("l_")] + [(f"l_{i}", v) for i, v in enumerate(layers)]
    return base + "?" + urllib.parse.urlencode(params, safe="")


def shelter_near(lat: float, lon: float):
    """lon, lat, z and gml:id of the stop with a shelter closest to a point (from 3DCityDB)."""
    sys.path.insert(0, str(HERE.parent))
    import transit_common as C
    conn = C.connect(app="transit_headless")
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT ST_X(ST_Transform(f.lod2_implicit_ref_point, 4326)), ST_Y(ST_Transform(f.lod2_implicit_ref_point, 4326)),
                              ST_Z(f.lod2_implicit_ref_point), c.gmlid
                       FROM citydb.city_furniture f JOIN citydb.cityobject c ON c.id = f.id AND c.lineage = 'torino_transit_stops'
                       WHERE f.usage = 'shelter'
                       ORDER BY f.lod2_implicit_ref_point <-> ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 32632) LIMIT 1""",
                    (lon, lat))
        row = cur.fetchone()
    conn.close()
    return row


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="transit-chrome-")
    chrome = subprocess.Popen([
        "systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=3500M", "-p", "MemorySwapMax=0",
        "google-chrome", "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={profile}",
        "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--window-size=1400,900", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    report, ok = {}, True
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
        for i, (name, view) in enumerate(VIEWS.items()):
            if ONLY and name not in ONLY:
                continue
            cdp.call("Page.navigate", url=page_url(view))
            wait(cdp, "!!(window.transitLayer && transitLayer.ready)", 180, "transit.js did not start")
            cdp.js("try { splashController.closeSplashWindow(jQuery) } catch (e) {} ; true")
            cdp.js("document.querySelectorAll('.cesium-navigation-help').forEach(e => e.style.display = 'none'); true")
            cdp.js("cesiumViewer.clock.shouldAnimate = false; true")
            time.sleep(20)
            wait(cdp, "transitLayer.state.stops && transitLayer.state.stops.tilesLoaded", 120, "stop tiles not loaded")
            time.sleep(3)
            if name == "overview":
                r = cdp.js("""(() => { const s = transitLayer.state, d = s.data;
                    const panel = document.getElementById('transit-panel'), pr = panel && panel.getBoundingClientRect();
                    const others = ['window-lights-panel', 'street-lamps-panel', 'tree-phenology-panel', 'dynamizer-time-panel']
                      .map(id => document.getElementById(id)).filter(Boolean).map(p => p.getBoundingClientRect());
                    const overlap = others.some(o => pr && !(pr.right <= o.left || o.right <= pr.left || pr.bottom <= o.top || o.bottom <= pr.top));
                    return {lines: d.lines.length, routes: d.routes.length, tram_tracks: d.tram_tracks.length,
                            metro_tracks: d.metro_tracks.length, stations: d.stations.length,
                            entities: s.ds.entities.values.length, shown: s.ds.entities.values.filter(e => e.show).length,
                            stops_loaded: !!(s.stops && s.stops.tilesLoaded), panel: !!panel, panel_overlaps: overlap,
                            panel_text: panel && panel.innerText.slice(0, 200)}; })()""")
                print("started", r, flush=True)
                report["started"] = r
                metro_ghosts = cdp.js("transitLayer.state.data.routes.filter(r => r.mode === 'metro').length")
                want = r["routes"] + metro_ghosts + r["tram_tracks"] + r["metro_tracks"] + r["stations"]
                ok &= r["entities"] == want and r["stops_loaded"] and r["panel"] and not r["panel_overlaps"]
                # mode switches
                sw = cdp.js("""(() => { const s = transitLayer.state, n = () => s.ds.entities.values.filter(e => e.show).length;
                    const all = n(); s.show.bus = false; transitLayer.apply(); const nobus = n();
                    s.show.bus = true; transitLayer.apply(); return {all: all, without_bus: nobus, again: n()}; })()""")
                print("switches", sw, flush=True)
                report["switches"] = sw
                ok &= sw["without_bus"] < sw["all"] == sw["again"]
            if name == "porta_nuova":
                station = cdp.js("""(() => { const sc = cesiumViewer.scene, s = transitLayer.state;
                    const e = s.ds.entities.values.find(v => v.name === 'Metro Porta Nuova');
                    const w = Cesium.SceneTransforms.wgs84ToWindowCoordinates(sc, e.position.getValue(cesiumViewer.clock.currentTime));
                    transitLayer.onClick({position: w});
                    const n = cesiumViewer.selectedEntity && cesiumViewer.selectedEntity.name;
                    cesiumViewer.selectedEntity = undefined; return n; })()""")
                cdp.shot(OUT / f"transit_{name}.png")
                print(f"screenshot {OUT / f'transit_{name}.png'}", flush=True)
                lon, lat, z, gmlid = shelter_near(45.0620, 7.6785)
                cdp.js(f"""cesiumViewer.camera.setView({{destination: Cesium.Cartesian3.fromDegrees({lon}, {lat} - 0.00025, {z} + 18),
                           orientation: {{heading: 0, pitch: -0.55, roll: 0}}}}); true""")
                time.sleep(8)
                wait(cdp, "transitLayer.state.stops.tilesLoaded", 60, "stop tiles not loaded (close up)")
                time.sleep(2)
                stop = cdp.js(f"""(() => {{ const sc = cesiumViewer.scene, s = transitLayer.state;
                    const c = Cesium.SceneTransforms.wgs84ToWindowCoordinates(sc, Cesium.Cartesian3.fromDegrees({lon}, {lat}, {z} + 2.5));
                    for (let r = 0; r <= 40; r += 4) for (let dx = -r; dx <= r; dx += 4) for (let dy = -r; dy <= r; dy += 4) {{
                        const p = new Cesium.Cartesian2(c.x + dx, c.y + dy), f = sc.pick(p);
                        if (f instanceof Cesium.Cesium3DTileFeature && f.tileset === s.stops) {{
                            transitLayer.onClick({{position: p}});
                            const se = cesiumViewer.selectedEntity;
                            return {{name: se.name, has_code: se.description.getValue().includes('stop_code'),
                                    gmlid: f.getProperty('gmlid'), lines: f.getProperty('lines'), shelter: f.getProperty('shelter')}};
                        }}
                    }}
                    return null; }})()""")
                st = {"station": station, "stop": stop, "expected_stop": gmlid}
                print("click", st, flush=True)
                report["click"] = st
                ok &= station == "Metro Porta Nuova" and bool(stop) and stop["has_code"] and stop["gmlid"] == gmlid
                name = "stop_close_up"
            if name.startswith("live_"):
                wait(cdp, "transitLayer.live.polls >= 1 && Object.keys(transitLayer.live.vehicles).length > 0", 120,
                     "no live vehicles from the gateway")
                wait(cdp, "Object.values(transitLayer.live.vehicles).filter(v => v.rec.shape_id && !transitLayer.live.shapes[v.rec.shape_id]).length < 5",
                     60, "route shapes not loaded")
                time.sleep(4)
            if name == "live_overview":
                st = cdp.js(LIVE_STATS)
                print("live", st, flush=True)
                motion = cdp.js(LIVE_MOTION)
                print("motion", motion, flush=True)
                report["live"], report["motion"] = st, motion
                ok &= (st["vehicles"] >= 50 and st["entities"] == st["vehicles"] and st["trams"] >= 5 and st["buses"] >= 20
                       and not st["error"] and "vehicles" in st["status"])
                ok &= (motion["polls_during"] >= 2 and motion["moved_10m"] >= 0.3 * motion["sampled"]
                       and motion["always_on_route_path"] >= 0.7 * motion["sampled"] and motion["max_step_p95"] < 40)
            if name == "live_close":
                shots = []
                for mode, min_len, label in (("tram", 28, "tram"), ("bus", 18, "bus18")):
                    v = None
                    for _ in range(12):           # a moving vehicle of that kind may need a poll or two
                        v = cdp.js(f"({AIM})('{mode}', {min_len}, 20)")
                        if v:
                            break
                        time.sleep(5)
                    print("aim", label, v, flush=True)
                    if not v:
                        ok = False
                        continue
                    best, t0 = None, time.time()
                    while time.time() - t0 < 60:  # tiles load while the vehicle comes; shoot when it is closest
                        w = cdp.js(f"({WHERE})('{v['id']}', {v['aim'][0]}, {v['aim'][1]}, {v['aim'][2]})")
                        if w and (best is None or w["gap"] < best["gap"]):
                            best = w
                        if time.time() - t0 > 25 and w and (w["gap"] < 6 or w["gap"] > best["gap"] + 3):
                            break
                        time.sleep(1)
                    print("arrived", label, best, flush=True)
                    click = cdp.js(f"({CLICK})('{v['id']}')")      # at once: the vehicle keeps moving
                    axis = cdp.js(f"({AXIS})('{v['id']}')")
                    time.sleep(1.5)
                    cdp.shot(OUT / f"transit_live_{label}_click.png")
                    print(f"screenshot {OUT / f'transit_live_{label}_click.png'}", flush=True)
                    cdp.js("cesiumViewer.selectedEntity = undefined; true")
                    time.sleep(1)
                    cdp.shot(OUT / f"transit_live_{label}.png")
                    print(f"screenshot {OUT / f'transit_live_{label}.png'}", flush=True)
                    diff = abs((axis["model_heading"] - axis["route_heading"] + 180) % 360 - 180)
                    print("axis", axis, "click", click, flush=True)
                    shots.append({"vehicle": v, "axis": axis, "click": click})
                    ok &= (diff < 2 and click.get("selected") == f"gtt_vehicle_{v['id']}" and click["has_age"]
                           and click["has_model"] and click["hit"] == "Model")
                report["follow"] = shots
                cdp.js("cesiumViewer.trackedEntity = undefined; true")
                continue
            cdp.shot(OUT / f"transit_{name}.png")
            print(f"screenshot {OUT / f'transit_{name}.png'}", flush=True)
    finally:
        chrome.terminate()
    report["ok"] = bool(ok)
    (OUT / f"transit_headless{'_' + '_'.join(ONLY) if ONLY else ''}.json").write_text(json.dumps(report, indent=1))
    print("OK" if ok else "FAILED", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
