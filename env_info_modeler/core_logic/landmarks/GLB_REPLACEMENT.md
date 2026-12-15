# Replace a building in the Torino visualisation with a GLB model

Show a textured GLB model (glTF 2.0 binary) in the 3DCityDB Web Map Client in
place of one or more CityGML buildings.

The GLB is not imported into 3DCityDB. It is published as its own one-tile
**3D Tiles 1.1** layer (`tileset.json` + the `.glb`), which the client loads as
a "Cesium 3D Tiles" layer (CesiumJS 1.117 on the server reads `.glb` tile
content directly), with textures as they are. The original buildings stay in
the database and are only left out of the next CityGML export.

Use only models you are allowed to publish: whatever is put in `webmap-data/`
is downloadable by anyone who can open the viewer.

For a CityGML model (e.g. the Energy Center LoD4 from IFC) use
`ENERGY_CENTER_REPLACEMENT.md` instead: that one goes into the database.

## Overview

| Step | Where | Result |
|---|---|---|
| 1 | viewer | `gml:id`s of the buildings to replace |
| 2 | server (psql) | anchor lon/lat, ground height, footprint size and orientation |
| 3 | laptop | inspect the GLB (size, up axis, orientation) |
| 4 | laptop | `tileset.json` placing the GLB (`glb_to_tileset.py`) |
| 5 | server | upload to `webmap-data/<name>/` |
| 6 | server | new micro version of the city layer without the replaced buildings |
| 7 | viewer | both layers loaded, placement checked and fine-tuned |
| 8 | viewer | share link |

## 1. Find the buildings to replace

Open the current layer (e.g. `torino_v2.1`) in Chrome, click the building and
copy the `gml:id` (`b_<number>`) from the info box. A landmark is often split
into several records (both towers were two each): click every part.

## 2. Read position and orientation from the database (server)

Replace the ids in `IN (...)`:

```bash
docker exec citydb-v4-4.4.0 psql -U cim_wizard_user -d citydb -c "
WITH f AS (
  SELECT ST_Force2D(ST_Union(sg.geometry)) AS g, ST_ZMin(ST_Collect(sg.geometry)) AS ground_z
  FROM citydb.cityobject co
  JOIN citydb.thematic_surface ts ON ts.building_id = co.id AND ts.objectclass_id = 35
  JOIN citydb.surface_geometry sg ON sg.root_id = ts.lod2_multi_surface_id AND sg.geometry IS NOT NULL
  WHERE co.gmlid IN ('b_42145')),
r AS (SELECT g, ground_z, ST_ExteriorRing(ST_OrientedEnvelope(g)) AS ring FROM f)
SELECT round(ST_X(ST_Transform(ST_Centroid(ring), 4326))::numeric, 7) AS lon,
       round(ST_Y(ST_Transform(ST_Centroid(ring), 4326))::numeric, 7) AS lat,
       ground_z,
       round(ST_Distance(ST_PointN(ring,1), ST_PointN(ring,2))::numeric, 1) AS side_a_m,
       round(degrees(ST_Azimuth(ST_PointN(ring,1), ST_PointN(ring,2)))::numeric, 1) AS side_a_azimuth,
       round(ST_Distance(ST_PointN(ring,2), ST_PointN(ring,3))::numeric, 1) AS side_b_m,
       round(degrees(ST_Azimuth(ST_PointN(ring,2), ST_PointN(ring,3)))::numeric, 1) AS side_b_azimuth
FROM r;"
```

Example (`b_42145`):

| lon | lat | ground_z | side_a_m | side_a_azimuth | side_b_m | side_b_azimuth |
|---|---|---|---|---|---|---|
| 7.6564295 | 45.0674553 | 251 | 34.3 | 117.7 | 68.4 | 27.7 |

- `lon`, `lat`: centre of the footprint's minimum rectangle -> the anchor.
- `ground_z`: ground height in metres above sea level (orthometric).
- `side_*`: the rectangle's sides with their direction in degrees clockwise
  from grid north. Azimuths are in UTM 32632; around Torino grid north is
  about 1 degree off true north, small enough to fix by eye in step 7.

## 3. Inspect the GLB (laptop)

You need to know three things about the model:

- **Units:** glTF is in metres. If the model is in cm or mm it shows up 100x or
  1000x too big; rescale it in Blender (apply scale) before going on.
