# 3DCityDB schema card: Torino on cloud3

This card is the schema context for citydb_assist. It goes into the system prompt for training, evaluation and the agent. Every statement below was checked on the live database on 2026-11-23.

## The database

| | |
|---|---|
| Host | cloud3 = eclab-cloud3, 130.192.238.11, port **65432**, database `citydb`, schema `citydb` |
| Version | 3DCityDB **4.4.0** on PostgreSQL 13.8 + PostGIS 3.2.3 (no SFCGAL, so no `ST_3DArea`) |
| CRS | **EPSG:32632** (WGS 84 / UTM 32N), metres. Z values are metres above sea level. |
| ADE | Energy ADE 3.0 beta 7, table prefix **`ng3_`** |
| Content | 52,002 buildings, 104,969 trees, 5,818 TIN relief tiles, 6,508 roads, 444 water bodies |

User coordinates come in WGS84 lon/lat. Convert them before any spatial test:
`ST_Transform(ST_SetSRID(ST_MakePoint(lon, lat), 4326), 32632)`.
Convert results back with `ST_Transform(geom, 4326)`.

## Object class ids

The core CityGML ids are the same in every 3DCityDB 4.x, so SQL can use them as literals. ADE ids depend on the installation, so SQL should look up ADE classes by `objectclass.classname`.

| id | class | table |
|---:|---|---|
| 7 | SolitaryVegetationObject | `solitary_vegetat_object` |
| 9 | WaterBody | `waterbody` |
| 11 | WaterSurface | `waterboundary_surface` |
| 14 | ReliefFeature | `relief_feature` |
| 16 | TINRelief | `tin_relief` |
| 26 | Building | `building` |
| 27 | BuildingInstallation | `building_installation` |
| 32 / 33 / 34 / 35 | Floor / **Roof** / **Wall** / **Ground** surface | `thematic_surface` |
| 38 | BuildingWindow | `opening` |
| 45 | Road | `transportation_complex` |
| 47 | TrafficArea | `traffic_area` |
| 11081 (ADE) | ThermalZone | `ng3_building_partition` |
| 11051 (ADE) | LayeredConstruction | `ng3_layered_construction` |

## Join paths

```
cityobject (id, objectclass_id, gmlid, name, description, envelope)   <- every feature has a row here
 ├─ building (id = cityobject.id): function, class, measured_height, storeys_above_ground, roof_type, year_of_construction
 │   ├─ thematic_surface (building_id = building.id, objectclass_id 33/34/35)
 │   │    ├─ surface_geometry (root_id = thematic_surface.lod2_multi_surface_id AND geometry IS NOT NULL)  -> polygons Z
 │   │    ├─ opening_to_them_surface (thematic_surface_id) -> opening (windows, objectclass 38)
 │   │    ├─ ng3_thematic_surface (id = thematic_surface.id): total_surf_area, azimuth, inclination
 │   │    └─ ng3_cityobject (id = thematic_surface.id).layered_construction_id
 │   │          -> ng3_layered_construction (u_value) + cityobject (name = TABULA construction code)
 │   └─ ng3_building_partition (building_id): one row per ThermalZone; is_heated, is_cooled
 │        ├─ cityobject (id = partition.id): name 'residential zone', description 'levels 0 to 4'
 │        ├─ ng3_qualified_attribute (building_partition_id): type, value, value_uom
 │        └─ ng3_them_surf_to_thermal_zone (thermal_zone_id) -> thematic_surface copies (see trap 1)
 ├─ solitary_vegetat_object: species, class, height, crown_diameter, lod2_implicit_ref_point (POINT Z, GiST)
 ├─ tin_relief (surface_geometry_id -> surface_geometry.root_id, triangles); relief_feature tiles via relief_feat_to_rel_comp
 ├─ transportation_complex (Road): function; traffic_area (transportation_complex_id): surface_material, lod2_multi_surface_id
 ├─ waterbody: class; waterbod_to_waterbnd_srf -> waterboundary_surface.lod2_surface_id -> surface_geometry
 └─ cityobject_genericattrib (cityobject_id, attrname, strval / intval / realval)
```

## What holds data

**Building.** `function` has 3 values: 'residential building' (47,075), 'office building' (2,693), 'building for education and research' (2,234). `class` holds the same split in other words ('habitation', 'administration', 'schools, education, research'). `measured_height` is set for every building. `storeys_above_ground` is set for 49,603. `roof_type` uses the SIG3D codes '1000' = flat and '3100' = gabled. `year_of_construction` is a DATE and is set for only 1,759 new buildings (2013–2026). `usage` is empty. Buildings have no LoD0 footprint and no LoD2 solid: their geometry is in the thematic surfaces. `gmlid` looks like `b_9052`.

