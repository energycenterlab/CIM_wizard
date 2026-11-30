/*
 * window-lights.js: window colours of the Torino buildings by time of day in the 3DCityDB web client
 * (TUM, Cesium), driven by the Dynamizer ADE objects in 3DCityDB and the Cesium clock.
 *
 * Loaded after the client's script.js (uses its globals cesiumViewer and webMap).
 * - Reads every appearance Dynamizer of the window run from citydb_gateway
 *   (GET /dynamizer/appearance?lineage=dyn_window_lights_torino): one per light class (EUReCA use x
 *   group), each a step series over the year: daylight (light blue), lights on (yellow) or
 *   lights off (dark blue). The series come from the Torino EPW and EUReCA's lighting schedules
 *   (cim-database/dynamizer/windows/lights.py).
 * - Reads which class each building is in (window_light_classes.json, written by the loader from
 *   the buildings' window_light_class attribute).
 * - Gives each building's window model (KML/glTF layer torino_windows_*, one model per building)
 *   the shader of its class, and on every clock tick sets the 12 class colours. Lit windows glow
 *   (emissive), so they show at night.
 * - At night it also dims the sun light and the sky light on the other layers, so the city is dark.
 * Geometry is never re-exported: only shader colours change with time.
 *
 * URL parameters (all optional):
 *   dyn_gateway   gateway base URL      (default http://130.192.238.11:8012/api/v1)
 *   win_lineage   Dynamizer lineage     (default dyn_window_lights_torino)
 *   win_layer     text in the window KML layer URL (default torino_windows)
 *   win_classes   building -> class JSON (default /data/window-time/window_light_classes.json)
 *   win_night     0 = keep the scene lit at night (default: darken)
 *   dayTime       (client's own) ISO time to open at; default: now
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        gateway: (qs.get('dyn_gateway') || 'http://130.192.238.11:8012/api/v1').replace(/\/$/, ''),
        lineage: qs.get('win_lineage') || 'dyn_window_lights_torino',
        layer: qs.get('win_layer') || 'torino_windows',
        classes: qs.get('win_classes') || '/data/window-time/window_light_classes.json',
        night: qs.get('win_night') !== '0',
        utcOffsetH: 1,            // the series' year starts at 1 Jan 00:00 UTC+1 (EPW local standard time)
        timeZone: 'Europe/Rome'
    };
    var DAY = 864e5;
    var STATES = {
        day: {label: 'daylight', emit: 0.0},
        lit: {label: 'lights on', emit: 1.0},
        dark: {label: 'lights off', emit: 0.55}   // a little glow so dark-blue glass still reads at night
    };
    var STATIC_RGB = [48 / 255, 79 / 255, 124 / 255];  // the layer's own window colour, when switched off
    var USES = [['residential', 'homes'], ['services', 'offices'], ['school', 'education and research']];

    var state = {
        on: true, classes: [], byId: new Map(), current: new Map(), bld: new Map(), counts: new Map(),
        layer: null, done: new WeakSet(), hover: null, night: null, lastKey: '', tileFactors: new Map()
    };
    var ibl = {day: new Cesium.Cartesian2(1.0, 1.0), night: new Cesium.Cartesian2(0.3, 0.0)};
    var iblProperty = new Cesium.ConstantProperty(ibl.day);   // shared by every KML model of the other layers

    // ---------- step series ----------
    function srgbToLinear(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
    function hexOf(rgb) {
        return '#' + rgb.map(function (c) { return ('0' + Math.round(Math.max(0, Math.min(1, c)) * 255).toString(16)).slice(-2); }).join('');
    }
    function prepare(d) {  // Dynamizer -> {id, use, label, group, n, t0, pts: [{t: ms since start, state, rgb}]}
        var pts = d.dynamicData.points, t0 = Date.parse(pts[0].time);
        return {
            id: d.attributes.colourClass, use: d.attributes.use, label: d.attributes.label,
            group: parseInt(d.attributes.group, 10), n: parseInt(d.attributes.buildingCount, 10) || 0,
            gmlid: d.gmlid, material: d.target && d.target.gmlid,
            pts: pts.map(function (p) { return {t: Date.parse(p.time) - t0, state: p.comment, rgb: p.value}; })
        };
    }
    function offsetInYear(ms) {  // ms since 1 Jan 00:00 (UTC+1) of the clock's year, leap day folded
        var d = new Date(ms + CFG.utcOffsetH * 3600e3), y = d.getUTCFullYear();
        var off = d.getTime() - Date.UTC(y, 0, 1);
        var leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
        if (leap && off >= 59 * DAY) off = Math.max(59 * DAY - 1, off - DAY);
        return off;
    }
    function stateAt(c, off) {  // ConstSucc: the value of the last point at or before the time
        var p = c.pts, lo = 0, hi = p.length - 1;
        if (off <= p[0].t) return p[0];
        while (lo < hi) {
            var mid = (lo + hi + 1) >> 1;
            if (p[mid].t <= off) lo = mid; else hi = mid - 1;
        }
        return p[lo];
    }

    // ---------- shaders ----------
    function makeShader() {
        return new Cesium.CustomShader({
            uniforms: {
                u_rgb: {type: Cesium.UniformType.VEC3, value: new Cesium.Cartesian3(0.5, 0.5, 0.5)},
                u_emit: {type: Cesium.UniformType.FLOAT, value: 0.0}
            },
            lightingModel: Cesium.LightingModel.PBR,
            fragmentShaderText:
                'void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) {\n' +
                '    material.diffuse = u_rgb * (1.0 - u_emit);\n' +
                '    material.emissive = u_rgb * u_emit;\n' +
                '    material.specular = vec3(0.04);\n' +
                '    material.roughness = 0.35;\n' +
                '}\n'
        });
    }
    function setShader(c, rgb, emit) {
        var lin = rgb.map(srgbToLinear);
        c.shader.setUniform('u_rgb', new Cesium.Cartesian3(lin[0], lin[1], lin[2]));
        c.shader.setUniform('u_emit', emit);
    }

    // ---------- the window models ----------
    function sweep() {
        if (!state.layer) return;
        var lid = state.layer.layerId, dss = cesiumViewer.dataSources;
        for (var i = 0; i < dss.length; i++) {
            var ds = dss.get(i), mine = ds._layerId === lid, ents = ds.entities.values;
            if (!mine && !(CFG.night && ds._layerId)) continue;
            for (var j = 0; j < ents.length; j++) {
                var e = ents[j];
                if (!e.model || state.done.has(e)) continue;
                state.done.add(e);
                if (!mine) { e.model.imageBasedLightingFactor = iblProperty; continue; }
                var c = state.byId.get(state.bld.get(parseInt(String(e.name).slice(2), 10)));
                if (c) e.model.customShader = c.shader;
            }
        }
    }

    // Cesium's sun light keeps lighting walls that face the sun even when it is below the horizon,
    // so at night the scene gets a fixed dim, bluish light from high in the south-east instead.
    var moon = null, sun = null;
    function moonLight() {
        var c = Cesium.Cartesian3.fromDegrees(7.68, 45.06), enu = Cesium.Transforms.eastNorthUpToFixedFrame(c);
        var dirEnu = Cesium.Cartesian3.normalize(new Cesium.Cartesian3(-0.35, 0.55, -1.0), new Cesium.Cartesian3());
        var dir = Cesium.Matrix4.multiplyByPointAsVector(enu, dirEnu, new Cesium.Cartesian3());
        return new Cesium.DirectionalLight({direction: Cesium.Cartesian3.normalize(dir, dir),
                                            color: new Cesium.Color(0.72, 0.8, 1.0, 1.0), intensity: 0.45});
    }
    function setNight(night) {
        if (!CFG.night || night === state.night) return;
        state.night = night;
        var scene = cesiumViewer.scene;
        scene.globe.enableLighting = true;
        if (!sun) { sun = scene.light; moon = moonLight(); }
        scene.light = night ? moon : sun;
        iblProperty.setValue(night ? ibl.night : ibl.day);
        (webMap._layers || []).forEach(function (l) {
            var ts = l._tileset;
            if (!ts || !ts.imageBasedLighting) return;
            if (!state.tileFactors.has(ts)) state.tileFactors.set(ts, Cesium.Cartesian2.clone(ts.imageBasedLighting.imageBasedLightingFactor));
            var f = state.tileFactors.get(ts);
            ts.imageBasedLighting.imageBasedLightingFactor = night ? new Cesium.Cartesian2(f.x * 0.25, 0.0) : f;
        });
    }

    function update(ms) {
        var off = offsetInYear(ms), key = [];
        state.classes.forEach(function (c) {
            var p = stateAt(c, off);
            state.current.set(c.id, p);
            key.push(p.state);
        });
        key = key.join(',') + '|' + state.on;
        if (key !== state.lastKey) {
            state.lastKey = key;
            state.classes.forEach(function (c) {
                var p = state.current.get(c.id);
                if (state.on) setShader(c, p.rgb, STATES[p.state] ? STATES[p.state].emit : 0);
                else setShader(c, STATIC_RGB, 0);
            });
            var anyDay = state.classes.some(function (c) { return state.current.get(c.id).state === 'day'; });
            setNight(!anyDay);
            cesiumViewer.scene.requestRender();
        }
        drawPanel(ms);
    }

    // ---------- UI ----------
    var ui = {};
    var fmt = new Intl.DateTimeFormat('en-GB', {timeZone: CFG.timeZone, weekday: 'short', day: 'numeric', month: 'short',
                                                year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false});
    function el(tag, style, text) { var e = document.createElement(tag); if (style) e.style.cssText = style; if (text) e.textContent = text; return e; }
    function swatch(hex) { return el('span', 'flex:none;width:14px;height:14px;border-radius:3px;border:1px solid #0008;background:' + hex); }

    function drawPanel(ms) {
        if (!ui.panel) return;
        ui.time.textContent = fmt.format(new Date(ms)) + ' · Torino';
        var byState = {day: 0, lit: 0, dark: 0}, byUse = {};
        state.classes.forEach(function (c) {
            var s = state.current.get(c.id).state;
            byState[s] = (byState[s] || 0) + c.n;
            var u = byUse[c.use] || (byUse[c.use] = {n: 0, lit: 0, state: s});
            u.n += c.n; if (s === 'lit') u.lit += c.n;
        });
        var total = state.classes.reduce(function (a, c) { return a + c.n; }, 0) || 1;
        Object.keys(STATES).forEach(function (s) {
            ui.states[s].count.textContent = Math.round(100 * byState[s] / total) + '%';
            ui.states[s].row.style.opacity = byState[s] ? '1' : '0.45';
        });
        USES.forEach(function (u) {
            var r = ui.uses[u[0]], v = byUse[u[0]];
            if (!r || !v) return;
            r.textContent = v.state === 'day' ? 'daylight' : Math.round(100 * v.lit / (v.n || 1)) + '% lit';
        });
        updateHover();
    }
    function updateHover() {
        if (!ui.hover) return;
        var h = state.hover;
        if (!h) { ui.hover.textContent = 'hover a building for its class and state'; return; }
        var c = state.byId.get(h.cls), p = state.current.get(h.cls);
        ui.hover.textContent = h.name + ' · ' + (c ? c.label + ', group ' + c.group : h.cls) + ' · ' +
            (p && STATES[p.state] ? STATES[p.state].label : '');
    }

    function buildPanel() {
        var p = el('div', 'position:absolute;left:12px;bottom:44px;z-index:999;width:300px;padding:10px 12px;' +
            'background:rgba(38,38,38,0.9);color:#eee;font:12px/1.4 sans-serif;border-radius:6px;box-shadow:0 1px 6px #0008');
        p.id = 'window-lights-panel';
        var title = el('div', 'font-weight:bold;display:flex;justify-content:space-between;align-items:center');
        title.appendChild(el('span', '', 'Windows · lights by time (Dynamizer)'));
        ui.toggle = el('input'); ui.toggle.type = 'checkbox'; ui.toggle.checked = true; ui.toggle.title = 'window colours on/off';
        title.appendChild(ui.toggle); p.appendChild(title);
        ui.time = el('div', 'font-size:14px;margin:4px 0 6px;font-variant-numeric:tabular-nums'); p.appendChild(ui.time);

        var ctl = el('div', 'display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap');
        ui.play = el('button', 'background:#555;color:#eee;border:1px solid #777;border-radius:3px;padding:1px 8px;cursor:pointer', '▶ play the day');
        ui.speed = el('select', 'background:#333;color:#eee;border:1px solid #555');
        [[600, '10 min/s'], [1800, '30 min/s'], [3600, '1 hour/s'], [10800, '3 hours/s']].forEach(function (o) {
            var e = el('option', '', o[1]); e.value = o[0]; ui.speed.appendChild(e);
        });
        ui.speed.value = '1800';
        ui.jump = el('select', 'background:#333;color:#eee;border:1px solid #555');
        var j0 = el('option', '', 'jump to …'); j0.value = ''; ui.jump.appendChild(j0);
        ['07:00', '12:00', '18:00', '21:00', '23:00', '02:00'].forEach(function (hm) {
            var e = el('option', '', hm); e.value = hm; ui.jump.appendChild(e);
        });
        ctl.appendChild(ui.play); ctl.appendChild(ui.speed); ctl.appendChild(ui.jump); p.appendChild(ctl);

        var leg = el('div', 'border-top:1px solid #555;padding-top:4px');
        ui.states = {};
        var rgbOf = {};
        state.classes.forEach(function (c) { c.pts.forEach(function (q) { rgbOf[q.state] = q.rgb; }); });
        Object.keys(STATES).forEach(function (s) {
            var r = el('div', 'display:flex;align-items:center;gap:6px;padding:1px 0');
            r.appendChild(swatch(rgbOf[s] ? hexOf(rgbOf[s]) : '#888'));
            r.appendChild(el('span', 'flex:1', STATES[s].label));
            var n = el('span', 'flex:none;color:#ccc;font-variant-numeric:tabular-nums'); r.appendChild(n);
            ui.states[s] = {row: r, count: n};
            leg.appendChild(r);
        });
        p.appendChild(leg);
        var uses = el('div', 'border-top:1px solid #555;margin-top:4px;padding-top:4px;color:#ccc');
        ui.uses = {};
        USES.forEach(function (u) {
            var n = state.classes.filter(function (c) { return c.use === u[0]; }).reduce(function (a, c) { return a + c.n; }, 0);
            if (!n) return;
            var r = el('div', 'display:flex;gap:6px');
            r.appendChild(el('span', 'flex:1', u[1] + ' (' + n.toLocaleString('en') + ')'));
            var v = el('span', 'flex:none;font-variant-numeric:tabular-nums'); r.appendChild(v);
            ui.uses[u[0]] = v; uses.appendChild(r);
        });
        p.appendChild(uses);
        ui.hover = el('div', 'color:#ffd54f;margin-top:6px;min-height:1.4em'); p.appendChild(ui.hover);
        p.appendChild(el('div', 'color:#999;font-size:10px;margin-top:2px',
            'EPW Torino-Caselle TMYx 2011–2025 · EUReCA lighting schedules · times in Torino clock time'));
        ui.status = el('div', 'color:#ef9a9a'); p.appendChild(ui.status);
        document.body.appendChild(p);
        ui.panel = p;

        var clock = cesiumViewer.clock;
        function setSpeed() { clock.multiplier = parseFloat(ui.speed.value); }
        ui.play.addEventListener('click', function () {
            if (clock.shouldAnimate) { clock.shouldAnimate = false; }
            else { setSpeed(); clock.shouldAnimate = true; }
        });
        ui.speed.addEventListener('change', function () { if (clock.shouldAnimate) setSpeed(); });
        ui.jump.addEventListener('change', function () {
            if (ui.jump.value === '') return;
            clock.currentTime = Cesium.JulianDate.fromDate(new Date(localTimeOn(Cesium.JulianDate.toDate(clock.currentTime).getTime(), ui.jump.value)));
            ui.jump.value = '';
        });
        ui.toggle.addEventListener('change', function () {
            state.on = ui.toggle.checked;
            update(Cesium.JulianDate.toDate(clock.currentTime).getTime());
        });
        setInterval(function () { ui.play.textContent = clock.shouldAnimate ? '❚❚ pause' : '▶ play the day'; }, 300);
    }

    function localTimeOn(ms, hm) {  // the instant of hh:mm Torino clock time on the Torino date of ms
        var parts = new Intl.DateTimeFormat('en-CA', {timeZone: CFG.timeZone, year: 'numeric', month: '2-digit', day: '2-digit'})
            .format(new Date(ms)).split('-').map(Number);
        var h = parseInt(hm, 10), m = parseInt(hm.slice(3), 10);
        var guess = Date.UTC(parts[0], parts[1] - 1, parts[2], h, m);
        for (var k = 0; k < 2; k++) {  // correct for the zone offset (twice: summer time edges)
            var shown = new Intl.DateTimeFormat('en-GB', {timeZone: CFG.timeZone, hour: '2-digit', minute: '2-digit', hour12: false})
                .format(new Date(guess)).split(':').map(Number);
            guess -= ((shown[0] * 60 + shown[1]) - (h * 60 + m)) * 60e3;
        }
        return guess;
    }

    function setUpHover() {
        var handler = new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas), last = 0;
        handler.setInputAction(function (m) {
            var now = Date.now(); if (now - last < 80) return; last = now;
            var picked = cesiumViewer.scene.pick(m.endPosition), h = null;
            var e = picked && picked.id;
            if (e instanceof Cesium.Entity && /^b_\d+$/.test(String(e.name))) {
                var cls = state.bld.get(parseInt(e.name.slice(2), 10));
                if (cls) h = {name: e.name, cls: cls};
            }
            if ((h && h.name) !== (state.hover && state.hover.name)) { state.hover = h; updateHover(); }
        }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);
    }

    function findLayer() {
        if (!window.webMap || !webMap._layers) return null;
        return webMap._layers.find(function (l) { return String(l._url || '').indexOf(CFG.layer) >= 0; }) || null;
    }

    function fail(msg) {
        var p = el('div', 'position:absolute;left:12px;bottom:44px;z-index:999;padding:8px 12px;background:#422;color:#fcc;font:12px sans-serif;border-radius:6px');
        p.id = 'window-lights-panel'; p.textContent = 'Window lights: ' + msg; document.body.appendChild(p);
    }

    function start(layer) {
        state.layer = layer;
        function getJson(url) {
            return fetch(url).then(function (r) { if (!r.ok) throw new Error(url + ': ' + r.status + ' ' + r.statusText); return r.json(); });
        }
        Promise.all([getJson(CFG.gateway + '/dynamizer/appearance?lineage=' + encodeURIComponent(CFG.lineage)), getJson(CFG.classes)])
            .then(function (res) {
                state.classes = res[0].dynamizers.filter(function (d) { return d.dynamicData && d.dynamicData.points && d.dynamicData.points.length; })
                    .map(prepare);
                state.classes.forEach(function (c) { c.shader = makeShader(); state.byId.set(c.id, c); });
                Object.keys(res[1].classes).forEach(function (cls) {
                    res[1].classes[cls].forEach(function (n) { state.bld.set(n, cls); });
                });
                buildPanel();
                setUpHover();
                var lastMs = null;
                cesiumViewer.clock.onTick.addEventListener(function (clock) {
                    var ms = Cesium.JulianDate.toDate(clock.currentTime).getTime();
                    if (lastMs === null || Math.abs(ms - lastMs) >= 60e3) { lastMs = ms; update(ms); }
                });
                update(Cesium.JulianDate.toDate(cesiumViewer.clock.currentTime).getTime());
                sweep();
                setInterval(sweep, 400);
                cesiumViewer.dataSources.dataSourceAdded.addEventListener(function () { setTimeout(sweep, 50); });
            })
            .catch(function (e) { fail(e.message); });
        window.windowLights = {state: state, cfg: CFG, update: update, stateAt: stateAt, offsetInYear: offsetInYear,
                               sweep: sweep, localTimeOn: localTimeOn};
    }

    var tries = 0, timer = setInterval(function () {
        var layer = findLayer();
        if (layer && layer.layerId) { clearInterval(timer); start(layer); }
        else if (++tries > 240) { clearInterval(timer); console.warn('window-lights: no KML layer matching', CFG.layer); }
    }, 500);
})();