- **Up axis:** glTF is y-up. Exporters that follow the format (Blender's glTF
  exporter included) handle this. If the model lies on its side in the viewer,
  re-export it with "+Y up".
- **Orientation:** which side of the model is the long side and which way the
  main facade points, to match with step 2's azimuths. glTF -z is treated as
  north before any heading is applied.

Size check without any extra tool:

```bash
/home/matia/anaconda3/envs/webgis/bin/python -c "
import sys; sys.path.insert(0, '/home/matia/Desktop/ali/CIM_wizard/env_info_modeler/core_logic')
from glb_to_tileset import read_glb_json, model_corners
c = model_corners(read_glb_json('MODEL.glb')); size = c.max(0) - c.min(0)
print('x (east) %.1f m, z (south-north) %.1f m, y (height) %.1f m' % (size[0], size[2], size[1]))"
```

The two horizontal sizes should be close to `side_a_m` / `side_b_m` and the
height close to the real building. If they are not, stop and fix the model
(units, wrong building, extra terrain or neighbours baked into the GLB).

## 4. Write the tileset (laptop)

Script: `env_info_modeler/core_logic/glb_to_tileset.py`. It copies the GLB
into the output folder and writes `tileset.json`; the GLB is not modified.

```bash
cd /home/matia/Desktop/ali/CIM_wizard/env_info_modeler/core_logic
/home/matia/anaconda3/envs/webgis/bin/python glb_to_tileset.py landmarks/MODEL.glb tiles/MODEL_NAME --lon 7.6564295 --lat 45.0674553 --height 251 --heading 0
```

| Option | Meaning |
|---|---|
| `--lon`, `--lat` | anchor from step 2 |
| `--height` | height of the model's base in the viewer = its DTM height, see below |
| `--heading` | degrees clockwise from north; turns the model about the anchor |
| `--anchor footprint` (default) | the model's footprint centre goes to lon/lat |
| `--anchor origin` | the model's own (0, 0) goes to lon/lat (use when the modeller put the origin on a known corner) |
| `--base lowest` (default) | the model's lowest point goes to `--height` |
| `--base origin` | the model's own y = 0 goes to `--height` (use when y = 0 is the ground floor and there is a basement) |

**Which height:** the city layers (buildings, trees, relief, roads, water) are
exported with `--altitude-mode=absolute` and are drawn at their DTM heights
(about 205-250 m in Torino), not on the globe surface. A model placed with
`--height 0` therefore ends up far below the city. Give the model the DTM
height of its own zero, computed by `glb_ground_height.py`:

```bash
/home/matia/anaconda3/envs/webgis/bin/python glb_ground_height.py landmarks/MODEL.glb --lon 7.6991901 --lat 45.0623155
```

It prints the `--height` to use, e.g.
`--height 203.20   (ground cells 43/128, spread 0.37 m, DTM at anchor 223.06 m, ...)`.

- The script matches the model against `cim_raster.dtm` (cached in
  `bdtre/dtm_mosaic.npz`): lowest vertex of each 8 m cell of the model versus
  the DTM at that spot, most common difference. Ground cells agree with each
  other; roofs and below-ground parts do not.
