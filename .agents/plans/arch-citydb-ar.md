# Architecture: citydb_ar

A mobile AR app over the Torino 3DCityDB. The user points the phone camera at a building or a tree, and a tag with that object's data appears over its footprint centroid. Data comes from `citydb_gateway`.

## 1. Owner and read-only folders

- **Owner:** `0micro_services/citydb_ar/`, a new React Native app. It goes there because repo-map allows no new root project.
- **One additive change in `citydb_gateway/`:** a new `ar` router and read module, plus tree fields in the existing object summary. No existing route changes shape, and the gateway stays read-only on the DB.
- **Read-only:**
  - `cim-database/`;
  - `env_info_modeler/`;
  - `cim_wizard_integrated_2026/` (frozen);
  - `coesi-frontend-main_2026/`.

## 2. Data facts (measured on 2026-11-24, DB on 130.192.238.11:65432)

**What one object is**

- **Building:** one `building` row (objectclass 26), keyed by `gmlid` `b_<id>`. There are 52,003 buildings and no BuildingParts.
  - Footprint is the union of its GroundSurfaces, from the existing `read_footprints_4326`. One building has no GroundSurface; it gets no tag.
- **Tree:** one `solitary_vegetat_object` row (objectclass 7), keyed by `gmlid` `tree_<n>`. There are 104,969 trees.
  - Its position is `lod2_implicit_ref_point`, at the trunk base on the DTM. All rows have it.

**Tag anchor (x, y)**

- The footprint centroid is used when it lies inside the footprint.
- Otherwise the anchor is the centre of `ST_MaximumInscribedCircle`; PostGIS is 3.2.3.
- The fallback matters: within 200 m, the centroid falls outside 6 of 109 footprints at Piazza Castello and 9 of 156 at San Salvario. These are L-shapes and courtyard blocks.
- The response says which method was used (`anchor_method`).
- For a tree, the anchor is the reference point.

**Tag height (z)**

- The gateway returns both the ground altitude (`envelope` zmin) and the top altitude (`envelope` zmax). For a tree, the top is ground + `height`.
- `measured_height` is not used. It is 12 m for only 18 buildings, so the fallback-height problem barely appears here. Geometry is the better source anyway.

**CRS and heights**

- Storage is EPSG:32632 with orthometric heights from the DTM.
- AR anchors need WGS84 longitude, latitude and *ellipsoidal* height (EPSG:4979).
- The EGM2008 geoid undulation over Torino is 49.35 m at Piazza Castello and 49.60 m at Politecnico (pyproj).
- So the gateway adds a constant setting, `GEOID_UNDULATION_M = 49.5`. Without it, every tag would sit about 49 m too low. Across the city the error is under 1 m, which is invisible for a tag, so no pyproj dependency is added.
- The payload is GeoJSON. RFC 7946 already defines the third coordinate as height above the WGS84 ellipsoid.

**Fields that stay null**

- **Buildings:** `year_of_construction` (filled for 1,759 only), `usage` and `storeys_below_ground` are mostly null.
- **Trees:** `species` is null for 8,059. `function` and `trunk_diameter` are always null. `height` and `crown_diameter` are always filled.

**Density, and why not every object gets a tag**

| Within 200 m of | Buildings | Trees |
|---|---|---|
| Piazza Castello | 109 | 24 |
| Politecnico | 76 | 211 |
| San Salvario | 156 | 110 |

- A query over 200 m runs in 0.02–0.05 s, so nothing needs precomputing.
- At these counts, tagging everything is unreadable. Section 4 describes how the app decides which tags to show.

## 3. Options for "which object is the camera looking at"

**How heading error moves a tag sideways:** lateral offset = distance × tan(heading error).

- At 50 m, 5° moves a tag 4 m, and 20° moves it 18 m.
- Median footprint area is 200–370 m², so most buildings are under 20 m wide.

**A. ARCore Geospatial API (Google VPS) through ViroReact. Chosen on 2026-11-24.**

- `@reactvision/react-viro` 2.50 or later supports Geospatial anchors on Android and iOS with `provider="arcore"`.
- The API matches the camera image against Street View, which gives a much more accurate position and heading than GPS + compass.
- It reports its own horizontal and heading accuracy, so the app can hide tags when accuracy is poor instead of showing wrong ones.
- The app places one geospatial anchor per tag at the gateway's longitude, latitude and ellipsoidal height.
- What A refuses:
  - It doesn't work offline.
  - Where there is no Street View coverage, it falls back to GPS + compass, and the accuracy gate then hides tags.
  - It needs a phone that supports ARCore and a Google Cloud API key with the ARCore API enabled.
  - It sends location and camera-derived data to Google, which needs a privacy notice under GDPR.
  - Expo Go can't load it; a dev build is required.