**Energy ADE.** There are 56,241 ThermalZones, at least one per building. Each zone has 3 qualified attributes: `footprintArea` [m^2], `grossFloorArea` [m^2] and `grossVolume` [m^3]. `is_heated` / `is_cooled` are numeric 0/1. Every surface has `total_surf_area` [m^2], `azimuth` and `inclination` [decimal degrees] in `ng3_thematic_surface`. Azimuth is the compass bearing of the outward normal: 0 = N, 90 = E, 180 = S, 270 = W, and -1 means horizontal. Inclination is 0 for a flat roof facing up, 90 for a wall and 180 for a ground slab. There are 76 LayeredConstructions with a `u_value` [W/(m^2 K)]. They are TABULA archetypes, and the name encodes archetype, period and element, for example `RES_APPBLOCK_1961-1970_E_PIE_wall` or `OFF_2011-_E_PIE_roof`. The archetypes are RES_APPBLOCK, RES_SINGLE, OFF and EDUC. The periods are -1930 … 2011-. The elements are wall and roof. **Constructions cover only 44,563 of the 52,002 buildings:** 94% of residential, 10% of office and 5% of education buildings. An empty U-value result usually means no construction is assigned, not that the query is wrong. **These tables are empty in Torino:** schedules, occupants, devices, EPCs, weather data, time series, materials, layers and openings (`ng3_opening`). Answer questions about them with "no data".

**Trees.** All trees have `class` ('deciduous tree', …), `height` and `crown_diameter`. `species` is set for 96,910 trees. `function` and `trunk_diameter` are empty. `height` is double precision, so cast it before `ROUND`: `ROUND(AVG(height)::numeric, 1)`. The generic attributes are `site` ('MAN6-132 / Parco del Valentino'), `age_class` (adulto, giovane, neoimpianto, veterano, '(non specificata)'), `shape_group` (large_broadleaf, …) and `dimension_source` (measured / estimated). `gmlid` looks like `tree_712012`.

**Relief.** There are 2,420 ReliefFeatures, which are tiles such as `relief_0_16`. They hold 5,818 TINReliefs at LoD2, about 600k triangles in all, with Z from about 202 to 706 m. Each TINRelief has the generic attribute `ground_class`: ground, green, forest or agriculture.

**Roads.** There are 6,508 Roads, one TrafficArea each. Road `function` is in Italian: 'tronco ordinario', 'parcheggio', 'rotatoria', 'incrocio', 'pedestrian area', 'in area di pertinenza'. TrafficArea `surface_material` is 'pavimentato' or 'Non conosciuto'. The Road generic attributes are `position` ('a raso' = at grade, 'su ponte/viadotto/cavalcavia' = on a bridge) and `bdtre_class`.

**Water.** There are 444 WaterBodies. `class` is 'watercourse', 'reservoir' or 'standing water'. The geometry is on the WaterSurface.

## Traps

1. **Every roof, wall, ground and floor surface is stored twice.** One copy has `building_id` set. It carries the geometry, the windows and the construction, but `open_to_surf_ratio` is NULL. The other copy has `building_id` NULL. It is the thermal-zone boundary, is reached through `ng3_them_surf_to_thermal_zone`, and carries `open_to_surf_ratio` (the window-to-wall ratio). Floor surfaces (32) exist only as zone copies. Count and sum surfaces through `building_id`. Read the window-to-wall ratio through the thermal-zone path. If you skip this, every count and area comes out twice as large.
2. **`thematic_surface.lod2_multi_surface_id` points to the root of a geometry tree.** Join `surface_geometry` on `root_id` and filter `geometry IS NOT NULL`. Joining on `id` returns the empty root.
3. **No SFCGAL.** `ST_Area` on 3D polygons returns the projected 2D area. That is right for ground surfaces and footprints but wrong for walls and sloped roofs. For true surface area use `ng3_thematic_surface.total_surf_area`.
4. **Construction period.** `year_of_construction` is almost always empty. Take the building period from the TABULA name of the wall construction: `substring(c.name FROM '_(-?[0-9]{4}(?:-[0-9]{4})?-?)_')`.
5. **`cityobject.envelope` is a 3D box polygon.** Use it for fast 2D spatial filters (it has a GiST index) and for absolute heights (`ST_ZMin` / `ST_ZMax`). Do not use it for river proximity: a river's envelope covers half the city.
6. **Generic attributes are rows.** Filter `attrname` and read the typed column (`strval`, `intval`, `realval`). Join the table once per attribute.
7. **Spatial joins against large polygons are slow on the envelope index.** That index also holds 4.6M wall surfaces. To test buildings against a river or a land class, union and buffer the zone once in a `MATERIALIZED` CTE. Then test `ST_Intersects(zone.g, ST_Force2D(co.envelope))` with `objectclass_id = 26`. On the river question this cut the time from 73 s to 2.7 s (seed X_01).
8. **Read-only.** The assistant never writes. Refuse INSERT, UPDATE, DELETE and DDL.