- Do not use "DTM at the anchor" directly as the height: a model's lowest point
  is usually not its ground. Meshes continue under buildings and have skirts
  (Gran Madre: ground is 19.5 m above the model's zero).
- `spread` should be well under 1 m and `ground cells` a good share of the
  cells. If not, the position or heading is wrong and the model is being
  matched against the wrong piece of terrain.
- It assumes `--anchor origin --heading 0` (model x east, z south, origin at
  lon/lat). Use the same `--lon/--lat` in both scripts.
- No geoid correction is added, on purpose: the other layers use the DTM
  values as they are, so the model must too.

**Which heading:** with heading 0 the model's -z axis points north. If the
model's long side runs along its z axis and the building's long side has
azimuth 27.7 (as `b_42145`), start with `--heading 27.7` (or 207.7 if the
model then faces the wrong way). Fine-tune in step 7.

The script prints the model size after the heading; compare it with step 2.

## 5. Upload (laptop -> server)

```bash
rsync -a tiles/MODEL_NAME/ eclabuser@130.192.238.11:cim/cim-database/webmap-data/MODEL_NAME/
```

Check it is served (expect `200`):

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://130.192.238.11:28000/data/MODEL_NAME/tileset.json
```

## 6. New city layer without the replaced buildings (server)

Next micro version, e.g. `torino_v2.6`. Keep every id removed in earlier
versions (the 12 of v2.5 in `landmarks/excluded_buildings_v2.5.txt`) and add
the new ones. `LOD=halod` keeps the Energy Center at its highest LoD (since
v2.2). With 90+ ids the SQL is easiest to pass from a small script; the one
used for v2.5 is `~/cim/cim-database/export_v2.5.sh` on the server (copy it,
change the name and the list). Run in `~/cim/cim-database`:

```bash
mkdir -p webmap-data/torino_v2.6
```

```bash
EXPORT_NAME=torino_v2.6 LOD=halod EXPORT_SQL="SELECT id FROM citydb.cityobject WHERE objectclass_id = 26 AND gmlid NOT IN ('b_18734','b_46609', ... ,'b_XXXXX')" docker compose -f docker-compose.impexp-vis.yml run --rm export-vis
```

About 20-25 minutes. Expected at the end: `bldg:Building:` = (52,003 - number
of excluded ids) x 3, and `Database export successfully finished.`

Then build the windows layer of the same version (see "Landmarks published").

The database is not changed; to bring a building back, export again without
its id in the list.

## 7. Load and fine-tune (viewer)

In `http://130.192.238.11:28000/3dwebclient/`, **Add / Configure Layer** twice:

| Field | City layer | GLB layer |
|---|---|---|
| Type | COLLADA/KML/glTF | **Cesium 3D Tiles** |
| URL | `http://130.192.238.11:28000/data/torino_v2.N/torino_v2.N_collada_MasterJSON.json` | `http://130.192.238.11:28000/data/MODEL_NAME/tileset.json` |
| Name | `torino_v2.N` | `MODEL_NAME` |
| glTF version | 2.0 | - |
| minLodPixels / maxLodPixels | 0 / 1.7976931348623157e+308 | - |
| Clamp to ground | on | - |

With the relief, roads, water and trees layers also loaded (same settings as the
city layer), the model must sit on the relief: see "Which height" in step 4.

Fine-tuning loop, without re-exporting anything:

1. Look at the model against the neighbours and the imagery.
2. Wrong place, turn or height: re-run step 4 with a corrected `--lon/--lat`,
   `--heading` or `--height`, then step 5 (only `tileset.json` changes).
3. Reload the page (Ctrl+Shift+R, to skip the cached `tileset.json`).

Typical corrections:

| What you see | Fix |
|---|---|
| model floats or is sunk | re-run `glb_ground_height.py` and use its `--height`; then adjust by eye |
| model far below the city, on the satellite image | it was placed with `--height 0`: use the DTM height (step 4) |
| turned against the footprint | change `--heading` (try +90 / +180 steps first, then degrees) |
| shifted | move `--lon/--lat` (1e-5 deg is about 0.8 m east-west, 1.1 m north-south) |
| lying on its side | model is z-up: re-export the GLB with +Y up (step 3) |
| hundreds of times too big | model not in metres: rescale (step 3) |

## 8. Share link

Set the view and click **Generate Scene Link** in the toolbox; it stores both
layers and the camera. If the link is written by hand: the city layer's
`maxLodPixels` must be the full number `1.7976931348623157e+308`, not `-1`
(the client reads `-1` from a URL as text and then hides every tile), and the
GLB layer's type is `ld=Cesium 3D Tiles`.

## Landmarks published

Models are in `env_info_modeler/core_logic/landmarks/`, tilesets in
`env_info_modeler/core_logic/tiles/<name>/`, on the server in
`webmap-data/<name>/`. All are placed with `--anchor origin --base lowest
--heading 0`. The lon/lat of `capocino` and `castello_valentino` were
recovered with `glb_locate.py`, the one of `new_intesa_tower` by registering
it against the old `intesa_tower` mesh (see below); all others come from the
original captures. `--height` is from `glb_ground_height.py`, except for the
three tight crops of 17 Nov (marked *), where it comes from the capture's own
base / the registration (see the note on crops below).

| Name | lon | lat | `--height` | Model size E x N x up (m) | GLB |
|---|---|---|---|---|---|
| `gran_madre` | 7.699190080837781 | 45.062315548550316 | 203.20 | 122 x 111 x 58 | 1.8 MB |
| `mole` | 7.693166726633095 | 45.068977328312755 | 208.15 | 98 x 109 x 185 | 3.0 MB |
| `piazza_castello` | 7.685817086695707 | 45.07094613675278 | 232.89 | 174 x 162 x 41 | 2.9 MB |
| `new_intesa_tower` | 7.662878361 | 45.069622518 | 231.53 * | 89 x 95 x 183 | 3.4 MB |
| `porta_susa` | 7.665851051427097 | 45.07154077991464 | 237.06 * | 222 x 377 x 23 | 2.8 MB |
| `new_piedmonte_torre` | 7.662904369500268 | 45.024754029819604 | 204.21 * | 146 x 127 x 234 | 3.9 MB |
| `borgo_medievale` | 7.6849424862532345 | 45.04891035857182 | 213.63 | 119 x 176 x 42 | 5.1 MB |
| `capocino` | 7.697441093 | 45.059485238 | 255.19 | 158 x 148 x 66 | 3.1 MB |
| `castello_valentino` | 7.686174211 | 45.054125510 | 219.07 | 260 x 347 x 46 | 10.8 MB |
| `energy_center` | 7.656417711 | 45.067513653 | 251.00 ** | 59 x 68 x 24 | 0.06 MB |
| `porta_nuova` | 7.677978677 | 45.061491112 | 219.97 | 276 x 296 x 53 | 11.8 MB |
| `piazza_castello_extention` | 7.687784792 | 45.072305721 | 229.95 | 455 x 527 x 72 | 10.7 MB |
| `lingotto` | 7.665469007 | 45.032245327 | 227.84 | 396 x 645 x 53 | 21.4 MB |
| `lingotto_fiera` | 7.663751672 | 45.028690585 | 225.72 | 315 x 321 x 43 | 9.9 MB |
| `lingotto_fiera_extention` | 7.659900860 | 45.027324895 | 234.99 | 213 x 287 x 23 | 3.6 MB |
| `sponigi` | 7.607464251 | 44.997773850 | 242.44 † | 642 x 745 x 38 | 57.1 MB |

The last six were added on 17 Nov 2026 (second batch); none of them came with
its lon/lat. The five inside the DSM were found with `glb_octant_guess.py` (a
rough position decoded from the node names) followed by `glb_locate.py
--radius 200` (56-83% of each model within 1.5 m of the DSM, spread under
0.7 m) and `glb_ground_height.py` (spread under 0.6 m). The extensions do not
overlap the models they extend (`piazza_castello`, `lingotto_fiera`); only
`lingotto` and `lingotto_fiera` share a 0.17 ha strip at their seam.

† `sponigi` lies south of the municipality (44.994-45.001 N), outside both
`cim_raster.dsm` (7.634-7.710 E, 45.026-45.113 N) and the DTM (which stops
at 45.010 N there), so it was placed differently and is less certain:

- Position: the model's raised cells (more than 4 m above a ground plane)
  matched against OpenStreetMap building footprints (Overpass, ways only),
  best shift by FFT cross-correlation over +-250 m. Clear single peak (score
  0.43, next 0.29). The same matcher, tested where the DSM answer is known,
  was off by 2.9 m with BDTRE footprints (`lingotto`) and 6.3 m with OSM
  (`lingotto_fiera_extention`); expect a few metres. OSM ways alone miss
  buildings mapped as multipolygons (the Lingotto factory is one), so do not
  use OSM ways where such large buildings dominate.
- Height: Copernicus GLO-30 (30 m) minus 0.71 m, the offset between
  Copernicus and the Torino DTM on open ground just north of the site
  (45.012-45.030 N), then the usual ground matching (2043/3703 ground cells,
  spread 1.09 m).
- Heavy: 1658 textures, 173 megapixels (about 0.9 GB of GPU memory), twice
  `intesa_tower`, which was retired for the same reason. The published
  `tiles/sponigi/sponigi.glb` therefore has its textures halved per side
  (43 megapixels, about 0.2 GB; 45.2 MB file) with
  `glb_downscale_textures.py landmarks/sponigi.glb tiles/sponigi/sponigi.glb`;
  geometry and UVs are byte-identical, `tileset.json` is unchanged.
  `landmarks/sponigi.glb` stays full resolution. Re-running
  `glb_to_tileset.py` copies the full-resolution GLB back into `tiles/`, so
  downscale again after it.

Layer URL of each: `http://130.192.238.11:28000/data/<name>/tileset.json`
(type **Cesium 3D Tiles**).

To rebuild one (only `tileset.json` changes unless the GLB did):

```bash
cd /home/matia/Desktop/ali/CIM_wizard/env_info_modeler/core_logic
/home/matia/anaconda3/envs/webgis/bin/python glb_to_tileset.py landmarks/mole.glb tiles/mole --lon 7.693166726633095 --lat 45.068977328312755 --height 208.15 --heading 0 --anchor origin --base lowest
rsync -a tiles/mole/ eclabuser@130.192.238.11:cim/cim-database/webmap-data/mole/
```

Notes:

- The lon/lat of a model is the centre it was captured around. It is not stored
  in the GLBs in `landmarks/`; keep this table as the record.
- If a model's lon/lat is lost (the original capture was overwritten or
  deleted), recover it with `glb_locate.py` from a rough guess. The rough
  guess comes from `glb_octant_guess.py landmarks/MODEL.glb` (decodes the
  Google tile names kept as node names, good to 10-100 m) or from the
  landmark's coordinates on a map:

  ```bash
  /home/matia/anaconda3/envs/webgis/bin/python glb_locate.py landmarks/MODEL.glb --lon 7.6857 --lat 45.0548 --radius 200
  ```

  It slides the model's top surface over the 0.5 m DSM (`cim_raster.dsm`) and
  keeps the shift where DSM - model is the same almost everywhere. Tested on
  four models with known positions, started 70 m off: all recovered within
  2 m. Expect 30-80% of the model within 1.5 m of the DSM; much lower means a
  wrong guess or a radius that does not reach the site. Then run
  `glb_ground_height.py` with the printed lon/lat for `--height`.