**B. MindAR (the original idea).**

- MindAR is a web library (three.js or A-Frame) for image and face tracking. It has no React Native binding, so it would run inside a WebView.
- It recognises only pre-compiled reference images, and it has no idea where the phone is.
- What B refuses:
  - Any building without its own photographed and compiled target, which means 52,003 targets.
  - Trees, which look too much alike to tell apart by image.
  - Any link to a footprint centroid unless someone adds a hand-made offset per target.
  - Changes in lighting or season that move away from the reference photo.
- It fits a marker demo (one poster, one plaque), not a city.

**Decision: A** (user, 2026-11-24). MindAR can return later as a marker mode for indoor or demo use; that is out of scope here.

## 4. Data flow

```
camera + GPS/IMU -> ARCore Geospatial (VPS) -> pose {lat, lon, alt, heading, accuracies}
  -> accuracy gate (horizontal <= 5 m, heading <= 5 deg; tuned in the field test)
  -> GET /api/v1/ar/nearby?lon=&lat=&radius=150&types=building,tree
       citydb_gateway: app/routers/ar.py -> app/citydb/ar.py (parameterised SQL, read-only)
                     -> GeoJSON FeatureCollection, Point Z = anchor at top altitude (EPSG:4979)
                        properties: gmlid, object_class, label, ground_alt, top_alt, distance_m,
                                    anchor_method, footprint (2D, simplified 0.5 m; buildings),
                                    crown_diameter (trees)
  -> app src/geo/ (pure TypeScript, no AR, unit-tested):
       local ENU around the user -> occlusion (extruded footprints, tree cylinders)
       -> reticle pick (first object hit by the camera's forward ray) -> declutter (nearest 20)
  -> app src/ar/: ViroReact ARScene, one geospatial anchor + billboard tag per visible object
  -> tap a tag or the reticle target -> GET /api/v1/vis/objects/{gmlid} (exists)
       -> detail sheet (React Native 2D UI, not in AR)
```

- **Refetch.** The app queries again after the user moves 50 m or changes the radius, and caches the last response.
- **Tag height.** A far object's tag sits at its top altitude. Within about 30 m, the app lowers the tag to mid-facade so it stays in view.
- **Gateway changes.**
  - `/ar/nearby` is one SQL query for buildings and one for trees, ordered by distance and capped by `limit`; the radius is capped at 300 m.
  - `read_object_summary` gains the tree columns `species`, `height` and `crown_diameter`. Today a tree shows only its name and generic attributes.
- **App stack.**
  - Expo dev build (`expo prebuild`), TypeScript and ViroReact. Android first.
  - `src/api` holds the typed gateway client, `src/geo` the pure maths, `src/ar` the scene and `src/ui` the sheets.
  - A simulated-pose mode feeds a fixed longitude, latitude and heading, so tags and occlusion can be checked at a desk.
- **Reachability.**
  - Checked from this machine on 2026-11-24, `130.192.238.11:8012` does not answer, so the gateway is not reachable from a phone yet.
  - In development, USB is enough: `adb reverse tcp:8012 tcp:8012` connects the phone to a local gateway.
  - A field test needs a public HTTPS endpoint.

## 5. Out of scope

- iOS builds until the Android field test passes; they need a Mac.
- A MindAR or marker mode.
- Offline data packs.
- Showing LoD2 geometry or 3D Tiles in AR; only tags are shown.
- Energy ADE, PV or simulation results on tags. The `ng3_*` tables are empty on 65432; PV from the solar API is a later tag field.
- Porting the AR read layer to the 3DCityDB v5 stack.
- Auth, writes, editing data, and indoor use.

## 6. Open decisions (one round, each with a recommended answer)

1. **AR engine:** the ARCore Geospatial API through ViroReact instead of MindAR. **Decided: yes** (2026-11-24).
2. **Platform:** Android first, iOS after the field test. **Decided: yes** (2026-11-24).
3. **Field access:** deploy `citydb_gateway` on 130.192.238.11 behind HTTPS for outdoor tests, and use `adb reverse` for desk work. **Decided: yes** (2026-11-24). The deploy itself (slice G4) still waits for your go-ahead.
4. **Folder:** `0micro_services/citydb_ar/`. **Decided: yes** (2026-11-24).

The slices are in `impl-citydb-ar.md`.

**Needed from you:**

- a Google Cloud project with the ARCore API enabled (for the API key);
- the ARCore-capable Android phone you will test on.
