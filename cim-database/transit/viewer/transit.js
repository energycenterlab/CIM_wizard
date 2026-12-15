/*
 * transit.js: GTT public transport in the 3DCityDB web client (TUM, Cesium): metro line 1, tram and bus lines,
 * their stops, tram tracks and metro stations, from the CityGML objects in 3DCityDB (phase 1 of
 * .agents/plans/arch-torino-transit.md), and the trams and buses running now (phase 2, live mode).
 *
 * Loaded after the client's script.js (uses its global cesiumViewer).
 * - Reads /data/torino_transit/transit_network.json (written by cim-database/transit/transit_to_3dtiles.py from
 *   the gen:GenericCityObject route curves, tran:Railway tracks and metro stations) and draws:
 *     route lines in their GTFS colour (metro thick red, trams ochre, urban buses orange, suburban buses blue),
 *     the metro twice: dashed on the street above the tunnel, and at rail level (dashed where the ground hides it);
 *     tram tracks (when close); metro station names at street level.
 * - Loads the instanced stop layer /data/torino_transit_stops_3dtiles (poles, shelters, metro entrances).
 * - A click on a stop, route or station shows its attributes (gml:id, lines, departures on a weekday, ...).
 * - Adds a "Public transport (GTT)" panel with a switch per mode and for stops and tracks.
 * - Live mode: every 10 s it asks citydb_gateway for GTT's vehicles (GET <gateway>/vehicles/live: GPS fixes from
 *   the GTFS-Realtime feed, snapped to their trip's shape, with heights from the draped route curves) and draws
 *   each one as a generic glTF model of its length (/data/torino_transit/vehicles/<model>.glb), turned along its
 *   route, with a point in the line's colour when far away and the line number when close.
 *   Vehicles are drawn transit_delay seconds behind real time, so a vehicle is always between two of its fixes:
 *   it moves along the 3D path of its route (GET <gateway>/shapes, the GTFS shape with route-curve heights) at
 *   the speed between the fixes, not in straight chords. A click shows line, destination, model and fix age.
 *   The metro sends no GPS (driverless VAL), so it is not in live mode (timetable: phase 3).
 *
 * URL parameters (all optional):
 *   transit_data     folder of transit_network.json      (default /data/torino_transit)
 *   transit_stops    folder of the stops 3D Tiles         (default /data/torino_transit_stops_3dtiles)
 *   transit_modes    modes shown at start, comma list    (default metro,tram,bus,funicular)
 *   transit_live     1 = live vehicles on at start, 0 = off   (default 1)
 *   transit_gateway  transit API of citydb_gateway       (default http://<this host>:8012/api/v1/transit)
 *   transit_delay    seconds behind real time             (default 30)
 *   transit_bbox     minLon,minLat,maxLon,maxLat of the live vehicles (default: the extent of the route curves)
 *
 * Data: GTT S.p.A. GTFS and GTFS-Realtime (non-commercial use, attribution); tracks and entrances
 * © OpenStreetMap contributors.
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    var CFG = {
        data: (qs.get('transit_data') || '/data/torino_transit').replace(/\/$/, ''),
        stops: (qs.get('transit_stops') || '/data/torino_transit_stops_3dtiles').replace(/\/$/, ''),
        modes: (qs.get('transit_modes') || 'metro,tram,bus,funicular').split(','),
        live: qs.get('transit_live') !== '0',
        gateway: (qs.get('transit_gateway') || (window.location.protocol + '//' + window.location.hostname + ':8012/api/v1/transit')).replace(/\/$/, ''),
        delay: Math.max(0, parseFloat(qs.get('transit_delay') || '30')),
        bbox: qs.get('transit_bbox') || null
    };
    CFG.vehicles = CFG.data + '/vehicles';
    var WIDTH = {metro: 6, tram: 4, funicular: 4, bus: 2};
    var MODE_LABEL = {metro: 'Metro', tram: 'Tram', bus: 'Bus', funicular: 'Rack railway'};
    var TRACK_NEAR = 3000;     // m: tram tracks are drawn only closer than this
    var STATION_NEAR = 6000;   // m: metro station names
    var state = {data: null, ds: null, show: {}, stops: null, entities: {}, ui: null, lines: {}, counts: {}};

    function el(tag, style, text) {
        var e = document.createElement(tag);
        if (style) e.style.cssText = style;
        if (text !== undefined) e.textContent = text;
        return e;
    }
    function esc(s) { return String(s === undefined || s === null ? '' : s).replace(/[&<>"]/g, function (c) {
        return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); }
    function table(rows) {
        return '<table class="cesium-infoBox-defaultTable"><tbody>' + rows.filter(function (r) { return r[1] !== '' && r[1] !== undefined; })
            .map(function (r) { return '<tr><th>' + esc(r[0]) + '</th><td>' + esc(r[1]) + '</td></tr>'; }).join('') + '</tbody></table>';
    }

    function routeEntity(r) {
        var line = state.lines[r.lines[0]] || {colour: '#888888', short: '?', mode: r.mode};
        var mode = r.mode || line.mode;
        var colour = Cesium.Color.fromCssColorString(line.colour || '#888888');
        var poly = {
            positions: Cesium.Cartesian3.fromDegreesArrayHeights(r.coords),
            width: WIDTH[mode] || 2, arcType: Cesium.ArcType.NONE,
            material: colour.withAlpha(mode === 'bus' ? 0.85 : 1.0)
        };
        if (mode === 'metro') {
            poly.depthFailMaterial = new Cesium.PolylineDashMaterialProperty({color: colour.withAlpha(0.9), dashLength: 18});
        }
        var names = r.lines.map(function (id) { var l = state.lines[id]; return l ? l.short : id; });
        if (mode === 'metro') {   // ghost of the tunnel on the street above it, so the line reads from above
            var up = state.data.meta.metro_depth_m + 0.4, g = r.coords.slice();
            for (var i = 2; i < g.length; i += 3) g[i] += up;
            state.ds.entities.add({
                name: 'Metro M1 (street above the tunnel)',
                polyline: {positions: Cesium.Cartesian3.fromDegreesArrayHeights(g), width: 4, arcType: Cesium.ArcType.NONE,
                           material: new Cesium.PolylineDashMaterialProperty({color: colour.withAlpha(0.85), dashLength: 24})},
                description: table([['line', 'M1 – metro line 1, Fermi (Collegno) – Bengasi'],
                                    ['drawn', 'on the street above the tunnel; the track runs ' + state.data.meta.metro_depth_m + ' m below (assumed)'],
                                    ['gml:id', r.gmlid]]),
                properties: {transitMode: 'metro'}
            });
        }
        return state.ds.entities.add({
            name: (MODE_LABEL[mode] || mode) + ' ' + names.join(', ') + (r.headsign ? ' → ' + r.headsign : ''),
            polyline: poly,
            description: table([['line', r.lines.map(function (id) { var l = state.lines[id]; return l ? l.short + ' – ' + l.long : id; }).join('; ')],
                                ['mode', mode], ['towards', r.headsign], ['trips on a weekday', r.trips_weekday],
                                ['agency', line.agency], ['gml:id', r.gmlid], ['CityGML', 'gen:GenericCityObject (route variant, GTFS shape)'],
                                ['source', 'GTT S.p.A. GTFS ' + state.data.meta.gtfs_feed_version]]),
            properties: {transitMode: mode}
        });
    }

    function trackEntity(t, metro) {
        var colour = metro ? Cesium.Color.fromCssColorString('#7a1010') : Cesium.Color.fromCssColorString('#4a4642');
        var poly = {positions: Cesium.Cartesian3.fromDegreesArrayHeights(t.coords), width: metro ? 2 : 1.5,
                    arcType: Cesium.ArcType.NONE, material: colour,
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, metro ? STATION_NEAR : TRACK_NEAR)};
        if (metro) poly.depthFailMaterial = colour.withAlpha(0.5);
        return state.ds.entities.add({
            name: metro ? 'Metro line 1 track' : 'Tram track', polyline: poly,
            description: table([['gml:id', t.gmlid], ['CityGML', 'tran:Railway (' + (metro ? 'metro' : 'tram') + ' track)'],
                                ['use', t.usage], ['source', 'OpenStreetMap contributors (ODbL)'],
                                ['height', metro ? 'rail level, ' + state.data.meta.metro_depth_m + ' m below ground (assumed)' : 'track bed on the road surface']]),
            properties: {transitMode: metro ? 'metro' : 'tram', track: true}
        });
    }

    function stationEntity(s) {
        var ground = Cesium.Cartesian3.fromDegrees(s.lon, s.lat, s.h_ground + 6);
        return state.ds.entities.add({
            name: 'Metro ' + s.name,
            position: ground,
            point: {pixelSize: 9, color: Cesium.Color.fromCssColorString('#cc1010'), outlineColor: Cesium.Color.WHITE, outlineWidth: 2,
                    disableDepthTestDistance: Number.POSITIVE_INFINITY,
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, STATION_NEAR)},
            label: {text: 'M  ' + s.name, font: '600 13px sans-serif', fillColor: Cesium.Color.WHITE,
                    outlineColor: Cesium.Color.fromCssColorString('#8a0000'), outlineWidth: 3, style: Cesium.LabelStyle.FILL_AND_OUTLINE,
                    pixelOffset: new Cesium.Cartesian2(10, -10), horizontalOrigin: Cesium.HorizontalOrigin.LEFT,
                    disableDepthTestDistance: Number.POSITIVE_INFINITY,
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, STATION_NEAR)},
            description: table([['station', s.name], ['line', 'M1'], ['departures on a weekday', s.departures_weekday],
                                ['rail level', s.h_rail + ' m (' + s.depth_m + ' m below ground, assumed)'],
                                ['gml:id', s.gmlid], ['CityGML', 'gen:GenericCityObject (metro station hall, 60 × 16 × 8 m, assumed)']]),
            properties: {transitMode: 'metro'}
        });
    }

    // ------------------------------------------------------------------ live vehicles (phase 2)
    var LIVE = {
        poll: 10000,      // ms between gateway requests (the gateway asks GTT at most every 10 s)
        far: 1500,        // m: models closer than this, points farther
        labelFar: 700,    // m: line numbers closer than this
        keep: 90,         // s: a vehicle missing from the feed this long is removed
        tau: 1.5,         // s: time constant that eases a vehicle onto its new target (no jumps)
        maxSpeed: 25,     // m/s: two fixes farther apart along the route than this allows are not joined
        ahead: 20,        // s: when the next fix is late, keep moving at the last speed this long at most
        maxShown: 20      // m/s: a vehicle catching up with its target never moves faster than this on screen
    };
    var MODE_COLOUR = {tram: '#cc9900', bus: '#ff9900', funicular: '#33cc00'};
    var HEIGHT_SOURCE = {route: 'from the draped route curve in 3DCityDB (road surface + 0.35 m)',
                         extended: 'route curve height carried along the route (outside the Comune, where the curves end)',
                         shape_nearest: 'height of its route where it passes nearest (GPS not on the route)',
                         nearest_route: 'height of the nearest route curve (no route shape)'};
    var DEG = Math.PI / 180, M_LAT = 110540, M_LON = 111320;
    var live = {on: CFG.live, ds: null, vehicles: {}, shapes: {}, loading: {}, models: {}, offset: null,
                body: null, lastOk: null, error: null, timer: null, ui: null, cb: null, polls: 0};

    function serverNow() { return Date.now() / 1000 + (live.offset || 0); }
    function renderTime() { return serverNow() - CFG.delay; }
    function romeTime(epoch) {
        return new Date(epoch * 1000).toLocaleTimeString('en-GB', {timeZone: 'Europe/Rome'});
    }

    function shapeFromJson(s) {
        var n = s.d.length, sh = {id: s.shape_id, length: s.length_m, d: new Float64Array(s.d),
                                  lon: new Float64Array(n), lat: new Float64Array(n), h: new Float64Array(n)};
        for (var i = 0; i < n; i++) {
            sh.lon[i] = s.coords[3 * i];
            sh.lat[i] = s.coords[3 * i + 1];
            sh.h[i] = s.coords[3 * i + 2] === null ? 240 : s.coords[3 * i + 2];
        }
        return sh;
    }
    function shapeAt(sh, d) {
        var n = sh.d.length, lo = 0, hi = n - 1;
        if (d <= sh.d[0]) hi = 1;
        else if (d >= sh.d[n - 1]) lo = n - 2;
        else while (hi - lo > 1) { var mid = (lo + hi) >> 1; if (sh.d[mid] <= d) lo = mid; else hi = mid; }
        var span = sh.d[hi] - sh.d[lo], u = span > 0 ? Math.max(0, Math.min(1, (d - sh.d[lo]) / span)) : 0;
        return {lon: sh.lon[lo] + u * (sh.lon[hi] - sh.lon[lo]), lat: sh.lat[lo] + u * (sh.lat[hi] - sh.lat[lo]),
                h: sh.h[lo] + u * (sh.h[hi] - sh.h[lo])};
    }
    function poseFrom(lon, lat, h, heading, pitch) {
        var pos = Cesium.Cartesian3.fromDegrees(lon, lat, h);
        // the models face glTF +Z, which Cesium turns into the local +X axis: heading 0 = east, so compass - 90
        var q = Cesium.Transforms.headingPitchRollQuaternion(pos, new Cesium.HeadingPitchRoll((heading - 90) * DEG, pitch || 0, 0));
        return {pos: pos, q: q, lon: lon, lat: lat, h: h, heading: heading};
    }
    function poseOnShape(sh, d, len) {
        var p = shapeAt(sh, d), a = Math.max(3, 0.35 * len);           // body direction: between the axles
        var p0 = shapeAt(sh, Math.max(0, d - a)), p1 = shapeAt(sh, Math.min(sh.length, d + a));
        var dx = (p1.lon - p0.lon) * M_LON * Math.cos(p.lat * DEG), dy = (p1.lat - p0.lat) * M_LAT;
        var heading = Math.atan2(dx, dy) / DEG, pitch = Math.atan2(p1.h - p0.h, Math.max(Math.hypot(dx, dy), 1));
        return poseFrom(p.lon, p.lat, p.h, (heading + 360) % 360, pitch);
    }
    function metres(a, b) {
        return Math.hypot((b.lon - a.lon) * M_LON * Math.cos(a.lat * DEG), (b.lat - a.lat) * M_LAT);
    }
    function angleLerp(a, b, u) { var d = ((b - a + 540) % 360) - 180; return (a + d * u + 360) % 360; }

    function fixTarget(F) {
        return F.snapped && F.shape && live.shapes[F.shape] ? {shape: F.shape, d: F.d}
            : {lon: F.lon, lat: F.lat, h: F.h, heading: F.heading || 0};
    }
    // Where the vehicle should be at time T: between the two fixes around T, along their shape.
    function target(v, T) {
        var f = v.fixes, n = f.length;
        if (!n) return null;
        if (T <= f[0].t) { v.state = 'first'; return fixTarget(f[0]); }
        if (T >= f[n - 1].t) {
            // the next fix is late: carry on along the route at the last speed for a while, then wait
            var Z = f[n - 1], Y = f[n - 2];
            if (Y && Y.shape && Y.shape === Z.shape && Y.snapped && Z.snapped && !Z.newTrip && live.shapes[Z.shape]) {
                var speed = (Z.d - Y.d) / (Z.t - Y.t);
                if (speed > 0 && speed <= LIVE.maxSpeed) {
                    v.state = 'ahead';
                    return {shape: Z.shape, d: Math.min(Z.d + speed * Math.min(T - Z.t, LIVE.ahead), live.shapes[Z.shape].length)};
                }
            }
            v.state = 'hold';
            return fixTarget(Z);
        }
        v.state = 'between';
        var i = n - 2;
        while (i > 0 && f[i].t > T) i--;
        var A = f[i], B = f[i + 1], u = (T - A.t) / (B.t - A.t);
        if (A.shape && A.shape === B.shape && A.snapped && B.snapped && !B.newTrip && live.shapes[A.shape]) {
            var dd = B.d - A.d;
            if (dd >= 0 && dd <= (B.t - A.t) * LIVE.maxSpeed + 100) return {shape: A.shape, d: A.d + dd * u};
        }
        var a = fixTarget(A), b = fixTarget(B);
        if (a.shape !== undefined || b.shape !== undefined) return u < 0.5 ? a : b;
        if (metres(a, b) < 400) {
            return {lon: a.lon + u * (b.lon - a.lon), lat: a.lat + u * (b.lat - a.lat), h: a.h + u * (b.h - a.h),
                    heading: angleLerp(a.heading, b.heading, u)};
        }
        return u < 0.5 ? a : b;
    }
    // A straight step from a towards b: the eased share k, at most maxShown m/s.
    function glide(a, b, k, dt) {
        var dist = metres(a, b), f = dist > 0 ? Math.min(k, LIVE.maxShown * dt / dist) : 1;
        return {lon: a.lon + (b.lon - a.lon) * f, lat: a.lat + (b.lat - a.lat) * f, h: a.h + (b.h - a.h) * f,
                heading: angleLerp(a.heading, b.heading, k)};
    }
    // Pose of a vehicle in this frame (position + orientation), computed once per frame and eased onto
    // its target so that a late fix or a new trip does not make it jump.
    function pose(v) {
        var frame = cesiumViewer.scene.frameState.frameNumber;
        if (v.poseFrame === frame && v.pose) return v.pose;
        v.poseFrame = frame;
        var wall = performance.now() / 1000, dt = v.wall ? Math.min(1, wall - v.wall) : 1;
        v.wall = wall;
        var t = target(v, renderTime());
        if (!t) return v.pose;
        var prev = v.disp, k = 1 - Math.exp(-dt / LIVE.tau);
        var onShape = t.shape !== undefined;
        var sameKind = !!prev && (onShape ? prev.shape === t.shape : prev.shape === undefined);
        if (onShape && sameKind && Math.abs(t.d - prev.d) < 400) {
            // ease forward along the route, never faster than maxShown (GTT sometimes freezes a GPS position, then
            // jumps); a target a little behind (it went ahead while a fix was late) waits
            var step = (t.d - prev.d) * k, cap = LIVE.maxShown * dt;
            t = {shape: t.shape, d: t.d < prev.d && prev.d - t.d < 30 ? prev.d : prev.d + Math.max(-cap, Math.min(cap, step))};
        } else if (!onShape && sameKind && metres(prev, t) < 400) {
            t = glide(prev, t, k, dt);
        }
        var tp = onShape ? poseOnShape(live.shapes[t.shape], t.d, v.len) : poseFrom(t.lon, t.lat, t.h, t.heading, 0);
        if (v.pose && !sameKind) {
            // onto another path (new trip, shape just loaded, off the route): glide over instead of jumping
            var gap = metres(v.pose, tp);
            if (gap > 0.5 && gap < 400) {
                var g = glide(v.pose, tp, k, dt);
                v.disp = g;
                v.pose = poseFrom(g.lon, g.lat, g.h, g.heading, 0);
                return v.pose;
            }
        }
        v.disp = t;
        v.pose = tp;
        return v.pose;
    }

    function addFix(v, r) {
        if (r.fix_epoch === null || r.fix_epoch === undefined) return;
        var last = v.fixes[v.fixes.length - 1];
        if (last && r.fix_epoch <= last.t) return;                            // same fix as before
        var F = {t: r.fix_epoch, trip: r.trip_id, shape: r.shape_id, d: r.dist_m, snapped: r.snapped,
                 lon: r.lon, lat: r.lat, h: r.h !== null ? r.h : (last ? last.h : 240), heading: r.heading};
        F.newTrip = !!last && last.trip !== F.trip;
        // GPS noise while standing still: never step back a little along the same trip
        if (last && !F.newTrip && F.snapped && last.snapped && F.shape === last.shape && F.d < last.d && last.d - F.d < 40) F.d = last.d;
        v.fixes.push(F);
        var T = renderTime();
        while (v.fixes.length > 2 && v.fixes[1].t < T - 30) v.fixes.shift();
    }

    function describe(v) {
        var r = v.rec, f = r.fleet || {}, age = Math.max(0, Math.round(serverNow() - r.fix_epoch));
        return table([
            ['line', (r.line || '?') + (r.headsign ? ' → ' + r.headsign : '')],
            ['mode', r.mode], ['vehicle', r.label || r.vehicle_id],
            ['fleet model', (f.category || 'not in vehicles.txt') + (f.length_m ? ' (' + f.length_m + ' m' +
                (f.capacity ? ', ' + f.capacity + ' places' : '') + ')' : '')],
            ['3D model', f.model + ' (generic prototype, not the real vehicle)'],
            ['GPS fix', age + ' s old (' + romeTime(r.fix_epoch) + ' in Torino)'],
            ['drawn', CFG.delay + ' s behind real time, moving along its route between two fixes'],
            ['position', r.snapped ? 'snapped to its route (GPS ' + r.snap_offset_m + ' m off), ' + (r.dist_m / 1000).toFixed(2) + ' km along it'
                                   : 'GPS position (not within 50 m of its route)'],
            ['height', HEIGHT_SOURCE[r.h_source] || r.h_source],
            ['trip', r.trip_id || 'none in the feed'],
            ['route shape', r.shape_id ? r.shape_id + (r.shape_guessed ? ' (guessed from the line: no trip in the feed)' : '') : ''],
            ['source', 'GTT GTFS-Realtime VehiclePositions, through citydb_gateway. Data source: GTT S.p.A. – Gruppo Torinese Trasporti, non-commercial use']]);
    }
    function vehicleName(r) {
        return (MODE_LABEL[r.mode] || r.mode) + ' ' + (r.line || '?') + (r.headsign ? ' → ' + r.headsign : '') + ' (live)';
    }
    function colourOf(r) { return Cesium.Color.fromCssColorString(r.colour || MODE_COLOUR[r.mode] || '#ff9900'); }

    function vehicleEntity(v) {
        var r = v.rec, colour = colourOf(r);
        v.line = r.line;
        return live.ds.entities.add({
            id: 'gtt_vehicle_' + r.vehicle_id,
            name: vehicleName(r),
            position: new Cesium.CallbackProperty(function () { var p = pose(v); return p && p.pos; }, false),
            orientation: new Cesium.CallbackProperty(function () { var p = pose(v); return p && p.q; }, false),
            model: {uri: CFG.vehicles + '/' + (r.fleet && r.fleet.model || 'bus_12m') + '.glb',
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, LIVE.far)},
            point: {pixelSize: r.mode === 'tram' ? 8 : 6, color: colour, outlineColor: Cesium.Color.WHITE, outlineWidth: 1.5,
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(LIVE.far, 1e6),
                    disableDepthTestDistance: Number.POSITIVE_INFINITY},
            label: {text: r.line || '?', font: '600 12px sans-serif', fillColor: Cesium.Color.WHITE,
                    outlineColor: Cesium.Color.BLACK, outlineWidth: 2, style: Cesium.LabelStyle.FILL_AND_OUTLINE,
                    showBackground: true, backgroundColor: colour.withAlpha(0.85), backgroundPadding: new Cesium.Cartesian2(4, 2),
                    pixelOffset: new Cesium.Cartesian2(0, -26), pixelOffsetScaleByDistance: new Cesium.NearFarScalar(40, 3.0, 600, 1.0),
                    distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, LIVE.labelFar),
                    disableDepthTestDistance: Number.POSITIVE_INFINITY},
            description: new Cesium.CallbackProperty(function () { return describe(v); }, false),
            properties: {transitMode: r.mode, liveVehicle: r.vehicle_id}
        });
    }
    function refreshEntity(v) {
        var r = v.rec, e = v.entity;
        if (v.line === r.line && e.name === vehicleName(r)) return;
        v.line = r.line;
        var colour = colourOf(r);
        e.name = vehicleName(r);
        e.label.text = r.line || '?';
        e.label.backgroundColor = colour.withAlpha(0.85);
        e.point.color = colour;
        e.properties.transitMode = r.mode;
    }

    function loadShapes(ids) {
        for (var i = 0; i < ids.length; i += 40) {
            (function (batch) {
                batch.forEach(function (id) { live.loading[id] = true; });
                fetch(CFG.gateway + '/shapes?tol=0.3&shape_id=' + batch.map(encodeURIComponent).join(','))
                    .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
                    .then(function (body) { body.shapes.forEach(function (s) { live.shapes[s.shape_id] = shapeFromJson(s); }); })
                    .catch(function (e) { console.warn('transit.js shapes:', e); })
                    .then(function () { batch.forEach(function (id) { delete live.loading[id]; }); });
            })(ids.slice(i, i + 40));
        }
    }

    function ingest(body) {
        live.body = body;
        live.models = body.models || live.models;
        var now = Date.now(), seen = {}, need = {};
        body.vehicles.forEach(function (r) {
            var v = live.vehicles[r.vehicle_id];
            if (!v) v = live.vehicles[r.vehicle_id] = {id: r.vehicle_id, fixes: []};
            v.rec = r;
            v.seen = now;
            v.len = (r.fleet && live.models[r.fleet.model]) || 12;
            seen[r.vehicle_id] = true;
            addFix(v, r);
            if (r.shape_id && !live.shapes[r.shape_id] && !live.loading[r.shape_id]) need[r.shape_id] = true;
            if (!v.entity) v.entity = vehicleEntity(v); else refreshEntity(v);
        });
        Object.keys(live.vehicles).forEach(function (id) {
            var v = live.vehicles[id];
            if (!seen[id] && now - v.seen > LIVE.keep * 1000) {
                live.ds.entities.remove(v.entity);
                delete live.vehicles[id];
            }
        });
        loadShapes(Object.keys(need));
        applyLive();
    }

    function liveStatus() {
        if (!live.ui) return;
        var b = live.body, txt;
        if (!live.on) txt = 'off';
        else if (live.error && !b) txt = 'gateway unreachable: ' + live.error;
        else if (!b) txt = 'connecting to ' + CFG.gateway + ' …';
        else {
            var n = {tram: 0, bus: 0, other: 0}, total = 0;
            Object.keys(live.vehicles).forEach(function (id) {
                var m = live.vehicles[id].rec.mode;
                n[m in n ? m : 'other'] += 1;
                total += 1;
            });
            txt = total + ' vehicles: ' + n.tram + ' trams, ' + n.bus + ' buses' + (n.other ? ', ' + n.other + ' other' : '') +
                  ' · updated ' + romeTime(b.server_epoch) + ' · drawn ' + CFG.delay + ' s behind real time' +
                  (b.feed && b.feed.stale ? ' · GTT feed stale' : '') + (live.error ? ' · last update failed: ' + live.error : '');
        }
        live.ui.textContent = txt;
        if (live.cb) live.cb.checked = live.on;
    }

    function poll() {
        clearTimeout(live.timer);
        if (!live.on) return;
        var url = CFG.gateway + '/vehicles/live?mode=tram,bus,funicular' + (CFG.bbox ? '&bbox=' + CFG.bbox : '');
        fetch(url, {cache: 'no-store'}).then(function (r) {
            if (!r.ok) return r.json().catch(function () { return {}; }).then(function (b) { throw new Error(b.detail || 'HTTP ' + r.status); });
            return r.json();
        }).then(function (body) {
            var offset = body.server_epoch - Date.now() / 1000;      // server_epoch is stamped just before the reply
            live.offset = live.offset === null ? offset : 0.7 * live.offset + 0.3 * offset;
            ingest(body);
            live.error = null;
            live.lastOk = Date.now();
            live.polls += 1;
        }).catch(function (e) {
            live.error = (e && e.message) || String(e);
            console.warn('transit.js live:', live.error);
        }).then(function () {
            liveStatus();
            if (live.on) live.timer = setTimeout(poll, LIVE.poll);
        });
    }

    function applyLive() {
        Object.keys(live.vehicles).forEach(function (id) {
            var v = live.vehicles[id];
            if (v.entity) v.entity.show = live.on && !!state.show[v.rec.mode];
        });
    }
    function setLive(on) {
        live.on = !!on;
        applyLive();
        liveStatus();
        if (live.on) poll(); else clearTimeout(live.timer);
    }

    function startLive() {
        live.ds = new Cesium.CustomDataSource('GTT live vehicles');
        cesiumViewer.dataSources.add(live.ds);
        if (!CFG.bbox) {          // the extent of the modelled routes (the Comune), with a margin
            var b = [180, 90, -180, -90];
            state.data.routes.forEach(function (r) {
                for (var i = 0; i < r.coords.length; i += 3) {
                    b[0] = Math.min(b[0], r.coords[i]); b[1] = Math.min(b[1], r.coords[i + 1]);
                    b[2] = Math.max(b[2], r.coords[i]); b[3] = Math.max(b[3], r.coords[i + 1]);
                }
            });
            CFG.bbox = [b[0] - 0.01, b[1] - 0.01, b[2] + 0.01, b[3] + 0.01].map(function (x) { return x.toFixed(4); }).join(',');
        }
        liveStatus();
        if (live.on) poll();
    }

    function apply() {
        applyLive();
        state.ds.entities.values.forEach(function (e) {
            var p = e.properties;
            if (!p) return;
            var mode = p.transitMode && p.transitMode.getValue();
            var on = !!state.show[mode];
            if (p.track) on = on && state.show.tracks;
            e.show = on;
        });
        if (state.stops) state.stops.show = !!state.show.stops;
        cesiumViewer.scene.requestRender();
    }

    function buildUi() {
        var p = el('div', 'position:absolute;left:12px;bottom:44px;z-index:5;background:rgba(30,30,34,0.88);color:#eee;' +
                    'font:12px sans-serif;padding:8px 10px;border-radius:6px;min-width:210px;max-width:260px');
        p.id = 'transit-panel';
        var title = el('div', 'font-weight:600;margin-bottom:6px;display:flex');
        title.appendChild(el('span', 'flex:1', 'Public transport (GTT)'));
        p.appendChild(title);
        function row(key, label, swatch, count) {
            var r = el('label', 'display:flex;align-items:center;gap:6px;margin:2px 0;cursor:pointer');
            var cb = el('input'); cb.type = 'checkbox'; cb.checked = !!state.show[key];
            cb.addEventListener('change', function () { state.show[key] = cb.checked; apply(); });
            r.appendChild(cb);
            r.appendChild(el('span', 'display:inline-block;width:18px;height:' + (swatch.h || 4) + 'px;background:' + swatch.c + ';border-radius:2px'));
            r.appendChild(el('span', 'flex:1', label));
            if (count !== undefined) r.appendChild(el('span', 'color:#aaa', count));
            p.appendChild(r);
        }
        var c = state.counts;
        row('metro', 'Metro M1', {c: '#ff0000', h: 6}, c.metro + ' stations');
        row('tram', 'Tram', {c: '#cc9900', h: 4}, c.tram + ' lines');
        row('bus', 'Bus', {c: 'linear-gradient(90deg,#ff9900 50%,#0080ff 50%)', h: 3}, c.bus + ' lines');
        row('funicular', 'Rack railway 79 (Superga)', {c: '#33cc00', h: 4});
        row('stops', 'Stops and metro entrances', {c: '#f5a814', h: 8}, c.stops ? c.stops.toLocaleString('en') : '');
        row('tracks', 'Tracks (when close)', {c: '#4a4642', h: 2});
        // live vehicles
        var lr = el('label', 'display:flex;align-items:center;gap:6px;margin:6px 0 0 0;cursor:pointer;border-top:1px solid #555;padding-top:5px');
        var lcb = el('input'); lcb.type = 'checkbox'; lcb.checked = live.on; lcb.id = 'transit-live-toggle';
        lcb.addEventListener('change', function () { setLive(lcb.checked); });
        lr.appendChild(lcb);
        lr.appendChild(el('span', 'display:inline-block;width:8px;height:8px;border-radius:50%;background:#3ad16b;margin:0 5px'));
        lr.appendChild(el('span', 'flex:1;font-weight:600', 'Live trams and buses (GPS)'));
        p.appendChild(lr);
        live.cb = lcb;
        live.ui = el('div', 'color:#ccc;font-size:11px;line-height:1.3;margin:2px 0 0 24px');
        live.ui.id = 'transit-live-status';
        p.appendChild(live.ui);
        p.appendChild(el('div', 'color:#aaa;font-size:11px;line-height:1.3;margin:2px 0 0 24px',
            'Metro M1: no GPS in the feed (driverless trains) · timetable: phase 3'));
        p.appendChild(el('div', 'margin-top:4px;color:#bbb;font-size:11px;line-height:1.3',
            'Colours are GTT\'s: orange urban buses, blue suburban buses, green tourist lines (historic tram 7, tourist buses). ' +
            'The metro is drawn twice: dashed on the street above the tunnel, and at rail level underground. ' +
            'Vehicles are generic models of the right length.'));
        var credit = el('div', 'margin-top:6px;color:#999;font-size:10px;line-height:1.3');
        credit.appendChild(document.createTextNode('GTFS ' + state.data.meta.gtfs_feed_version + ' and GTFS-Realtime · Data source: GTT S.p.A. – Gruppo Torinese Trasporti ('));
        var a = el('a', 'color:#9cf', 'www.gtt.to.it'); a.href = 'https://www.gtt.to.it'; a.target = '_blank'; a.rel = 'noopener';
        credit.appendChild(a);
        credit.appendChild(document.createTextNode('), non-commercial use · tracks © OpenStreetMap contributors'));
        p.appendChild(credit);
        document.body.appendChild(p);
        state.ui = p;
    }

    function onClick(movement) {
        var picked = cesiumViewer.scene.pick(movement.position);
        if (!Cesium.defined(picked)) return;
        if (picked instanceof Cesium.Cesium3DTileFeature && picked.tileset === state.stops) {
            var ids = picked.getPropertyIds(), rows = [];
            ids.forEach(function (k) { var v = picked.getProperty(k); if (v !== '' && v !== undefined) rows.push([k, v]); });
            var name = picked.getProperty('function') === 'metro entrance'
                ? 'Metro entrance ' + (picked.getProperty('name') || '') : (picked.getProperty('stop_name') || 'Stop');
            cesiumViewer.selectedEntity = new Cesium.Entity({name: name, description: table(rows)});
        } else if (picked.id instanceof Cesium.Entity &&
                   (state.ds.entities.contains(picked.id) || (live.ds && live.ds.entities.contains(picked.id)))) {
            cesiumViewer.selectedEntity = picked.id;
        }
    }

    function start() {
        fetch(CFG.data + '/transit_network.json').then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
        }).then(function (data) {
            state.data = data;
            data.lines.forEach(function (l) { state.lines[l.id] = l; });
            ['metro', 'tram', 'bus', 'funicular'].forEach(function (m) { state.show[m] = CFG.modes.indexOf(m) >= 0; });
            state.show.stops = true;
            state.show.tracks = true;
            state.counts = {metro: data.stations.length,
                            tram: data.lines.filter(function (l) { return l.mode === 'tram'; }).length,
                            bus: data.lines.filter(function (l) { return l.mode === 'bus'; }).length, stops: 0};
            state.ds = new Cesium.CustomDataSource('GTT transit');
            // draw order: buses first, then trams, then the metro on top
            var order = {bus: 0, funicular: 1, tram: 2, metro: 3};
            data.routes.slice().sort(function (a, b) { return (order[a.mode] || 0) - (order[b.mode] || 0); }).forEach(routeEntity);
            data.tram_tracks.forEach(function (t) { trackEntity(t, false); });
            data.metro_tracks.forEach(function (t) { trackEntity(t, true); });
            data.stations.forEach(stationEntity);
            return cesiumViewer.dataSources.add(state.ds);
        }).then(function () {
            return Cesium.Cesium3DTileset.fromUrl(CFG.stops + '/tileset.json', {maximumScreenSpaceError: 16});
        }).then(function (ts) {
            state.stops = cesiumViewer.scene.primitives.add(ts);
            ts.imageBasedLighting.imageBasedLightingFactor = new Cesium.Cartesian2(0.3, 0.0);
        }).catch(function (e) {
            console.warn('transit.js:', e);
        }).then(function () {
            if (!state.data) return;
            state.counts.stops = (state.data.meta.stops || 0) + (state.data.meta.metro_entrances || 0);
            buildUi();
            apply();
            new Cesium.ScreenSpaceEventHandler(cesiumViewer.scene.canvas)
                .setInputAction(onClick, Cesium.ScreenSpaceEventType.LEFT_CLICK);
            startLive();
            window.transitLayer.ready = true;
        });
    }

    var tries = 0, timer = setInterval(function () {
        if (window.cesiumViewer || ++tries > 240) {
            clearInterval(timer);
            if (window.cesiumViewer) start();
        }
    }, 500);
    window.transitLayer = {state: state, cfg: CFG, apply: apply, onClick: onClick, ready: false,
                           live: live, setLive: setLive, poll: poll, pose: pose, poseOnShape: poseOnShape, renderTime: renderTime};
})();