- ** `energy_center` is not a capture: it is built from the OpenStudio gbXML
  energy model `landmarks/dani/Energy_Center_model.xml` by
  `gbxml_to_glb.py`, which fits the model's roof outline onto the footprints
  of `b_42145` + `b_42410` (IoU 0.93, rotation 2.70 deg, no mirror; it agrees
  with the LoD3 Energy Center in the database within 0.5 m) and writes flat
  colours: grey walls, red roofs, blue windows (pushed 5 cm out of the wall).
  Since 26 Nov 2026 every **thermal zone is a selectable object** (41 zones,
  `EXT_mesh_features` + `EXT_structural_metadata`): each zone is a closed
  shell in its own pastel colour (a wall between two zones is written once
  for each), windows are blue glass. Clicking a zone shows its properties:
  `gmlid` (zone id, e.g. `TZ_NWP1OUT`), zone and space name, floor area,
  volume, bottom/top height, exterior wall / roof / below-ground / window
  areas, number of exterior windows, whether it touches the outside, the
  gbXML load densities and, from `landmarks/dani/EC_IdealLoads.idf`, zone
  lists, thermostat, heating/cooling setpoint schedules (with their value
  range), HVAC (ideal loads) and people / lighting / equipment densities.
  **The layer must use Thematic data source = Embedded** (`ds=Embedded` in a
  link); with the default Google Sheets the info box stays at "Loading
  feature information...". 7 zones are fully enclosed (no exterior wall or
  roof) and 4 lie partly below ground: click the zone in front and use
  **Hide selected objects** to reach them (switch off `torino_relief` for the
  basement). Placed with `--base origin --height
  251.00`: the gbXML z = 0 is the ground floor, and 251.00 m is both the
  database ground height and the DTM there. To rebuild after the gbXML
  changes:

  ```bash
  /home/matia/anaconda3/envs/webgis/bin/python gbxml_to_glb.py landmarks/dani/Energy_Center_model.xml landmarks/energy_center.glb --footprints b_42145 b_42410 --idf landmarks/dani/EC_IdealLoads.idf
  /home/matia/anaconda3/envs/webgis/bin/python glb_to_tileset.py landmarks/energy_center.glb tiles/energy_center --lon 7.656417711 --lat 45.067513653 --height 251.00 --heading 0 --anchor origin --base origin
  rsync -a tiles/energy_center/ eclabuser@130.192.238.11:cim/cim-database/webmap-data/energy_center/
  ```
