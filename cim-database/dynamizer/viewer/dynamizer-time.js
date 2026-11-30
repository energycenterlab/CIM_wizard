/*
 * dynamizer-time.js: colour the thermal zones of a 3D Tiles layer in the 3DCityDB web client
 * (TUM, Cesium) by their Dynamizer time series, following the Cesium clock and timeline.
 *
 * Loaded after the client's script.js (uses its globals cesiumViewer and webMap). Values come from
 * citydb_gateway: GET /dynamizer/frames resolves zone -> Dynamizer -> SensorConnection -> cim_ts.
 * Geometry is never re-exported: only feature colours change.
 *
 * URL parameters (all optional):
 *   dyn_gateway   gateway base URL           (default http://130.192.238.11:8012/api/v1)
 *   dyn_building  building gml:id            (default: the Energy Center)
 *   dyn_layer     text in the 3D Tiles layer URL to colour (default energy_center)
 *   dyn_property  cim_ts property            (default air_temperature)
 *   dyn_min, dyn_max  fixed legend range
 *   dyn_utc_offset    hours for the time label (default 1 = EnergyPlus standard time, Torino)
 *   dyn_cycle     week = a clock time outside the run shows the run's same weekday and time of day,
 *                 within 3 days of the same date, wrapping at the year's end (so the 2025 run
 *                 plays along a 2026 clock); the
 *                 clock is then left as it is. A page can set the default with
 *                 window.dynamizerTimeDefaults = {cycle: 'week'} before this script.
 *   dayTime       (client's own) ISO time to open at, e.g. 2025-07-21T11:00:00Z
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        gateway: (qs.get('dyn_gateway') || 'http://130.192.238.11:8012/api/v1').replace(/\/$/, ''),
        building: qs.get('dyn_building') || 'bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6',
        layer: qs.get('dyn_layer') || 'energy_center',
        property: qs.get('dyn_property') || 'air_temperature',
        fixedMin: qs.has('dyn_min') ? parseFloat(qs.get('dyn_min')) : null,
        fixedMax: qs.has('dyn_max') ? parseFloat(qs.get('dyn_max')) : null,
        utcOffsetH: qs.has('dyn_utc_offset') ? parseFloat(qs.get('dyn_utc_offset')) : 1,
        cycle: qs.get('dyn_cycle') || ((window.dynamizerTimeDefaults || {}).cycle) || '',
        windowDays: 7,
        defaultTime: '2025-07-21T11:00:00Z'
    };
    var PALETTES = {
        temperature: ['#313695', '#4575b4', '#74add1', '#abd9e9', '#fee090', '#fdae61', '#f46d43', '#d73027', '#a50026'],
        heating: ['#fff5eb', '#fdd0a2', '#fdae6b', '#f16913', '#d94801', '#7f2704'],
        cooling: ['#f7fbff', '#c6dbef', '#9ecae1', '#4292c6', '#2171b5', '#08306b']
    };
    var NO_DATA = '#9e9e9e';

    var state = {
        on: true, alpha: 1.0, perArea: true,
        rangeMode: (CFG.fixedMin !== null && CFG.fixedMax !== null) ? 'custom' : (qs.get('dyn_range') || 'year'),
        layer: null, tileset: null, features: new Map(), area: new Map(),
        options: [], frames: null, timesMs: [], zoneIndex: new Map(), k: -1,
        loadingKey: null, range: [0, 1], hover: null
    };

    function isLoad(p) { return /ideal_/.test(p); }
    function paletteName(p) { return !isLoad(p) ? 'temperature' : (/heating/.test(p) ? 'heating' : 'cooling'); }
    function usePerArea() { return isLoad(CFG.property) && state.perArea; }
    function unitLabel() {
        var u = state.frames ? state.frames.uom : '';
        u = u === 'Cel' ? '°C' : u;
        return usePerArea() ? u + '/m²' : u;
    }

    function lerpHex(a, b, t) {
        var pa = parseInt(a.slice(1), 16), pb = parseInt(b.slice(1), 16);
        var r = Math.round(((pa >> 16) & 255) + (((pb >> 16) & 255) - ((pa >> 16) & 255)) * t);
        var g = Math.round(((pa >> 8) & 255) + (((pb >> 8) & 255) - ((pa >> 8) & 255)) * t);
        var bl = Math.round((pa & 255) + ((pb & 255) - (pa & 255)) * t);
        return '#' + ((1 << 24) + (r << 16) + (g << 8) + bl).toString(16).slice(1);
    }
    function colourHex(v) {
        if (v === null || v === undefined || isNaN(v)) return NO_DATA;
        if (/setpoint/.test(CFG.property) && v <= 0) return NO_DATA;  // 0 = no setpoint
        var stops = PALETTES[paletteName(CFG.property)];
        var t = (v - state.range[0]) / ((state.range[1] - state.range[0]) || 1);
        t = Math.max(0, Math.min(1, t)) * (stops.length - 1);
        var i = Math.min(Math.floor(t), stops.length - 2);
        return lerpHex(stops[i], stops[i + 1], t - i);
    }

    function zoneValue(gmlid) {
        var zi = state.zoneIndex.get(gmlid);
        if (zi === undefined || state.k < 0 || !state.frames) return null;
        var v = state.frames.values[zi][state.k];
        if (v === null) return null;
        if (usePerArea()) {
            var a = state.area.get(gmlid);
            return a ? v / a : null;
        }
        return v;
    }

    function windowRange() {  // min/max of the loaded window, per m2 when that is shown
        var f = state.frames, lo = Infinity, hi = -Infinity;
        f.zones.forEach(function (z, i) {
            var a = usePerArea() ? state.area.get(z) : 1;
            if (!a) return;
            f.values[i].forEach(function (v) {
                if (v === null || (/setpoint/.test(CFG.property) && v <= 0)) return;
                lo = Math.min(lo, v / a); hi = Math.max(hi, v / a);
            });
        });
        return isFinite(lo) ? [lo, hi > lo ? hi : lo + 1] : [0, 1];
    }

    function computeRange() {
        if (state.rangeMode === 'custom' && CFG.fixedMin !== null && CFG.fixedMax !== null) {
            state.range = [CFG.fixedMin, CFG.fixedMax]; return;
        }
        var f = state.frames;
        if (!f) return;
        if (state.rangeMode === 'week') {
            var w = windowRange();
            state.range = isLoad(CFG.property) ? [0, w[1]] : [Math.floor(w[0]), Math.ceil(w[1])];
            return;
        }
        if (!isLoad(CFG.property)) {
            var lo = f.run_range[0], hi = f.run_range[1];
            if (/setpoint/.test(CFG.property)) { lo = 10; hi = Math.max(hi, 30); }
            state.range = [Math.floor(lo), Math.ceil(hi)];
        } else if (!usePerArea()) {
            state.range = [0, f.run_range[1]];
        } else {  // W/m2: the server has no per-area run range, so use the loaded window
            state.range = [0, Math.ceil(windowRange()[1]) || 1];
        }
    }

    // ---------- features of the layer ----------
    function collectFeatures() {
        var map = new Map(), area = new Map();
        (function walk(tile) {
            var c = tile.content;
            if (c && c.featuresLength) {
                for (var i = 0; i < c.featuresLength; i++) {
                    var f = c.getFeature(i), id = f.getProperty('gmlid');
                    if (id === undefined || id === null) continue;
                    if (!map.has(id)) map.set(id, []);
                    map.get(id).push(f);
                    var a = f.getProperty('floor_area_m2');
                    if (a) area.set(id, a);
                }
            }
            (tile.children || []).forEach(walk);
        })(state.tileset.root);
        state.features = map;
        state.area = area;
    }

    function applyColours() {
        if (!state.tileset) return;
        var selected = (state.layer && state.layer._prevSelectedFeatures) || [];
        state.features.forEach(function (feats, gmlid) {
            var colour = state.on
                ? Cesium.Color.fromCssColorString(colourHex(zoneValue(gmlid))).withAlpha(state.alpha)
                : Cesium.Color.WHITE;
            feats.forEach(function (f) {
                if (selected.indexOf(f) >= 0) return;  // keep the client's highlight
                if (!Cesium.Color.equals(f.color, colour)) f.color = colour;
            });
        });
        state.tileset.colorBlendMode = state.on ? Cesium.Cesium3DTileColorBlendMode.REPLACE
                                                : Cesium.Cesium3DTileColorBlendMode.HIGHLIGHT;
    }

    // ---------- data ----------
    function getJSON(path, params) {
        var url = CFG.gateway + path + '?' + new URLSearchParams(params).toString();
        return fetch(url).then(function (r) {
            if (!r.ok) return r.json().then(function (b) { throw new Error(b.detail || r.statusText); });
            return r.json();
        });
    }

    function utcDayStart(ms) { var d = new Date(ms); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()); }

    function ensureWindow(tMs) {
        var ts = state.timesMs;
        if (state.frames && ts.length && tMs > ts[0] - 900e3 && tMs <= ts[ts.length - 1]) return Promise.resolve(true);
        var from = utcDayStart(tMs - 1);
        var key = CFG.property + '|' + from;
        if (state.loadingKey === key) return Promise.resolve(false);
        state.loadingKey = key;
        setStatus('loading ' + CFG.property + ' …');
        return getJSON('/dynamizer/frames', {
            building: CFG.building, property: CFG.property,
            from: new Date(from).toISOString(), to: new Date(from + CFG.windowDays * 864e5).toISOString()
        }).then(function (f) {
            if (state.loadingKey !== key) return false;  // superseded
            state.frames = f;
            state.timesMs = f.times.map(function (s) { return Date.parse(s); });
            state.zoneIndex = new Map(f.zones.map(function (z, i) { return [z, i]; }));
            state.k = -1;
            state.loadingKey = null;
            computeRange();
            drawLegend();
            setStatus('');
            return true;
        }).catch(function (e) { state.loadingKey = null; setStatus('error: ' + e.message); return false; });
    }

    var WEEK = 7 * 864e5;
    function runTime(tMs) {  // dyn_cycle=week: the run's same weekday and time of day nearest the same date
        var span = state.runSpan;
        if (CFG.cycle !== 'week' || !span || (tMs > span[0] - 900e3 && tMs <= span[1])) return tMs;
        var off = CFG.utcOffsetH * 3600e3, d = new Date(tMs + off);
        var runYear = new Date(span[0] - 900e3 + off).getUTCFullYear();
        var sameDate = Date.UTC(runYear, d.getUTCMonth(), d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes(),
                                d.getUTCSeconds(), d.getUTCMilliseconds()) - off;
        var m = tMs + Math.round((sameDate - tMs) / WEEK) * WEEK;
        if (m > span[1]) m -= 52 * WEEK;               // past the run's end: wrap to its start (the year repeats)
        else if (m <= span[0] - 900e3) m += 52 * WEEK;
        while (m > span[1]) m -= WEEK;
        while (m <= span[0] - 900e3) m += WEEK;
        return m;
    }

    function indexAt(tMs) {  // first time >= t (each time is the end of its interval)
        var a = state.timesMs, lo = 0, hi = a.length - 1;
        if (!a.length || tMs > a[hi] || tMs <= a[0] - 900e3) return -1;
        while (lo < hi) { var mid = (lo + hi) >> 1; if (a[mid] < tMs) lo = mid + 1; else hi = mid; }
        return lo;
    }

    function onTick(clock) {
        if (!state.tileset || !state.on) return;
        var clockMs = Cesium.JulianDate.toDate(clock.currentTime).getTime(), tMs = runTime(clockMs);
        state.clockMs = clockMs; state.runMs = tMs;
        var span = state.runSpan;
        if (span && (tMs <= span[0] - 900e3 || tMs > span[1])) {
            if (state.k !== -2) { state.k = -2; applyColours(); setTime(tMs, 'outside the run ' + span.map(fmtDay).join(' – ')); }
            return;
        }
        ensureWindow(tMs).then(function (ready) {
            if (!ready) return;
            var k = indexAt(tMs);
            if (k !== state.k) { state.k = k; applyColours(); setTime(tMs); updateHover(); }
            else if (ui.cycle && tMs !== clockMs && ui.cycle.dataset.ms !== String(tMs)) setTime(tMs);
        });
    }

    // ---------- UI ----------
    var ui = {};
    function el(tag, style, text) { var e = document.createElement(tag); if (style) e.style.cssText = style; if (text) e.textContent = text; return e; }
    function fmt(ms, withDate) {
        var d = new Date(ms + CFG.utcOffsetH * 3600e3).toISOString();
        return (withDate ? d.slice(0, 10) + ' ' : '') + d.slice(11, 16);
    }
    function fmtDay(ms) { return new Date(ms + CFG.utcOffsetH * 3600e3).toISOString().slice(0, 10); }
    function setStatus(s) { if (ui.status) ui.status.textContent = s; }
    function setTime(tMs, note) {
        if (!ui.time) return;
        var tz = 'UTC' + (CFG.utcOffsetH >= 0 ? '+' : '') + CFG.utcOffsetH;
        if (note) { ui.time.textContent = fmt(tMs, true) + ' ' + tz + ' · ' + note; return; }
        var end = state.timesMs[state.k];
        ui.time.textContent = fmt(tMs, true) + ' ' + tz + '  (interval ' + fmt(end - 900e3) + '–' + fmt(end) + ')';
        if (ui.cycle) {
            var mapped = state.clockMs !== undefined && tMs !== state.clockMs;
            ui.cycle.dataset.ms = String(tMs);
            ui.cycle.textContent = mapped ? 'run day ' + new Date(tMs + CFG.utcOffsetH * 3600e3).toLocaleDateString('en-GB',
                {timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric'}) +
                ': same weekday and time as the clock' : '';
            ui.cycle.style.display = mapped ? '' : 'none';
        }
    }
    function drawLegend() {
        var c = ui.legend, ctx = c.getContext('2d'), stops = PALETTES[paletteName(CFG.property)];
        var g = ctx.createLinearGradient(0, 0, c.width, 0);
        stops.forEach(function (s, i) { g.addColorStop(i / (stops.length - 1), s); });
        ctx.fillStyle = g; ctx.fillRect(0, 0, c.width, c.height);
        var dec = state.range[1] - state.range[0] < 10 ? 1 : 0;
        ui.min.textContent = state.range[0].toFixed(dec) + ' ' + unitLabel();
        ui.max.textContent = state.range[1].toFixed(dec) + ' ' + unitLabel();
        if (state.rangeMode !== 'custom') { ui.rmin.value = state.range[0].toFixed(dec); ui.rmax.value = state.range[1].toFixed(dec); }
        ui.perAreaRow.style.display = isLoad(CFG.property) ? '' : 'none';
    }
    function updateHover() {
        if (!ui.hover) return;
        if (!state.hover) { ui.hover.textContent = 'hover a zone for its value'; return; }
        var v = zoneValue(state.hover);
        ui.hover.textContent = state.hover + ': ' + (v === null ? 'no data' : v.toFixed(isLoad(CFG.property) ? 1 : 2) + ' ' + unitLabel());
    }

    function buildPanel() {
        var p = el('div', 'position:absolute;right:12px;bottom:44px;z-index:999;width:300px;padding:10px 12px;' +
            'background:rgba(38,38,38,0.88);color:#eee;font:12px/1.45 sans-serif;border-radius:6px;box-shadow:0 1px 6px #0008');
        p.id = 'dynamizer-time-panel';
        var title = el('div', 'font-weight:bold;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center');
        title.appendChild(el('span', '', 'Thermal zones · Dynamizer'));
        ui.toggle = el('input'); ui.toggle.type = 'checkbox'; ui.toggle.checked = true; ui.toggle.title = 'colour on/off';
        title.appendChild(ui.toggle); p.appendChild(title);
        ui.select = el('select', 'width:100%;margin-bottom:6px;background:#333;color:#eee;border:1px solid #555');
        p.appendChild(ui.select);
        ui.perAreaRow = el('label', 'display:block;margin-bottom:4px');
        ui.perArea = el('input'); ui.perArea.type = 'checkbox'; ui.perArea.checked = true;
        ui.perAreaRow.appendChild(ui.perArea); ui.perAreaRow.appendChild(document.createTextNode(' per m² of zone floor area'));
        p.appendChild(ui.perAreaRow);
        ui.legend = el('canvas', 'width:100%;height:12px;display:block;border-radius:2px'); ui.legend.width = 276; ui.legend.height = 12;
        p.appendChild(ui.legend);
        var lab = el('div', 'display:flex;justify-content:space-between;margin-bottom:4px');
        ui.min = el('span'); ui.max = el('span'); lab.appendChild(ui.min); lab.appendChild(ui.max); p.appendChild(lab);
        var rr = el('div', 'display:flex;align-items:center;gap:4px;margin-bottom:4px');
        rr.appendChild(document.createTextNode('range'));
        ui.rangeMode = el('select', 'background:#333;color:#eee;border:1px solid #555');
        [['year', 'whole run'], ['week', 'this week'], ['custom', 'custom']].forEach(function (o) {
            var e = el('option', '', o[1]); e.value = o[0]; ui.rangeMode.appendChild(e);
        });
        ui.rangeMode.value = state.rangeMode;
        ui.rmin = el('input', 'width:52px;background:#333;color:#eee;border:1px solid #555'); ui.rmin.type = 'number'; ui.rmin.step = 'any';
        ui.rmax = el('input', 'width:52px;background:#333;color:#eee;border:1px solid #555'); ui.rmax.type = 'number'; ui.rmax.step = 'any';
        rr.appendChild(ui.rangeMode); rr.appendChild(ui.rmin); rr.appendChild(ui.rmax); p.appendChild(rr);
        ui.time = el('div', 'font-variant-numeric:tabular-nums'); p.appendChild(ui.time);
        if (CFG.cycle === 'week') { ui.cycle = el('div', 'color:#aaa;font-size:11px'); p.appendChild(ui.cycle); }
        ui.hover = el('div', 'color:#ffd54f;font-variant-numeric:tabular-nums'); p.appendChild(ui.hover);
        var op = el('label', 'display:flex;align-items:center;gap:6px;margin-top:4px');
        op.appendChild(document.createTextNode('opacity'));
        ui.alpha = el('input', 'flex:1'); ui.alpha.type = 'range'; ui.alpha.min = '0.2'; ui.alpha.max = '1'; ui.alpha.step = '0.05'; ui.alpha.value = '1';
        op.appendChild(ui.alpha); p.appendChild(op);
        ui.status = el('div', 'color:#ef9a9a'); p.appendChild(ui.status);
        document.body.appendChild(p);

        ui.toggle.addEventListener('change', function () { state.on = ui.toggle.checked; state.k = -1; applyColours(); onTick(cesiumViewer.clock); });
        ui.alpha.addEventListener('input', function () { state.alpha = parseFloat(ui.alpha.value); applyColours(); });
        ui.perArea.addEventListener('change', function () { state.perArea = ui.perArea.checked; computeRange(); drawLegend(); applyColours(); updateHover(); });
        function rangeChanged() {
            state.rangeMode = ui.rangeMode.value;
            if (state.rangeMode === 'custom') {
                CFG.fixedMin = parseFloat(ui.rmin.value); CFG.fixedMax = parseFloat(ui.rmax.value);
                if (isNaN(CFG.fixedMin) || isNaN(CFG.fixedMax) || CFG.fixedMax <= CFG.fixedMin) return;
            }
            computeRange(); drawLegend(); applyColours();
        }
        ui.rangeMode.addEventListener('change', rangeChanged);
        ui.rmin.addEventListener('change', function () { ui.rangeMode.value = 'custom'; rangeChanged(); });
        ui.rmax.addEventListener('change', function () { ui.rangeMode.value = 'custom'; rangeChanged(); });
        ui.select.addEventListener('change', function () {
            CFG.property = ui.select.value; state.frames = null; state.timesMs = []; state.k = -1;
            onTick(cesiumViewer.clock);
        });
    }

    function fillOptions(opts) {
        state.options = opts;
        ui.select.innerHTML = '';
        opts.forEach(function (o) {
            var e = el('option', '', o.property.replace(/_/g, ' ') + ' [' + (o.uom === 'Cel' ? '°C' : o.uom) + '] · ' + o.zones + ' zones');
            e.value = o.property; ui.select.appendChild(e);
        });
        if (!opts.some(function (o) { return o.property === CFG.property; })) CFG.property = opts[0].property;
        ui.select.value = CFG.property;
        var o = opts.find(function (x) { return x.property === CFG.property; });
        state.runSpan = [Date.parse(o.first), Date.parse(o.last)];
    }

    function setUpClock() {
        if (CFG.cycle === 'week') return;  // any clock time maps into the run; leave the clock to the page
        var clock = cesiumViewer.clock, span = state.runSpan;
        var t = Cesium.JulianDate.toDate(clock.currentTime).getTime();
        clock.startTime = Cesium.JulianDate.fromDate(new Date(span[0] - 900e3));
        clock.stopTime = Cesium.JulianDate.fromDate(new Date(span[1]));
        clock.clockRange = Cesium.ClockRange.LOOP_STOP;
        if (t <= span[0] - 900e3 || t > span[1]) {  // not opened with a dayTime inside the run
            clock.currentTime = Cesium.JulianDate.fromIso8601(CFG.defaultTime);
            clock.shouldAnimate = false;
        }
        if (clock.multiplier === 1) clock.multiplier = 900;  // one 15-minute step per second
        var now = clock.currentTime;
        cesiumViewer.timeline.zoomTo(Cesium.JulianDate.addHours(now, -12, new Cesium.JulianDate()),
                                     Cesium.JulianDate.addHours(now, 12, new Cesium.JulianDate()));
        cesiumViewer.timeline.updateFromClock();
    }

    function setUpHover() {
        var handler = new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas), last = 0;
        handler.setInputAction(function (m) {
            var now = Date.now(); if (now - last < 80) return; last = now;
            var picked = cesiumViewer.scene.pick(m.endPosition);
            var id = (picked instanceof Cesium.Cesium3DTileFeature && picked.tileset === state.tileset) ? picked.getProperty('gmlid') : null;
            if (id !== state.hover) { state.hover = id; updateHover(); }
        }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);
    }

    function findLayer() {
        if (!window.webMap || !webMap._layers) return null;
        return webMap._layers.find(function (l) { return l._tileset && String(l._url || '').indexOf(CFG.layer) >= 0; }) || null;
    }

    function start(layer) {
        state.layer = layer; state.tileset = layer._tileset;
        collectFeatures();
        state.tileset.tileLoad.addEventListener(function () { collectFeatures(); state.k = -1; });
        buildPanel();
        setUpHover();
        getJSON('/dynamizer/frames/options', { building: CFG.building }).then(function (b) {
            fillOptions(b.options);
            setUpClock();
            cesiumViewer.clock.onTick.addEventListener(onTick);
            setInterval(function () { if (state.k >= 0) applyColours(); }, 1000);  // re-apply after (de)selection
            onTick(cesiumViewer.clock);
        }).catch(function (e) { setStatus('gateway: ' + e.message); });
        window.dynamizerTime = { state: state, cfg: CFG, apply: applyColours, runTime: runTime };  // for debugging / tests
    }

    var tries = 0, timer = setInterval(function () {
        var layer = findLayer();
        if (layer && layer._tileset && layer._tileset.root) { clearInterval(timer); start(layer); }
        else if (++tries > 240) { clearInterval(timer); console.warn('dynamizer-time: no 3D Tiles layer matching', CFG.layer); }
    }, 500);
})();
