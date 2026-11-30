# Seasonal tree colours: one Dynamizer per crown colour class

The 104,969 Torino street trees (`veg:SolitaryVegetationObject`, lineage `torino_v2_trees`) get a crown
colour by species, and a Dynamizer per colour class changes that colour over the year:

- spring: fresh green and blossom (white, pink, magenta);
- summer: a different green per class;
- autumn: yellow, gold, orange, red, crimson, copper or brown;
- winter: grey once the leaves are down, following the bark (pale for plane and birch, dark for oak).

Conifers and evergreens stay green, with new shoots in May or June and a bronze tinge on thuja in winter.

```
phenology.py ─► load_tree_phenology.py ─► 3DCityDB 4.4.0 on 65432
  36 classes,                              ├─ X3DMaterial mat_leaf_<class> (summer colour) in appearance tree_materials
  316 species                              ├─ 78 prototypes proto_<shape>__<class>: crown → mat_leaf_<class>, trunk → mat_trunk
                                           ├─ every tree → its class prototype, + gen attribute crown_colour_class
                                           └─ 36 dym:Dynamizer DYN_tree_leaf_<class> → dym:AtomicTimeseries (TVP keyframes)
citydb_gateway :8012   GET /api/v1/dynamizer/appearance?lineage=dyn_tree_phenology_torino[&at=…]
trees_to_3dtiles.py ─► webmap-data/torino_trees_3dtiles   (instanced 3D Tiles, 421 tiles, 49 MB)
viewer/tree-phenology.js on :28000/data/tree-time/        (Cesium clock → crown colours)
```

## 1. Data model (loaded 2026-11-27)

```
veg:SolitaryVegetationObject tree_756433 (Aesculus hippocastanum)
  gen:stringAttribute crown_colour_class = horse_chestnut
  lod2ImplicitRepresentation → proto_large_broadleaf__horse_chestnut
      trunk polygons → X3DMaterial mat_trunk
      crown polygons → X3DMaterial mat_leaf_horse_chestnut   (diffuseColor = summer colour)
                                ▲
dym:Dynamizer DYN_tree_leaf_horse_chestnut      (top-level city object, lineage dyn_tree_phenology_torino)
  attributeRef  //app:X3DMaterial[@gml:id='mat_leaf_horse_chestnut']/app:diffuseColor
  startTime     2025-01-01T00:00:00+01:00     endTime 2026-01-01T00:00:00+01:00
  dynamicData → dym:AtomicTimeseries TS_tree_leaf_horse_chestnut_2025
                  dynamicDataTVP: TimeseriesML TVP, interpolation Continuous,
                  value = X3D colour "r g b" (0..1), phase in each point's tsml:comment
  gen attributes  cycle=P1Y, colourClass, label, leafHabit, targetMaterial, treeCount, species (with counts),
                  observationProperty=crown_colour, run=tree_phenology_torino_v1, source=model
```

**Why one Dynamizer per class.**
- All trees of a class share the class's crown material, so changing that material's `diffuseColor` recolours them all.
- That is the appearance use of a Dynamizer. It needs 36 objects, not 105,000.
- A tree reaches its Dynamizer through its prototype, the crown material and the `attributeRef`. In
  SQL you can also go through `crown_colour_class`.

**Why inline values.**
- The values sit inline in the ADE's AtomicTimeseries (8–12 keyframes per class), not in `cim_ts`.
- They are colours, not numbers. A yearly calendar is small, and storing it inline keeps it in the
  CityGML model.
- The Energy Center run keeps its 15-minute series in `cim_ts`, linked through a SensorConnection.

**The calendars** come from `phenology.py`:
- Each class has keyframes (month-day, colour, phase), blended linearly. The year repeats (`cycle=P1Y`).
- The dates are typical for Torino street trees: leaf-out from late March to early May, autumn colour
  from mid October to mid November, leaf fall by late November. Horse chestnut is earlier, and plane
  and oak keep dry leaves later.
- They are a model, not observations. Edit a class and reload.

**The static colour** of each `mat_leaf_<class>` is its summer keyframe. Any export of the database
(VIS, CityGML) therefore shows the colours by species even without the Dynamizers.
- The stock KML/COLLADA/glTF export with these colours was run on 2026-11-27: 104,969 trees in 25 min.
- It is served at `http://130.192.238.11:28000/data/torino_trees_v2/torino_trees_v2_collada_MasterJSON.json`
  (`TREES_EXPORT_NAME=torino_trees_v2 docker compose -f docker-compose.impexp-vis.yml run --rm export-vis-trees`).
- The older `torino_trees` export (one green per shape) is unchanged.

| Habit | Classes (trees) |
|---|---|
| deciduous broadleaf | plane (17,884), linden (17,728), hackberry & elm (9,819), not recorded (8,059), maple gold (6,660), beech & hornbeam (5,039), locust/box elder & co. (4,696), horse chestnut (4,538), birch/poplar/willow/tulip tree (3,904), ash & walnut (2,688), oak & chestnut (1,954), fruit trees/white blossom (1,936), purple-leaf plum (1,575), sweetgum (1,479), red oak (1,320), callery pear (1,308), red maple & co. (1,260), silver lime & white poplar (1,197), ornamental cherry & magnolia (912), Judas tree (876), ginkgo (662), crape myrtle (610), purple maple & copper beech (578), summer-flowering (477), shrubs (178) |
| deciduous conifer | larch, dawn redwood, swamp cypress (94) |
| evergreen conifer | pine (2,754), spruce & fir (967), cedar (790), blue conifers (669), cypress & thuja (637), yew (362) |
| evergreen broadleaf, palm | evergreen broadleaf (995), photinia (211), palm (102), olive (51) |

