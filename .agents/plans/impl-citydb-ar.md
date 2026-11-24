# Implementation: citydb_ar

The architecture is in `arch-citydb-ar.md`.

**Roles**

- **Builder:** Claude.
- **Reviewer:** Gemini, through the Antigravity CLI (`agy`). It reviews a snapshot of the project without `.env`. Each slice gets one review in `<project>/docs/reviews/<slice>-gemini.md`.
- **On-device slices (A5, A8):** run by you on the phone, outdoors. Claude prepares the build and the protocol, and writes up the results.

**Needed before A5**

- A Google Cloud project with the ARCore API enabled, for the API key.
- An Android phone that supports ARCore.

## Gateway slices

Paths are relative to `citydb_gateway/`.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by |
|---|---|---|---|---|---|
| G1 | A read layer returns the buildings and trees near a point. Each object has its anchor (the footprint centroid if it lies inside, else the centre of `ST_MaximumInscribedCircle`), its ground and top heights (orthometric), its distance and, for buildings, a simplified 2D footprint. Results are ordered by distance and capped. | `app/citydb/ar.py`, `tests/test_live_ar.py` | professional design | Live (`-m live`), Politecnico, r = 200 m: every building anchor lies inside its footprint, no object is farther than 200 m, and each tree's ground height equals its reference point's z. At San Salvario, r = 200 m, at least one building reports `anchor_method = inscribed_circle`. | — |
| G2 | `GET /api/v1/ar/nearby?lon&lat&radius&types&limit` returns an RFC 7946 FeatureCollection. Each feature is a Point Z at its top height converted to the ellipsoid (orthometric + `GEOID_UNDULATION_M` = 49.5), with the properties listed in arch §4. Settings cap the request with `AR_MAX_RADIUS_M` = 300 and `AR_MAX_LIMIT`. | `app/exporters/ar.py`, `app/routers/ar.py`, `main.py`, `app/settings.py`, `.env.example`, `README.md`, `tests/test_ar_route.py` | development | Offline TestClient, using a G1 result recorded as a fixture: a building's z equals its top height + 49.5, and `ground_alt` is present. `radius=301` returns 422. | G1 |
| G3 | The object summary for a tree (SolitaryVegetationObject) adds `species`, `height` and `crown_diameter`. | `app/citydb/objects.py`, `tests/test_live_api.py` | development | Live: `/api/v1/vis/objects/tree_814206` returns species `Platanus orientalis`, height 24.0 and crown_diameter 16.0. | — |
| G4 | The gateway runs on eclab-cloud3 (130.192.238.11) and a phone on mobile data can reach it over HTTPS. | `docker-compose.yml`, `README.md` (deploy section) | development | From outside the PoliTo network, `GET https://<host>/health` returns ok, and `/api/v1/ar/nearby` at Politecnico returns features. | G1–G3, plus your go-ahead and an HTTPS front: a reverse proxy already on the host, or a certificate and open port from PoliTo IT |

## App slices

Paths are relative to `0micro_services/citydb_ar/`.

| # | Outcome | Allowed paths | Design mode | Check | Blocked by |
|---|---|---|---|---|---|
| A1 | An Expo + TypeScript skeleton. It uses a dev build (`expo prebuild`, no Expo Go), ViroReact with the ARCore provider config plugin, Jest and ESLint. `.env.example` lists `GATEWAY_URL` and `ARCORE_API_KEY`. The README records the ViroReact version and the Expo SDK version it supports. | `package.json`, `app.config.ts`, `tsconfig.json`, `jest.config.js`, `eslint.config.js`, `.gitignore`, `.env.example`, `README.md`, `App.tsx` | development | `npx tsc --noEmit`, `npx jest` and `npx expo prebuild --platform android --no-install` all pass. | — |
| A2 | A typed gateway client for `/ar/nearby` and `/vis/objects/{gmlid}`, with recorded fixtures: Politecnico and San Salvario for `/ar/nearby`, `b_83` and `tree_814206` for `/vis/objects`. | `src/api/` | development | Jest: the fixtures parse into typed objects, and both a 422 and a network failure become typed errors. | A1, G2, G3 |
| A3 | A local ENU frame around the user, in metres, and a visibility check. An object is hidden when it sits behind a building footprint extruded to its height, or behind a tree cylinder (crown diameter × height). | `src/geo/enu.ts`, `src/geo/visibility.ts`, tests beside them | professional design | Jest: an ENU round trip errs by less than 1 cm at 300 m. In a hand-built case, a tall block between the camera and a low house hides the house and stays visible itself. | A1 |
| A4 | Three rules on top of A3. The reticle pick chooses the first object hit by the camera's forward ray. Declutter shows only the 20 nearest visible objects. A tag sits at the object's top height, and within 30 m it drops to mid-facade. | `src/geo/pick.ts`, `src/geo/declutter.ts`, `src/geo/tagHeight.ts`, tests beside them | professional design | Jest: in a hand-built street, the forward ray picks the building facing the camera, not the one behind it, and no frame shows more than 20 tags. | A3 |
| A5 | **Spike on the phone.** An AR screen shows the Earth tracking state, latitude, longitude, ellipsoidal altitude, and horizontal and heading accuracy. It places one geospatial anchor tag at one building's coordinates, copied from a local G2 response. The README records which anchor types ViroReact exposes (WGS84, terrain, rooftop) and which accuracy fields it reports. | `src/ar/GeospatialProbe.tsx`, `App.tsx`, `README.md`, `docs/field/` | development | Outdoors near Politecnico, the screen shows the accuracies and the tag appears over the chosen building. A screenshot goes in `docs/field/`. | A1, G2, API key and phone |
| A6 | The AR scene. It runs: pose → accuracy gate → fetch `/ar/nearby` (again after the user moves 50 m) → A3/A4 → one geospatial anchor and billboard tag per object shown. A simulated-pose mode places the same tags in local AR space, for tests at a desk. | `src/ar/`, `src/state/`, `App.tsx` | development | At a desk, simulated pose on the San Salvario fixture: at most 20 tags, and the highlighted tag is the gmlid A4 picks for that heading. | A2, A4, A5 |
| A7 | The 2D UI. A detail sheet, filled from `/vis/objects/{gmlid}`, has one layout for buildings and one for trees, hides null fields, and shows loading and error states. A first-run notice says that location and camera data go to Google. | `src/ui/` | development | Jest + React Native Testing Library: the `b_83` and `tree_814206` fixtures render their fields, and `year_of_construction: null` is not shown. | A2 |
| A8 | **Field test** and gate tuning: 10 pointings at each of three spots (Politecnico, San Salvario, Piazza Castello). Record the pose accuracies and whether the right object was tagged, then set the gate thresholds from that data. | `docs/field-test.md`, `src/ar/gate.ts` (thresholds only) | development | At every spot, whenever the gate passes, at least 9 of 10 pointings tag the right object. | A6, A7, G4 |

## Order

- **Unblocked now:** G1, G3 and A1. They touch separate files and can run side by side.
- **Critical path:** G1 → G2 → A5 (the spike settles which anchor types ViroReact exposes) → A6 → A8.
- **Built while waiting for the API key and the phone:** A3, A4 and A7. They can be tested without a device.
