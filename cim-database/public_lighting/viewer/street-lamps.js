/*
 * street-lamps.js: Torino street lamps that light up from dusk to dawn in the 3DCityDB web client (TUM, Cesium),
 * driven by the lamp Dynamizer in 3DCityDB and the Cesium clock.
 *
 * Loaded after the client's script.js (uses its globals cesiumViewer and webMap).
 * - Reads the appearance Dynamizer of the lamps from citydb_gateway
 *   (GET /dynamizer/appearance?lineage=dyn_street_lamps_torino): DYN_street_lamp_light changes the
 *   emissiveColor of the lamp-head material over the year, on while the Torino EPW says it is dark
 *   (daylight illuminance below 1,000 lx), off otherwise (step series, ConstSucc).
 * - Puts one CustomShader on the instanced lamp layer (torino_street_lamps_3dtiles, written by
 *   lamps_to_3dtiles.py): lamp heads (_LAMP_HEAD = 1) glow and the light pools on the ground
 *   (_LAMP_POOL >= 0) fade in while the light is on; poles are untouched.
 * - Adds a line to the window-lights panel when there is one, else a small panel of its own.
 *
 * URL parameters (all optional):
 *   dyn_gateway   gateway base URL      (default http://130.192.238.11:8012/api/v1)
 *   lamp_lineage  Dynamizer lineage     (default dyn_street_lamps_torino)
 *   lamp_layer    text in the 3D Tiles layer URL (default torino_street_lamps_3dtiles)
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        gateway: (qs.get('dyn_gateway') || 'http://130.192.238.11:8012/api/v1').replace(/\/$/, ''),
        lineage: qs.get('lamp_lineage') || 'dyn_street_lamps_torino',
        layer: qs.get('lamp_layer') || 'torino_street_lamps_3dtiles',
        utcOffsetH: 1
    };
    var DAY = 864e5;
    var state = {pts: null, count: 0, tileset: null, shader: null, on: null, ui: null, dyn: null};

    function srgbToLinear(c) { return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
    function offsetInYear(ms) {  // ms since 1 Jan 00:00 (UTC+1) of the clock's year, leap day folded
        var d = new Date(ms + CFG.utcOffsetH * 3600e3), y = d.getUTCFullYear();
        var off = d.getTime() - Date.UTC(y, 0, 1);
        var leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
        if (leap && off >= 59 * DAY) off = Math.max(59 * DAY - 1, off - DAY);
        return off;
    }
    function stateAt(off) {  // ConstSucc: the last point at or before the time
        var p = state.pts, lo = 0, hi = p.length - 1;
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
                '    float pool = fsInput.attributes.lamp_pool;',
                '    float head = fsInput.attributes.lamp_head;',
                '    if (pool >= 0.0) {',
                '        material.diffuse = vec3(0.0);',
                '        material.specular = vec3(0.0);',
                '        material.emissive = u_light * (0.35 + 0.65 * pool);',
                '        material.alpha = u_on * pool * pool * 0.6;',
                '    } else if (head > 0.5) {',
                '        material.emissive = u_light * 2.0;',
                '    }',
                '}'].join('\n')
        });
    }

    function update(ms) {
        if (!state.pts) return;
        var p = stateAt(offsetInYear(ms)), on = p.state === 'on';
        if (on !== state.on) {
            state.on = on;
            var lin = p.rgb.map(srgbToLinear);
            state.shader.setUniform('u_light', new Cesium.Cartesian3(lin[0], lin[1], lin[2]));
            state.shader.setUniform('u_on', on ? 1.0 : 0.0);
            cesiumViewer.scene.requestRender();
        }
        if (state.ui) state.ui.state.textContent = on ? 'lit' : 'off';
        if (state.ui) state.ui.sw.style.background = on ? '#ffdb99' : '#555';
    }

    function el(tag, style, text) { var e = document.createElement(tag); if (style) e.style.cssText = style; if (text) e.textContent = text; return e; }
    function buildUi() {
        var row = el('div', 'display:flex;align-items:center;gap:6px;border-top:1px solid #555;margin-top:4px;padding-top:4px');
        var sw = el('span', 'flex:none;width:14px;height:14px;border-radius:7px;border:1px solid #0008;background:#555');
        row.title = state.dyn + ': on while the EPW daylight illuminance is below 1,000 lx';
        row.appendChild(sw);
        row.appendChild(el('span', 'flex:1', 'street lamps (' + state.count.toLocaleString('en') + ')'));
        var st = el('span', 'flex:none;color:#ccc'); row.appendChild(st);
        var host = document.querySelector('#window-lights-panel');
        if (host) {
            var hover = host.querySelector('div[style*="ffd54f"]');
            host.insertBefore(row, hover || null);
        } else {
            var p = el('div', 'position:absolute;left:12px;bottom:44px;z-index:999;width:260px;padding:8px 12px;' +
                'background:rgba(38,38,38,0.9);color:#eee;font:12px/1.4 sans-serif;border-radius:6px');
            p.id = 'street-lamps-panel';
            row.style.borderTop = 'none'; row.style.marginTop = '0'; row.style.paddingTop = '0';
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
                var d = b.dynamizers[0], pts = d.dynamicData.points, t0 = Date.parse(pts[0].time);
                state.dyn = d.gmlid;
                state.count = parseInt(d.attributes.lampCount, 10) || 0;
                state.pts = pts.map(function (p) { return {t: Date.parse(p.time) - t0, state: p.comment, rgb: p.value}; });
                state.pts.forEach(function (p) { if (p.state === 'on') state.onRgb = p.rgb; });
                state.pts.forEach(function (p) { if (p.state === 'off') p.rgb = state.onRgb; });  // keep the colour, u_on switches
                var tries = 0, t = setInterval(function () {  // wait for the window panel, if the page has one
                    if (document.querySelector('#window-lights-panel') || ++tries > 20) { clearInterval(t); buildUi(); update(now()); }
                }, 300);
                var lastMs = null;
                cesiumViewer.clock.onTick.addEventListener(function (clock) {
                    var ms = Cesium.JulianDate.toDate(clock.currentTime).getTime();
                    if (lastMs === null || Math.abs(ms - lastMs) >= 60e3) { lastMs = ms; update(ms); }
                });
                update(now());
            })
            .catch(function (e) { console.warn('street-lamps: gateway', e); });
        window.streetLamps = {state: state, cfg: CFG, update: update, stateAt: stateAt, offsetInYear: offsetInYear};
    }
    function now() { return Cesium.JulianDate.toDate(cesiumViewer.clock.currentTime).getTime(); }

    var tries = 0, timer = setInterval(function () {
        var layer = findLayer();
        if (layer && layer._tileset) { clearInterval(timer); start(layer); }
        else if (++tries > 240) { clearInterval(timer); console.warn('street-lamps: no 3D Tiles layer matching', CFG.layer); }
    }, 500);
})();