All 316 census species have a class. None falls back on `veg:class`.

**Load, reload, undo**

```bash
python cim-database/dynamizer/trees/load_tree_phenology.py                     # dry run (rolls back)
python cim-database/dynamizer/trees/load_tree_phenology.py --replace --commit  # after editing phenology.py
python cim-database/dynamizer/trees/load_tree_phenology.py --revert --commit   # trees back on proto_<shape>
```

- The run takes about a minute.
- **Revert:**
  - It deletes the Dynamizers, the copied prototypes, the `mat_leaf_*` materials and the tree attributes.
  - It was tested in one transaction: the tree → prototype mapping and all row counts came back identical.
  - It does not restore the trees' `last_modification_date` and `reason_for_update`.
- **Left in place:** the original `proto_<shape>` prototypes and `mat_crown_<shape>` materials, now unused.

**Query:** the colour class and calendar of one tree.

```sql
SELECT c.gmlid, v.species, a.strval AS class, d.attributeref, left(ts.dynamicdatatvp, 200)
FROM citydb.cityobject c
JOIN citydb.solitary_vegetat_object v ON v.id = c.id
JOIN citydb.cityobject_genericattrib a ON a.cityobject_id = c.id AND a.attrname = 'crown_colour_class'
JOIN citydb.cityobject dc ON dc.gmlid = 'DYN_tree_leaf_' || a.strval
JOIN citydb.dym_dynamizer d ON d.id = dc.id
JOIN citydb.dym_atomictimeseries ts ON ts.id = d.dynamicdata_id
WHERE c.gmlid = 'tree_756433';
```

## 2. Gateway

`GET /api/v1/dynamizer/appearance?lineage=dyn_tree_phenology_torino[&at=2025-11-01T12:00:00+01:00]`
returns the Dynamizers whose `attributeRef` points into an appearance. For each one:
- the target (`X3DMaterial` `mat_leaf_<class>`, `diffuseColor`);
- its attributes;
- the parsed TVP points (`value` as RGB, plus `hex`).

With `at`, it also returns `valueAt`: the interpolated colour and the phase of the nearer keyframe.
`cycle=P1Y` maps any year onto the calendar. The live tests are in `citydb_gateway/tests/test_live_dynamizer.py`.

## 3. Viewer

**Layer:** `trees_to_3dtiles.py` builds the instanced tree layer from the database.
- **Placement:** each tree is a GPU instance (`EXT_mesh_gpu_instancing`) of its shape prototype, placed
  and scaled from its implicit geometry.
- **Click:** crowns are features (`EXT_instance_features` + `EXT_structural_metadata`). A click shows
  gmlid, species, class, Dynamizer, material, height, crown, age and site.
- **Loading:** a 500 m grid, with cells loading within about 2 km of the camera.
- **Size:** 49 MB for the whole city, against 1.4 GB for the KML/COLLADA tree export.

**Page:** `http://130.192.238.11:28000/data/tree-time/index.html?<viewer parameters>`. The links are in
`viewer/viewer_link_tree_time.txt`: the full Torino scene with this layer in place of the KML trees,
one opening today and one at 1 November.

**What `tree-phenology.js` does**
- **Data:** it reads the 36 Dynamizers from the gateway, then interpolates each class colour at the
  Cesium clock date.
- **Styling:**
  - It restyles the layer by `crown_colour_class`, at most 5 times a second while playing.
  - Trunks carry no feature id, so they stay brown.
  - It turns the sky's image-based light down on this layer (`imageBasedLightingFactor 0.2, 0`).
    Otherwise flat crown colours render as pastels.

**Using it**
- **Panel:** today's date and season, ▶ play the year (1 day/s to 1 month/s), and jump to a month.
- **Legend:** grouped by habit, with the live colour, tree count and phase of each class. Click a
  class to show only its trees.
- **Hover:** species, class and colour.
- **Without the add-on** (stock client), the layer shows the summer colours.

**URL parameters:** `tree_lineage`, `tree_layer`, `tree_speed`, `dyn_gateway`, plus the client's
`dayTime`. With no `dayTime`, the page opens today.

**Publish and test**

```bash
python cim-database/dynamizer/trees/trees_to_3dtiles.py /tmp/torino_trees_3dtiles
cim-database/dynamizer/trees/viewer/publish.sh /tmp/torino_trees_3dtiles   # page + tiles
python cim-database/dynamizer/trees/viewer/test_headless.py <out_dir>
```

The headless test runs real Chrome with SwiftShader against the deployed page. On 12 Apr, 15 Jul,
28 Oct and 12 Nov 2025 and on 20 Jan 2027, it checks that every loaded tree has its class colour from
the gateway (4,293 trees, 36 classes in view). It also picks a tree and saves screenshots.
