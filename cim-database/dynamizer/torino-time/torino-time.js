/*
 * torino-time.js: the page that shows every Torino Dynamizer on one clock in the 3DCityDB web client
 * (TUM, Cesium): street trees (seasonal colours), window lights, street lamps, the Noi Christmas lights of
 * Via Garibaldi (Luci d'Artista) and the Energy Center's thermal zones.
 *
 * The four add-ons do the work; each is the same file its own page uses:
 *   /data/tree-time/tree-phenology.js, /data/window-time/window-lights.js,
 *   /data/window-time/street-lamps.js, /data/window-time/noi-lights.js and /data/ec-time/dynamizer-time.js.
 * The page sets window.dynamizerTimeDefaults = {cycle: 'week'} before them, so the Energy Center's
 * 2025 run follows the clock on the same weekday (the other series repeat every year).
 *
 * This script only arranges the page:
 * - stacks the panels: windows (with the street-lamp and Noi lines) on the left, trees and the Energy Center
 *   on the right;
 * - lets every panel fold to its title (the ▾ in front of it);
 * - zooms the timeline to the clock's Torino day, again whenever the clock leaves the shown span;
 * - at night (when window-lights.js darkens the scene) makes the Energy Center zones glow with their
 *   own colour, so the legend still reads, and gives the tree crowns a little sky light, so they are
 *   not black.
 */
(function () {
    'use strict';
    var COLUMNS = {left: ['window-lights-panel', 'street-lamps-panel', 'noi-lights-panel', 'transit-panel'],
                   right: ['tree-phenology-panel', 'dynamizer-time-panel']};
    var BOTTOM = 44, GAP = 8;
    var EC_GLOW = 0.6;                                   // emissive share of the zone colour at night
    var TREE_NIGHT_IBL = new Cesium.Cartesian2(0.5, 0.0);  // sky light on the tree crowns at night
    var state = {ready: false, folded: {}, nightKey: null, ecShader: null};
    // The Energy Center add-on colours a 3D Tiles layer (dyn_layer, default energy_center: the gbXML/IDF
    // zones). A link without that layer (e.g. the IFC Energy Center inside torino_v2.4) has no zone panel,
    // so the page does not wait for one.
    var EC_LAYER = new URLSearchParams(window.location.search).get('dyn_layer') || 'energy_center';
    var WANT_EC = (function () {
        var found = false;
        new URLSearchParams(window.location.search).forEach(function (v, k) {
            if (/^l_\d+$/.test(k) && v.indexOf(EC_LAYER) >= 0) found = true;
        });
        return found;
    })();

    function layout() {
        Object.keys(COLUMNS).forEach(function (side) {
            var y = BOTTOM;
            COLUMNS[side].forEach(function (id) {
                var p = document.getElementById(id);
                if (!p) return;
                foldable(p);                     // panels that appear late (transit) fold too
                p.style.top = 'auto';
                p.style[side] = '12px';
                p.style.bottom = y + 'px';
                y += p.offsetHeight + GAP;
            });
        });
    }

    function foldable(p) {
        if (p.dataset.foldable) return;
        p.dataset.foldable = '1';
        var title = p.firstElementChild;
        if (!title) return;
        var b = document.createElement('span');
        b.textContent = '▾';
        b.title = 'fold / unfold';
        b.style.cssText = 'cursor:pointer;user-select:none;margin-right:6px;display:inline-block;width:10px';
        var name = title.querySelector('span') || title;
        name.insertBefore(b, name.firstChild);
        b.addEventListener('click', function () {
            var fold = !state.folded[p.id];
            state.folded[p.id] = fold;
            b.textContent = fold ? '▸' : '▾';
            p.style.height = fold ? title.offsetHeight + 'px' : '';
            p.style.overflow = fold ? 'hidden' : '';
            layout();
        });
    }

    function tidy() {
        var tree = document.getElementById('tree-phenology-panel');
        var legend = tree && tree.querySelector('div[style*="max-height"]');
        if (legend) legend.style.maxHeight = '22vh';  // room for the Energy Center panel above it
        ['window-lights-panel', 'street-lamps-panel', 'noi-lights-panel', 'transit-panel', 'tree-phenology-panel', 'dynamizer-time-panel'].forEach(function (id) {
            var p = document.getElementById(id);
            if (p) foldable(p);
        });
        layout();
    }

    function zoomToDay() {
        var clock = cesiumViewer.clock, ms = Cesium.JulianDate.toDate(clock.currentTime).getTime();
        var start = window.windowLights ? windowLights.localTimeOn(ms, '00:00') : ms - 12 * 3600e3;
        var a = Cesium.JulianDate.fromDate(new Date(start)), b = Cesium.JulianDate.fromDate(new Date(start + 864e5));
        if (cesiumViewer.timeline) { cesiumViewer.timeline.zoomTo(a, b); cesiumViewer.timeline.updateFromClock(); }
    }
    function followClock(clock) {
        var tl = cesiumViewer.timeline;
        if (!tl || !tl._startJulian || !tl._endJulian) return;
        if (Cesium.JulianDate.lessThan(clock.currentTime, tl._startJulian) ||
            Cesium.JulianDate.greaterThan(clock.currentTime, tl._endJulian)) zoomToDay();
    }

    function nightLook() {
        var night = !!(window.windowLights && windowLights.state.night);
        var ec = window.dynamizerTime && dynamizerTime.state.tileset, ecOn = ec && dynamizerTime.state.on;
        var key = night + '|' + ecOn;
        if (key === state.nightKey) return;
        state.nightKey = key;
        if (ec) {
            if (!state.ecShader) {  // the feature colours are applied before it, so it sees the zone colour
                state.ecShader = new Cesium.CustomShader({
                    uniforms: {u_glow: {type: Cesium.UniformType.FLOAT, value: 0.0}},
                    fragmentShaderText: 'void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) {\n' +
                        '    material.emissive += material.diffuse * u_glow;\n}\n'
                });
                ec.customShader = state.ecShader;
            }
            state.ecShader.setUniform('u_glow', night && ecOn ? EC_GLOW : 0.0);
        }
        var trees = window.treePhenology && treePhenology.state.tileset;
        if (trees && night) trees.imageBasedLighting.imageBasedLightingFactor = TREE_NIGHT_IBL;  // day: window-lights restores it
        cesiumViewer.scene.requestRender();
    }

    var tries = 0, timer = setInterval(function () {
        var up = window.cesiumViewer && window.windowLights && window.treePhenology && window.streetLamps &&
                 document.getElementById('window-lights-panel') && document.getElementById('tree-phenology-panel') &&
                 (!WANT_EC || (window.dynamizerTime && document.getElementById('dynamizer-time-panel')));
        if (up || ++tries > 240) {
            clearInterval(timer);
            tidy();
            if (window.cesiumViewer) {
                zoomToDay();
                cesiumViewer.clock.onTick.addEventListener(nightLook);  // after the add-ons' own tick listeners
                cesiumViewer.clock.onTick.addEventListener(followClock);
                nightLook();
            }
            setInterval(layout, 1000);  // panels change height (hover lines, legends)
            window.addEventListener('resize', layout);
            state.ready = !!up;
        }
    }, 500);
    window.torinoTime = {state: state, wantEC: WANT_EC, layout: layout, zoomToDay: zoomToDay, nightLook: nightLook};
})();
