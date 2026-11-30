/*
 * tree-phenology.js: seasonal crown colours of the Torino street trees in the 3DCityDB web client
 * (TUM, Cesium), driven by the Dynamizer ADE objects in 3DCityDB and the Cesium clock.
 *
 * Loaded after the client's script.js (uses its globals cesiumViewer and webMap).
 * - Reads every appearance Dynamizer of the tree run from citydb_gateway
 *   (GET /dynamizer/appearance?lineage=dyn_tree_phenology_torino): one per crown colour class,
 *   each changing the diffuseColor of the class material mat_leaf_<class> over the year.
 * - Interpolates each class colour at the clock date (the calendars repeat every year, cycle P1Y)
 *   and styles the instanced tree layer (torino_trees_3dtiles) by its crown_colour_class property.
 *   Trunks have no feature id, so they keep their brown.
 * Geometry is never re-exported: only the style changes with time.
 *
 * URL parameters (all optional):
 *   dyn_gateway   gateway base URL    (default http://130.192.238.11:8012/api/v1)
 *   tree_lineage  Dynamizer lineage   (default dyn_tree_phenology_torino)
 *   tree_layer    text in the 3D Tiles layer URL (default torino_trees_3dtiles)
 *   tree_speed    play speed in days per second (default 2)
 *   dayTime       (client's own) ISO time to open at; default: now
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        gateway: (qs.get('dyn_gateway') || 'http://130.192.238.11:8012/api/v1').replace(/\/$/, ''),
        lineage: qs.get('tree_lineage') || 'dyn_tree_phenology_torino',
        layer: qs.get('tree_layer') || 'torino_trees_3dtiles',
        speed: parseFloat(qs.get('tree_speed') || '2'),
        utcOffsetH: 1
    };
    var HABITS = ['deciduous broadleaf', 'deciduous conifer', 'evergreen conifer', 'evergreen broadleaf', 'palm'];
    var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    var DAY = 864e5;

    var state = {
        on: true, classes: [], byId: new Map(), current: new Map(), key: '', isolate: null,
        layer: null, tileset: null, hover: null, lastStyle: 0, pending: false
    };

    // ---------- colour calendars ----------
    function hexOf(rgb) {
        return '#' + rgb.map(function (c) { return ('0' + Math.round(Math.max(0, Math.min(1, c)) * 255).toString(16)).slice(-2); }).join('');
    }
    function prepare(d) {  // Dynamizer -> {id, label, habit, n, pts: [{t: day of cycle, rgb, phase}]}
        var pts = d.dynamicData.points, t0 = Date.parse(pts[0].time);
        return {
            id: d.attributes.colourClass, label: d.attributes.label, habit: d.attributes.leafHabit,
            n: parseInt(d.attributes.treeCount, 10) || 0, gmlid: d.gmlid, material: d.target && d.target.gmlid,
            span: (Date.parse(pts[pts.length - 1].time) - t0) / DAY,
            pts: pts.map(function (p) { return {t: (Date.parse(p.time) - t0) / DAY, rgb: p.value, phase: p.comment}; })
        };
    }
    function dayOfCycle(ms) {  // days since 1 Jan (local UTC+1) of the clock's year, leap day folded
        var d = new Date(ms + CFG.utcOffsetH * 3600e3), y = d.getUTCFullYear();
        var doy = (d.getTime() - Date.UTC(y, 0, 1)) / DAY;
        var leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
        if (leap && doy >= 59) doy = Math.max(58.999, doy - 1);
        return doy;
    }
    function colourAt(c, doy) {
        var p = c.pts, t = doy % c.span;
        for (var i = 0; i < p.length - 1; i++) {
            if (t >= p[i].t && t <= p[i + 1].t) {
                var f = (t - p[i].t) / ((p[i + 1].t - p[i].t) || 1);
                return {hex: hexOf(p[i].rgb.map(function (a, k) { return a + (p[i + 1].rgb[k] - a) * f; })),
                        phase: f < 0.5 ? p[i].phase : p[i + 1].phase};  // phase of the nearer keyframe
            }
        }
        return {hex: hexOf(p[p.length - 1].rgb), phase: p[p.length - 1].phase};
    }

    // ---------- styling ----------
    function applyStyle(force) {
        if (!state.tileset) return;
        if (!state.on) {
            if (state.tileset.style) state.tileset.style = undefined;
            state.key = '';
            return;
        }
        var key = state.classes.map(function (c) { return state.current.get(c.id).hex; }).join('') + '|' + state.isolate;
        if (key === state.key && !force) return;
        var now = Date.now();
        if (!force && now - state.lastStyle < 200) {  // at most 5 restyles per second while playing
            if (!state.pending) { state.pending = true; setTimeout(function () { state.pending = false; applyStyle(); }, 220); }
            return;
        }
        state.lastStyle = now; state.key = key;
        var cond = state.classes.map(function (c) {
            return ["${crown_colour_class} === '" + c.id + "'", "color('" + state.current.get(c.id).hex + "')"];
        });
        cond.push(['true', "color('#ffffff')"]);
        var style = {color: {conditions: cond}};
        if (state.isolate) style.show = "${crown_colour_class} === '" + state.isolate + "'";
        state.tileset.style = new Cesium.Cesium3DTileStyle(style);
        state.tileset.colorBlendMode = Cesium.Cesium3DTileColorBlendMode.REPLACE;
    }

    function update(ms) {
        var doy = dayOfCycle(ms);
        state.classes.forEach(function (c) { state.current.set(c.id, colourAt(c, doy)); });
        applyStyle();
        drawLegend(ms);
        updateHover();
    }

    // ---------- UI ----------
    var ui = {};
    function el(tag, style, text) { var e = document.createElement(tag); if (style) e.style.cssText = style; if (text) e.textContent = text; return e; }
    function season(ms) {
        var m = new Date(ms + CFG.utcOffsetH * 3600e3).getUTCMonth();
        return ['winter', 'winter', 'spring', 'spring', 'spring', 'summer', 'summer', 'summer', 'autumn', 'autumn', 'autumn', 'winter'][m];
    }
    function fmtDate(ms) {
        var d = new Date(ms + CFG.utcOffsetH * 3600e3);
        return d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear();
    }
    function drawLegend(ms) {
        if (!ui.legend) return;
        ui.date.textContent = fmtDate(ms) + ' · ' + season(ms);
        state.classes.forEach(function (c) {
            var row = ui.rows.get(c.id), cur = state.current.get(c.id);
            row.sw.style.background = cur.hex;
            row.phase.textContent = cur.phase;
            row.el.style.opacity = (!state.isolate || state.isolate === c.id) ? '1' : '0.45';
        });
    }
    function updateHover() {
        if (!ui.hover) return;
        var f = state.hover;
        if (!f) { ui.hover.textContent = 'hover a tree for its species and colour'; return; }
        var c = state.byId.get(f.cls), cur = state.current.get(f.cls);
        ui.hover.textContent = f.species + ' · ' + (c ? c.label : f.cls) + ' · ' + (cur ? cur.phase + ' ' + cur.hex : '');
    }

    function buildPanel() {
        var p = el('div', 'position:absolute;right:12px;bottom:44px;z-index:999;width:330px;padding:10px 12px;' +
            'background:rgba(38,38,38,0.9);color:#eee;font:12px/1.4 sans-serif;border-radius:6px;box-shadow:0 1px 6px #0008');
        p.id = 'tree-phenology-panel';
        var title = el('div', 'font-weight:bold;display:flex;justify-content:space-between;align-items:center');
        title.appendChild(el('span', '', 'Street trees · seasonal colour (Dynamizer)'));
        ui.toggle = el('input'); ui.toggle.type = 'checkbox'; ui.toggle.checked = true; ui.toggle.title = 'season colours on/off';
        title.appendChild(ui.toggle); p.appendChild(title);
        ui.date = el('div', 'font-size:14px;margin:4px 0 6px;font-variant-numeric:tabular-nums'); p.appendChild(ui.date);
        var ctl = el('div', 'display:flex;gap:6px;align-items:center;margin-bottom:6px');
        ui.play = el('button', 'background:#555;color:#eee;border:1px solid #777;border-radius:3px;padding:1px 8px;cursor:pointer', '▶ play the year');
        ui.speed = el('select', 'background:#333;color:#eee;border:1px solid #555');
        [[1, '1 day/s'], [2, '2 days/s'], [7, '1 week/s'], [30, '1 month/s']].forEach(function (o) {
            var e = el('option', '', o[1]); e.value = o[0]; ui.speed.appendChild(e);
        });
        ui.speed.value = String([1, 2, 7, 30].indexOf(CFG.speed) >= 0 ? CFG.speed : 2);
        ui.month = el('select', 'background:#333;color:#eee;border:1px solid #555');
        var m0 = el('option', '', 'jump to …'); m0.value = ''; ui.month.appendChild(m0);
        MONTHS.forEach(function (m, i) { var e = el('option', '', '15 ' + m); e.value = i; ui.month.appendChild(e); });
        ctl.appendChild(ui.play); ctl.appendChild(ui.speed); ctl.appendChild(ui.month); p.appendChild(ctl);
        ui.legend = el('div', 'max-height:38vh;overflow-y:auto;border-top:1px solid #555;padding-top:4px');
        ui.rows = new Map();
        HABITS.forEach(function (h) {
            var cs = state.classes.filter(function (c) { return c.habit === h; });
            if (!cs.length) return;
            ui.legend.appendChild(el('div', 'color:#aaa;margin:4px 0 2px;text-transform:uppercase;font-size:10px;letter-spacing:.05em', h));
            cs.forEach(function (c) {
                var r = el('div', 'display:flex;align-items:center;gap:6px;cursor:pointer;padding:1px 0');
                r.title = c.gmlid + ' → ' + c.material + ' (click: show only these trees)';
                var sw = el('span', 'flex:none;width:14px;height:14px;border-radius:3px;border:1px solid #0006');
                var lab = el('span', 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap', c.label);
                var n = el('span', 'flex:none;color:#aaa;font-variant-numeric:tabular-nums', c.n.toLocaleString('en'));
                var ph = el('span', 'flex:none;width:86px;color:#ccc;text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis');
                r.appendChild(sw); r.appendChild(lab); r.appendChild(n); r.appendChild(ph);
                r.addEventListener('click', function () {
                    state.isolate = state.isolate === c.id ? null : c.id;
                    applyStyle(true); drawLegend(Cesium.JulianDate.toDate(cesiumViewer.clock.currentTime).getTime());
                });
                ui.rows.set(c.id, {el: r, sw: sw, phase: ph});
                ui.legend.appendChild(r);
            });
        });
        p.appendChild(ui.legend);
        ui.hover = el('div', 'color:#ffd54f;margin-top:6px;min-height:1.4em'); p.appendChild(ui.hover);
        ui.status = el('div', 'color:#ef9a9a'); p.appendChild(ui.status);
        document.body.appendChild(p);

        var clock = cesiumViewer.clock;
        function setSpeed() { clock.multiplier = parseFloat(ui.speed.value) * 86400; }
        ui.play.addEventListener('click', function () {
            if (clock.shouldAnimate) { clock.shouldAnimate = false; }
            else { setSpeed(); clock.shouldAnimate = true; }
        });
        ui.speed.addEventListener('change', function () { if (clock.shouldAnimate) setSpeed(); });
        ui.month.addEventListener('change', function () {
            if (ui.month.value === '') return;
            var y = new Date(Cesium.JulianDate.toDate(clock.currentTime).getTime() + CFG.utcOffsetH * 3600e3).getUTCFullYear();
            clock.currentTime = Cesium.JulianDate.fromDate(new Date(Date.UTC(y, +ui.month.value, 15, 12 - CFG.utcOffsetH)));
            ui.month.value = '';
        });
        ui.toggle.addEventListener('change', function () { state.on = ui.toggle.checked; applyStyle(true); });
        setInterval(function () { ui.play.textContent = clock.shouldAnimate ? '❚❚ pause' : '▶ play the year'; }, 300);
    }

    function setUpClock() {
        var clock = cesiumViewer.clock;
        var t = Cesium.JulianDate.toDate(clock.currentTime).getTime();
        var y = new Date(t + CFG.utcOffsetH * 3600e3).getUTCFullYear();
        clock.startTime = Cesium.JulianDate.fromDate(new Date(Date.UTC(y, 0, 1) - CFG.utcOffsetH * 3600e3));
        clock.stopTime = Cesium.JulianDate.fromDate(new Date(Date.UTC(y + 1, 0, 1) - CFG.utcOffsetH * 3600e3));
        clock.clockRange = Cesium.ClockRange.LOOP_STOP;
        if (cesiumViewer.timeline) {
            cesiumViewer.timeline.zoomTo(clock.startTime, clock.stopTime);
            cesiumViewer.timeline.updateFromClock();
        }
    }

    function setUpHover() {
        var handler = new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas), last = 0;
        handler.setInputAction(function (m) {
            var now = Date.now(); if (now - last < 80) return; last = now;
            var picked = cesiumViewer.scene.pick(m.endPosition), f = null;
            if (picked instanceof Cesium.Cesium3DTileFeature && picked.tileset === state.tileset) {
                f = {gmlid: picked.getProperty('gmlid'), species: picked.getProperty('species'),
                     cls: picked.getProperty('crown_colour_class')};
            }
            if ((f && f.gmlid) !== (state.hover && state.hover.gmlid)) { state.hover = f; updateHover(); }
        }, Cesium.ScreenSpaceEventType.MOUSE_MOVE);
    }

    function findLayer() {
        if (!window.webMap || !webMap._layers) return null;
        return webMap._layers.find(function (l) { return l._tileset && String(l._url || '').indexOf(CFG.layer) >= 0; }) || null;
    }

    function start(layer) {
        state.layer = layer; state.tileset = layer._tileset;
        // The sky's image-based light washes flat crown colours out to pastels; keep a little
        // diffuse sky light and no specular so the crowns show the Dynamizer colours.
        state.tileset.imageBasedLighting.imageBasedLightingFactor = new Cesium.Cartesian2(0.2, 0.0);
        fetch(CFG.gateway + '/dynamizer/appearance?lineage=' + encodeURIComponent(CFG.lineage))
            .then(function (r) { if (!r.ok) throw new Error(r.status + ' ' + r.statusText); return r.json(); })
            .then(function (b) {
                state.classes = b.dynamizers.filter(function (d) { return d.dynamicData && d.dynamicData.points && d.dynamicData.points.length; })
                    .map(prepare).sort(function (a, c) { return c.n - a.n; });
                state.classes.forEach(function (c) { state.byId.set(c.id, c); });
                buildPanel();
                setUpClock();
                setUpHover();
                var lastMs = null;
                cesiumViewer.clock.onTick.addEventListener(function (clock) {
                    var ms = Cesium.JulianDate.toDate(clock.currentTime).getTime();
                    if (lastMs === null || Math.abs(ms - lastMs) >= 3 * 3600e3) { lastMs = ms; update(ms); }
                });
                update(Cesium.JulianDate.toDate(cesiumViewer.clock.currentTime).getTime());
            })
            .catch(function (e) {
                buildPanelError('gateway: ' + e.message);
            });
        window.treePhenology = {state: state, cfg: CFG, colourAt: colourAt, dayOfCycle: dayOfCycle, update: update};
    }
    function buildPanelError(msg) {
        var p = el('div', 'position:absolute;right:12px;bottom:44px;z-index:999;padding:8px 12px;background:#422;color:#fcc;font:12px sans-serif;border-radius:6px');
        p.id = 'tree-phenology-panel'; p.textContent = 'Tree colours: ' + msg; document.body.appendChild(p);
    }

    var tries = 0, timer = setInterval(function () {
        var layer = findLayer();
        if (layer && layer._tileset) { clearInterval(timer); start(layer); }
        else if (++tries > 240) { clearInterval(timer); console.warn('tree-phenology: no 3D Tiles layer matching', CFG.layer); }
    }, 500);
})();