- Superseded (still on the server, not in the current link): `intesa_tower`
  (7.661694093642254, 45.07083660016373, 231.53; 953 x 609 m, 31 MB) and
  `piemonte_torre` (7.6613578787471255, 45.02658797316862, 204.21; 630 x 611 m,
  27 MB). They covered whole neighbourhoods and carried about 90 megapixels of
  textures each (about 0.5 GB of GPU memory per model), which is why they were
  replaced by the tight crops `new_intesa_tower`, `porta_susa` and
  `new_piedmonte_torre`.
- **Tight crops and `glb_ground_height.py`:** on a crop around one building
  the ground matcher can lock onto the mesh's skirts (vertices tens of metres
  below the ground) and return a height that is far too high (new Intesa:
  244.85 instead of 231.53; new Piemonte: 233.48 instead of 204.21). For a
  crop, take the height from the original capture's `base` (minus about
  0.2 m, the offset seen on every other model) or by registering it against an
  already placed larger mesh of the same area. Sanity check: the computed
  height should be within about 1 m of the capture's `base`.
- A building replaced by a model must be left out of **every** layer that
  draws it: the city layer and the windows layer. Use the windows layer of the
  same micro version as the city layer (the older `torino_windows` still
  contains the towers). The current all-layers link is in
  `landmarks/viewer_link.txt`.
