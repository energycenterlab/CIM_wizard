/*
 * noi-lights.js: "Noi" (Luigi Stoisa, 1998), the Luci d'Artista Christmas lights of Via Garibaldi, lit red in the
 * 3DCityDB web client (TUM, Cesium), driven by their Dynamizer in 3DCityDB and the Cesium clock.
 *
 * Loaded after the client's script.js (uses its globals cesiumViewer and webMap).
 * - Reads the appearance Dynamizers of the arches from citydb_gateway
 *   (GET /dynamizer/appearance?lineage=dyn_luci_artista_noi), which follow the two Energy ADE schedules of
 *   SL_luci_artista (step series, ConstSucc, repeat every year):
 *   - DYN_noi_installed_tube (SCH_noi_installation): the arches are there from 20 Nov to 10 Feb; outside it
 *     the layer is hidden (the Dynamizer makes the materials fully transparent);
 *   - DYN_noi_light (SCH_noi_lighting): the tubes' emissiveColor is red while installed and night.
 * - Puts one CustomShader on the Noi layer (torino_noi_3dtiles, written by noi_to_3dtiles.py): the tubes
 *   (_NOI_TUBE = 1) glow and the halo ribbons along them (_NOI_GLOW >= 0) fade in while the light is on;
 *   frame and cables take a little of the red.
 * - Adds a line to the window-lights panel when there is one, else a small panel of its own.
 *
 * URL parameters (all optional):
 *   dyn_gateway   gateway base URL      (default http://130.192.238.11:8012/api/v1)
 *   noi_lineage   Dynamizer lineage     (default dyn_luci_artista_noi)
 *   noi_layer     text in the 3D Tiles layer URL (default torino_noi_3dtiles)
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        gateway: (qs.get('dyn_gateway') || 'http://130.192.238.11:8012/api/v1').replace(/\/$/, ''),
        lineage: qs.get('noi_lineage') || 'dyn_luci_artista_noi',
        layer: qs.get('noi_layer') || 'torino_noi_3dtiles',
        utcOffsetH: 1
    };
    var DAY = 864e5;
    var state = {pts: null, ipts: null, count: 0, tileset: null, shader: null, on: null, installed: null, ui: null,
                 dyn: null, rule: '', irule: ''};

    function srgbToLinear(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
    function offsetInYear(ms) {  // ms since 1 Jan 00:00 (UTC+1) of the clock's year, leap day folded
        var d = new Date(ms + CFG.utcOffsetH * 3600e3), y = d.getUTCFullYear();
        var off = d.getTime() - Date.UTC(y, 0, 1);
        var leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
        if (leap && off >= 59 * DAY) off = Math.max(59 * DAY - 1, off - DAY);
        return off;
    }
    function stateAt(off, pts) {  // ConstSucc: the last point at or before the time
        var p = pts || state.pts, lo = 0, hi = p.length - 1;
        if (off <= p[0].t) return p[0];
        while (lo < hi) { var mid = (lo + hi + 1) >> 1; if (p[mid].t <= off) lo = mid; else hi = mid - 1; }
        return p[lo];
    }

    function makeShader() {
        return new Cesium.CustomShader({
            uniforms: {
                u_light: {type: Cesium.UniformType.VEC3, value: new Cesium.Cartesian3(0, 0, 0)},
                u_on: {type: Cesium.UniformType.FLOAT, value: 0.0}
            },
            lightingModel: Cesium.LightingModel.PBR,
            fragmentShaderText: [
                'void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) {',
                '    float glow = fsInput.attributes.noi_glow;',
                '    float tube = fsInput.attributes.noi_tube;',
                '    if (glow >= 0.0) {',
                '        material.diffuse = vec3(0.0);',
                '        material.specular = vec3(0.0);',
                '        material.emissive = u_light * (0.45 + 0.55 * glow);',
                '        material.alpha = u_on * glow * glow * 0.8;',
                '    } else if (tube > 0.5) {',
                '        material.emissive += u_light * 3.0;',   // red with a hot orange core, as the photo
                '    } else {',
                '        material.emissive += u_light * 0.2;',   // frame and cables catch the red light
                '    }',
                '}'].join('\n')
        });
    }

    function update(ms) {
        if (!state.pts) return;
        var off = offsetInYear(ms), p = stateAt(off), on = p.state === 'on';
        var installed = !state.ipts || stateAt(off, state.ipts).state === 'installed';
        if (installed !== state.installed) {
            state.installed = installed;
            state.tileset.show = installed;
            cesiumViewer.scene.requestRender();
        }
        if (on !== state.on) {
            state.on = on;
            var lin = on ? p.rgb.map(srgbToLinear) : [0, 0, 0];
            state.shader.setUniform('u_light', new Cesium.Cartesian3(lin[0], lin[1], lin[2]));
            state.shader.setUniform('u_on', on ? 1.0 : 0.0);
            cesiumViewer.scene.requestRender();
        }
        if (state.ui) {
            state.ui.state.textContent = !installed ? 'not installed' : on ? 'lit' : 'off';
            state.ui.sw.style.background = !installed ? 'transparent' : on ? '#ff2a14' : '#555';
            state.ui.sw.style.borderStyle = installed ? 'solid' : 'dashed';
        }
    }

    function el(tag, style, text) { var e = document.createElement(tag); if (style) e.style.cssText = style; if (text) e.textContent = text; return e; }
    function buildUi() {
        var row = el('div', 'display:flex;align-items:center;gap:6px;border-top:1px solid #555;margin-top:4px;padding-top:4px');
        var sw = el('span', 'flex:none;width:14px;height:14px;border-radius:3px;border:1px solid #0008;background:#555');
        row.title = 'installed (' + state.idyn + '): ' + state.irule + '\nlit (' + state.dyn + '): ' + state.rule;
        row.id = 'noi-lights-row';
        row.appendChild(sw);
        row.appendChild(el('span', 'flex:1', 'Noi, Via Garibaldi (' + state.count + ' arches)'));
        var st = el('span', 'flex:none;color:#ccc'); row.appendChild(st);
        var host = document.querySelector('#window-lights-panel');
        if (host) {
            var after = document.querySelector('#window-lights-panel > div[title^="DYN_street_lamp"]');
            var hover = host.querySelector('div[style*="ffd54f"]');
            host.insertBefore(row, after ? after.nextSibling : (hover || null));
        } else {
            var p = el('div', 'position:absolute;left:12px;bottom:44px;z-index:999;width:260px;padding:8px 12px;' +
                'background:rgba(38,38,38,0.9);color:#eee;font:12px/1.4 sans-serif;border-radius:6px');
            p.id = 'noi-lights-panel';
            p.appendChild(el('div', 'font-weight:bold;margin-bottom:4px', 'Luci d\'Artista'));
            p.appendChild(row); document.body.appendChild(p);
        }
        state.ui = {row: row, sw: sw, state: st};
    }

    function findLayer() {
        if (!window.webMap || !webMap._layers) return null;
        return webMap._layers.find(function (l) { return l._tileset && String(l._url || '').indexOf(CFG.layer) >= 0; }) || null;
    }

    function start(layer) {
        state.tileset = layer._tileset;
        state.shader = makeShader();
        state.tileset.customShader = state.shader;
        fetch(CFG.gateway + '/dynamizer/appearance?lineage=' + encodeURIComponent(CFG.lineage))
            .then(function (r) { if (!r.ok) throw new Error(r.status + ' ' + r.statusText); return r.json(); })
            .then(function (b) {
                var by = function (attr, mat) {
                    return b.dynamizers.find(function (x) {
                        return x.target && x.target.attribute === attr && (!mat || x.target.gmlid === mat); }); };
                var d = by('emissiveColor'), di = by('transparency', 'mat_noi_tube');
                var pts = d.dynamicData.points, t0 = Date.parse(pts[0].time);
                state.dyn = d.gmlid;
                state.count = parseInt(d.attributes.archCount, 10) || 0;
                state.rule = d.attributes.rule || '';
                state.pts = pts.map(function (p) { return {t: Date.parse(p.time) - t0, state: p.comment, rgb: p.value}; });
                if (di) {
                    var ip = di.dynamicData.points, i0 = Date.parse(ip[0].time);
                    state.idyn = di.gmlid;
                    state.irule = di.attributes.rule || '';
                    state.ipts = ip.map(function (p) { return {t: Date.parse(p.time) - i0, state: p.comment}; });
                }
                state.pts.forEach(function (p) { if (p.state === 'on') state.onRgb = p.rgb; });
                state.pts.forEach(function (p) { if (p.state === 'off') p.rgb = state.onRgb; });  // keep the colour, u_on switches
                var tries = 0, t = setInterval(function () {  // wait for the window panel (and its street-lamp line)
                    var host = document.querySelector('#window-lights-panel');
                    var lamps = document.querySelector('#window-lights-panel > div[title^="DYN_street_lamp"]');
                    if ((host && (lamps || !window.streetLamps)) || ++tries > 30) {
                        clearInterval(t); buildUi(); state.on = null; state.installed = null; update(now());
                    }
                }, 300);
                var lastMs = null;
                cesiumViewer.clock.onTick.addEventListener(function (clock) {
                    var ms = Cesium.JulianDate.toDate(clock.currentTime).getTime();
                    if (lastMs === null || Math.abs(ms - lastMs) >= 60e3) { lastMs = ms; update(ms); }
                });
                update(now());
            })
            .catch(function (e) { console.warn('noi-lights: gateway', e); });
        window.noiLights = {state: state, cfg: CFG, update: update, stateAt: stateAt, offsetInYear: offsetInYear};
    }
    function now() { return Cesium.JulianDate.toDate(cesiumViewer.clock.currentTime).getTime(); }

    var tries = 0, timer = setInterval(function () {
        var layer = findLayer();
        if (layer && layer._tileset) { clearInterval(timer); start(layer); }
        else if (++tries > 240) { clearInterval(timer); console.warn('noi-lights: no 3D Tiles layer matching', CFG.layer); }
    }, 500);
})();
