/*
 * Photo viewpoint for the tree viewer: ?view=po_photo puts the camera where the Po photo was taken.
 *
 * West bank of the Po, 600 m downstream-west of the east end of Ponte Isabella, 1.7 m above the
 * path, looking at the bridge and the hill (heading 69°, 4.4° up). Lens: iPhone 2x, 28.9° vertical
 * field of view, kept whatever the window's shape. Same pose as EYE in video/torino_video.py, which
 * was fitted on the photo (the bridge's east end and the far waterline land on their pixels).
 *
 * At eye level the client's KML tiling manager picks tiles where the screen corners hit the bare
 * globe, far ahead of a camera standing on the relief, so the tiles around the viewer never load.
 * While the camera is within 450 m of the ground here, the tile frame becomes the view wedge from
 * 300 m behind the camera to 2.5 km ahead (as in the video render).
 *
 * Other parameters: photo_vfov (degrees), photo_range (m, tile wedge length).
 * Without ?view=po_photo this script does nothing.
 */
(function () {
    'use strict';
    var qs = new URLSearchParams(window.location.search);
    if (qs.get('view') !== 'po_photo') return;
    var EYE = {lon: 7.678601, lat: 45.042403, z: 216.97, heading: 69.0, pitch: 4.36, ground: 215.27,
               vfov: parseFloat(qs.get('photo_vfov') || '28.9'), range: parseFloat(qs.get('photo_range') || '2500')};

    function patchTiling() {
        if (typeof CitydbKmlTilingManager === 'undefined' || CitydbKmlTilingManager.prototype.__eyePatched) return;
        var orig = CitydbKmlTilingManager.prototype.createFrameBbox;
        CitydbKmlTilingManager.prototype.createFrameBbox = function () {
            var cam = cesiumViewer.camera, c = cam.positionCartographic;
            if (c.height - EYE.ground > 450) return orig.call(this);
            var lon = Cesium.Math.toDegrees(c.longitude), lat = Cesium.Math.toDegrees(c.latitude);
            var mLat = 111320, mLon = 111320 * Math.cos(c.latitude), hd = cam.heading;
            var half = (cam.frustum.fov || 1.2) / 2 + 0.15, R = EYE.range, back = 300;
            var pts = [[-back * Math.sin(hd), -back * Math.cos(hd)], [back * Math.cos(hd), -back * Math.sin(hd)],
                       [-back * Math.cos(hd), back * Math.sin(hd)]];
            for (var a = -half; a <= half + 1e-9; a += half / 4) pts.push([R * Math.sin(hd + a), R * Math.cos(hd + a)]);
            var xs = pts.map(function (p) { return lon + p[0] / mLon; }), ys = pts.map(function (p) { return lat + p[1] / mLat; });
            return Promise.resolve({minX: Math.min.apply(null, xs), maxX: Math.max.apply(null, xs),
                                    minY: Math.min.apply(null, ys), maxY: Math.max.apply(null, ys), refX: lon, refY: lat});
        };
        CitydbKmlTilingManager.prototype.__eyePatched = true;
    }

    function setFov() {  // Cesium's fov is the wider angle: keep the photo's vertical angle
        var cv = cesiumViewer.scene.canvas, aspect = cv.clientWidth / Math.max(1, cv.clientHeight);
        var v = Cesium.Math.toRadians(EYE.vfov);
        cesiumViewer.camera.frustum.fov = aspect >= 1 ? 2 * Math.atan(Math.tan(v / 2) * aspect) : v;
    }

    function place() {
        setFov();
        cesiumViewer.camera.setView({
            destination: Cesium.Cartesian3.fromDegrees(EYE.lon, EYE.lat, EYE.z),
            orientation: {heading: Cesium.Math.toRadians(EYE.heading), pitch: Cesium.Math.toRadians(EYE.pitch), roll: 0}
        });
    }

    var tries = 0;
    (function wait() {
        if (typeof cesiumViewer === 'undefined' || !cesiumViewer.scene || typeof webMap === 'undefined') {
            if (++tries < 300) setTimeout(wait, 200);
            return;
        }
        patchTiling();
        // the client flies to the URL's camera once its layers are added; take over after that
        setTimeout(place, 1500);
        setTimeout(place, 5000);
        window.addEventListener('resize', setFov);
        window.photoView = {eye: EYE, place: place};
    })();
})();