- **torino_v2.5** (26 Nov 2026, current) = v2.4 minus the LoD3 Energy
  Center from the database (`bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6`,
  lineage `energy_center_v1_lod3`), so the Energy Center is drawn only by the
  `energy_center` layer and can be switched on and off. 12 ids, listed in
  `landmarks/excluded_buildings_v2.5.txt`. The windows layer is unchanged: use
  `torino_windows_v2.4` (the Energy Center has no windows there).
  To show the IFC-rooted Energy Center instead of the gbXML/IDF zones, use
  `torino_v2.4` and leave out `energy_center` (no zone colouring then):
  http://130.192.238.11:28000/data/torino-time/ifc-energy-center.html (the
  full links are at the end of
  `cim-database/dynamizer/torino-time/viewer_link_torino_time.txt`).
- **torino_v2.4** (17 Nov 2026, superseded) = the v2.2 six + the buildings
  with at least half of their footprint under the new crops: 11 ids
  (`b_18734`, `b_46609` at Intesa; `b_27662`, `b_55262` and five small
  neighbours at Piemonte; none under Porta Susa, whose station is not in the
  city model), listed in `landmarks/excluded_buildings_v2.4.txt`. It brings
  back 80 of the buildings v2.3 had removed. Use it with
  `torino_windows_v2.4`.
- **torino_v2.3** (17 Nov 2026, superseded) = v2.2 minus every building with at least half
  of its footprint under the `intesa_tower` or `piemonte_torre` mesh: 91 ids
  in all (the v2.2 six + 85 neighbourhood buildings), listed in
  `landmarks/excluded_buildings_v2.3.txt`. Use it with `torino_windows_v2.3`.
  Buildings only partly under a mesh (21 at Intesa, 5 at Piemonte) are kept,
  so some overlap remains along the mesh edges.
- Windows layer: built on the laptop, not on the server. Import
  `torino_express_v2_urbem_wrw_windows.gml` into a throwaway local 3DCityDB
  4.4.2 (SRID 32632) and run `export-vis --display-form=collada --lod=3
  --tiling=auto=125 --gltf ... --altitude-mode=absolute` with the same
  `--sql-select` exclusion as the city layer, then rsync the folder to
  `webmap-data/torino_windows_v2.N/`.
- These meshes cover more than the landmark itself (`castello_valentino` and
  `porta_susa` cover several hundred metres), so they overlap the city
  layer's buildings, the trees, the roads and the relief there. Leave the
  overlapped buildings out of the city layer (step 6) or accept the overlap.

## Undo

- Remove the GLB layer: delete `webmap-data/MODEL_NAME/` on the server.
- Bring the buildings back: use the previous micro version's layer
  (e.g. `torino_v2.1`); its folder is not touched by a new export.
