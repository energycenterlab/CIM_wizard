# Attribute catalogue: what the Torino CIM needs a feature calculator method for

Written 2026-12-21 for the cis pipeline (`features/`), the Synthesizer ADE 1.1 on 3DCityDB 65432 and the
applications that read the city model. One row per attribute. The **name** is the shared vocabulary name
(`features/synthesis_vocabulary.py`), so every synthesis writes it the same way; **G** marks a geometry,
stored per synthesis as `syn:geometryEstimate` (ADE 1.1), the others as `syn:attributeEstimate`.

**Used by:** E = EUReCA contract (`citydb_gateway` `/eureca/contracts`), P = EnergyPlus IDF (`/idf/contracts`),
S = solar PV (Solar API), D = demography / census, V = 3D viewer and Dynamizers.
**Today in cis:** done = computed and written · partial = one fixed method, a constant, or not written ·
missing = no method yet. **Methods** are a fallback chain, best first; each method is a feature calculator
function whose name becomes the `syn:SynthesisMethod` gml:id.

## 1. Building: identity and location

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 1 | `cim:buildingId` | – | gml:id `b_<n>` | all | done: `assign_project_building_ids` | same footprint → IoU ≥ 0.8 → new number; later cadastral parcel |
| 2 | `cim:address`, `cim:addressConfidence` | – | bldg:address | D, V | done: `assign_buildings_to_addresses`, `confidence_from_building_distance` | civic points (Voronoi) → OSM `addr:*` |
| 3 | `cim:censusSection` | – | estimate | D | partial: `assign_polygons_to_zones` only feeds the census check | largest overlap with ISTAT sections → centroid in section |
| 4 | `cim:buildingUse` | – | bldg:function, usage zone type | E, P, D | partial: DBGT `categoria_uso` | DBGT land use → OSM `building=*` → activities at the civic points → residential (estimate) |
| 5 | `cim:heritageProtected` | – | nrg3:bdgIsProtected | E | partial: DBGT `valenza_storica` read, not written | DBGT → MiC protection list → false |
| 6 | `cim:referencePoint` | – | nrg3:referencePoint | E (site latitude, longitude) | missing (the gateway derives it) | footprint centroid |

## 2. Building: geometry

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 7 | `cim:footprint` **G** | – | bldg:lod0FootPrint | all | done: DBGT (`reproject_footprints`) | DBGT → OSM → cadastre (one geometry estimate per source) |
| 8 | `cim:groundElevation` | m | z of the footprint | all | partial: DBGT `qt_suolo` only | DBGT `qt_suolo` → DTM (`load_dtm`, as for trees and lamps) → neighbours' median |
| 9 | `bldg:measuredHeight` | m | bldg:measuredHeight | E, P, S, V | partial: DBGT `altezza_edificio` only | DSM 10 cm → DSM 50 cm → DBGT height → eave − ground (`qt_gronda − qt_suolo`) → storeys × storey height → 12 m (estimate) |
| 10 | `cim:eaveHeight` | m | estimate | P, S | partial: DBGT `qt_gronda` | DBGT → DSM roof-edge percentile |
| 11 | `bldg:storeysAboveGround` | – | bldg:storeysAboveGround | E, P, D | done: `parse_floor_count` | DBGT floor string → height ÷ storey height (estimate) |
| 12 | `bldg:storeysBelowGround` | – | bldg:storeysBelowGround | P | missing: the `+s` suffix is only used inside `assign_storey_surfaces` | DBGT `+s` suffix → period rule → 0 |
| 13 | `bldg:storeyHeightsAboveGround` | m | bldg:storeyHeightsAboveGround | P | partial: height ÷ storeys | height ÷ storeys → archetype period (3.0–3.5 m) |
| 14 | `bldg:roofType` | – | bldg:roofType | S, V, P | partial: `build_rectangle_roofs` (gable if the rectangle fits ≥ 0.85, else flat) | DSM plane fit → rectangle fit → flat |
| 15 | `cim:roofPitch`, `cim:roofAzimuth` | deg | estimate (per roof surface) | S | partial: fixed 30° | DSM plane fit → rectangle fit at 30° |
| 16 | `bldg:lod1Solid` **G** | – | bldg:lod1Solid | V, E | partial: `add_building_boxes` computes, the writer leaves it out | footprint extruded by each synthesis's height (one geometry estimate per height method) |
| 17 | `bldg:lod2` boundary surfaces **G** | – | bldg:boundedBy … lod2MultiSurface | all | done: `build_lod2_surfaces` (schematic roofs) | DSM roof mesh (`add_dsm_roof_meshes`, `run_dsm`) → rectangle roof → flat roof |
| 18 | `bldg:Window` LoD3 **G** | – | bldg:opening | E, P, V | done: `generate_facade_openings` (5 m bays, WWR 0.20) | street-level imagery → archetype window ratio (TABULA, URBEM `w2f`) → 0.20 |
| 19 | `cim:grossFloorArea` | m² | nrg3:bdgArea (grossFloorArea) | E, D | missing | footprint × storeys → cadastre |
| 20 | `cim:netFloorArea` | m² | nrg3:bdgArea (netFloorArea), zone area | E (`net_floor_area`) | partial: thermal-zone area written | gross × archetype net factor (≈ 0.85) → EPC |
| 21 | `cim:grossVolume` | m³ | nrg3:bdgVolume, zone volume | E (`volume`), P | partial: thermal-zone volume written | closed LoD2 solid → footprint × height |
| 22 | `cim:compactnessRatio` | 1/m | estimate | E | partial: URBEM catalogue draw | envelope area ÷ volume from the LoD2 surfaces → URBEM catalogue |
| 23 | `cim:atticThermalStatus`, `cim:basementThermalStatus` | – | nrg3:bdgAtticThermalStatus, bdgBasementThermalStatus | P, E | missing | roof type (pitched → unheated attic), storeys below ground → archetype default |

## 3. Boundary surfaces and openings

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 24 | `cim:wallClass` (party, blind, exposed) | – | nrg3:bdgBdrySurfIsAdiabatic | E, P | done: `classify_wall_exposure` | wall pieces against neighbours (gap 0.5 m, shared ≥ 1 m) |
| 25 | `cim:surfaceAzimuth`, `cim:surfaceInclination` | deg | nrg3:bdgBdrySurfAzimuth, Inclination | E, P, S | done | from the surface geometry |
| 26 | `cim:surfaceArea`, `cim:opaqueArea` | m² | nrg3:bdgBdrySurfTotalSurfaceArea, OpaqueSurfaceArea | E, P | partial: total written, opaque missing | from the geometry minus openings |
| 27 | `cim:windowToWallRatio` | 1 | nrg3:bdgBdrySurfOpeningToSurfaceRatio | E (`wwr`), P | done: from the openings | per synthesis from the archetype window ratio |
| 28 | `cim:skyViewFactor` | 1 | nrg3:bdgBdrySurfSkyViewFactor | P, S | missing | ray casting against the LoD2 neighbours → DSM horizon |
| 29 | `cim:adjacentBuilding` | – | nrg3:relatedTo | P (interzone surfaces) | partial: `neighbours` table | shared wall pieces |
| 30 | `cim:shadingObstacles` | – | (contract) | P (shading faces) | partial: the gateway builds them | LoD2 neighbours → + tree crowns |
| 31 | `cim:openingArea`, `cim:openingAzimuth` | m², deg | nrg3:bdgOpnArea, bdgOpnAzimuth | P | missing in the ADE (the geometry exists) | from the window geometry |

## 4. Envelope and constructions

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 32 | `cim:archetypePeriod` / `bldg:yearOfConstruction` | – | bldg:yearOfConstruction + estimate | all | done: DBGT epoch; TS_tabula, TS_urbem | DBGT epoch → cadastre → EPC year → ISTAT section age profile |
| 33 | `cim:archetype` | – | estimate | E, P | done: TS_tabula, TS_urbem | + EPC (TS_epc) |
| 34 | `cim:buildingTypology` | – | estimate | E, P | done: TS_tabula, TS_urbem | |
| 35 | `cim:uWall`, `cim:uRoof`, `cim:uFloor`, `cim:uCeiling`, `cim:uWindow`, `cim:uDoor` | W/(K·m²) | nrg3:LayeredConstruction uValue + estimate | E, P | done: TABULA (all), URBEM (wall, roof, window) | + EPC → + refurbishment-adjusted values |
| 36 | `cim:gWindow` | 1 | nrg3 gValue | E (`solar_heat_gain_coef`), P | partial: TABULA, not written on window constructions | TABULA → URBEM catalogue → 0.7 (EUReCA default) |
| 37 | `cim:windowType` (glazing, frame) | – | estimate | P | partial: TABULA `window_type_id` | TABULA → EPC |
| 38 | construction layers: material, thickness, conductivity, density, specific heat | m, W/(m·K), kg/m³, J/(kg·K) | nrg3:layer / SolidMaterial | P (layers), E (layers or U) | partial: reference tables loaded, file writes uValue only | TABULA layered constructions → U-value only (Material:NoMass) |
| 39 | `cim:constructionWeight` | – | nrg3:bdgConstructionWeight | E (`construction_weight`) | missing | archetype (period + typology; masonry → heavy) → layer heat capacity |
| 40 | `cim:heatCapacity` | J/K | nrg3 ThermalZone heatCapacity | E, P | missing | from the layers → from the weight class |
| 41 | `cim:airChangeRate` | 1/h | nrg3 ThermalZone infiltrationRate | E, P (`infiltration_ach`) | partial: URBEM only | URBEM catalogue → TABULA period airtightness → 0.3 |
| 42 | `cim:refurbished`, `cim:refurbishmentType`, `cim:refurbishmentYear` | –, –, year | nrg3:RefurbishmentMeasure | E, P | partial: TABULA (no year) | EPC → Torino building permits → TABULA distribution |

## 5. Usage, occupants and schedules

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 43 | `cim:numberOfUnits` | – | UsageZone numberOfBuildingUnits / BuildingUnit | E (`number_of_units`), D | missing | cadastre units → internal numbers at the civic points → census households split → floor area ÷ mean dwelling size |
| 44 | `cim:people` | – | Occupants numberOfOccupants | D, E, P | missing | census `P1` split by floor area → URBEM occupancy density × floor area |
| 45 | `cim:households` | – | estimate | D | missing | census `PF1` split by floor area |
| 46 | `cim:occupancyDensity` | 1/m² | estimate | E, P | done: URBEM | + people ÷ floor area |
| 47 | occupancy, lighting and equipment schedules | – | Occupants occupancyRate, internal gains schedule | E, P | partial: URBEM 8760-h schedules loaded, not linked per building | URBEM by use → EUReCA schedules |
| 48 | `cim:lightingPowerDensity`, `cim:equipmentPowerDensity` | W/m² | UsageZone internalHeatGains | E, P | done: URBEM | + UNI/TS 11300 defaults |
| 49 | heating and cooling setpoints and periods | °C, dates | UsageZone heatingSchedule, coolingSchedule | E, P | partial: URBEM daily hours | URBEM → UNI/TS 11300 (20 °C; climate zone E, 15 Oct–15 Apr, 14 h/day) |
| 50 | ventilation rate and schedule | 1/h | UsageZone ventilationSchedule | P | missing | UNI 10339 by use → natural ventilation only |
| 51 | `cim:isHeated`, `cim:isCooled` | – | nrg3 ThermalZone | E, P | done (written) | by use → air-conditioning share (census, EPC) |
| 52 | `cim:mixedUse` (ground-floor shops) | – | second UsageZone | E, P, D | missing | business addresses at the civic points → OSM shops |
| 53 | `cim:windowLightClass` | – | gen attribute + Dynamizer | V | done: `assign_window_light_classes` | |

## 6. Energy systems

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 54 | `cim:heatingSystem`, `cim:energyCarrier`, `cim:dhwSystem` | – | nrg3 device + estimate | E, P | done: TABULA | EPC → district-heating network → TABULA distribution |
| 55 | heat generator type and efficiency | 1 | nrg3 Boiler / HeatPump, DeviceOperation yearlyGlobalEfficiency | E, P | partial: `assign_heating_devices` (no efficiency) | EPC → TABULA performance cluster → EUReCA defaults |
| 56 | `cim:heatingPower`, `cim:coolingPower` | kW | device nominal power + estimate | E, P | done: URBEM | + design load (EN 12831 from U-values, volume, climate) |
| 57 | `cim:dhwTemperature`, `cim:dhwPower` | °C, kW | estimate | E, P | done: URBEM | |
| 58 | `cim:districtHeatingConnected` | – | estimate | E, P | missing | district-heating network buffer → census |
| 59 | `cim:pvArea`, `cim:pvPeakPower`, `cim:pvYield` | m², kW, kWh/y | nrg3 PhotovoltaicSystem | S | missing in cis (the Solar API on eclab3 computes it, schema `cim_solar`) | Solar API (external calculator) → roof area × coverage factor |
| 60 | solar thermal collectors | m² | nrg3 SolarThermalSystem | S, E | missing | EPC → none |

## 7. Performance (results, also kept as syntheses)

| # | Name | Unit | Stored as | Used by | Today in cis | Methods to provide |
|---|---|---|---|---|---|---|
| 61 | `cim:epcClass`, `cim:primaryEnergy` | –, kWh/(m²·y) | nrg3 energyPerformanceCertificate | E (calibration) | missing | Piedmont EPC open data (SIPEE) matched by address → TS_epc |
| 62 | `cim:heatingDemand` | kWh/(m²·y) | estimate | all | missing | EUReCA run → EnergyPlus run → TABULA reference value |
| 63 | `cim:performanceLevel` | – | estimate | E | done: TABULA cluster | |

## 8. Other city objects

| # | Object | Names | Today in cis | Methods to provide |
|---|---|---|---|---|
| 64 | Tree | species, `cim:treeHeight`, `cim:crownDiameter` | done: census measured → `estimate_tree_dimensions` by species | + LiDAR / DSM canopy |
| 65 | Tree | crown shape, crown colour class, ground height **G** (implicit geometry) | done: `classify_tree_shapes`, `assign_tree_colour_classes`, DTM | |
| 66 | Tree | `cim:canopyShading` for buildings | missing | crowns as shading obstacles (row 30) |
| 67 | Street lamp | position **G**, `cim:lampSource` | done: OSM → `place_street_lamps` along lit roads | municipal lighting inventory first, when available |
| 68 | Street lamp | mount type, `cim:lampHeight`, ground height | partial: estimated mount; road mesh → DTM | inventory → road class rule |
| 69 | Street lamp | `cim:lampPower`, light on/off | partial: dusk–dawn calendar; power missing | inventory → road-class wattage |
| 70 | Relief | DTM mesh **G**, ground class | done: `build_terrain_mesh` (20 m), BDTRE classes | DTM 5 m tiles |
| 71 | Road, water | draped polygons **G** | done: BDTRE | |
| 72 | Transit | lines, stops, tracks **G**, vehicles | done: GTFS + OSM; vehicles scheduled → live GTFS-RT | |
| 73 | Weather | hourly weather | done: EPW TMYx | + ARPA station years |

## Where the gaps block an application

- **EUReCA contract:** `cim:numberOfUnits` (43) and `cim:constructionWeight` (39) have no method. Net floor
  area and volume (20, 21) exist only on the thermal zone. The windows' g-value (36) is not written, so the
  contract falls back to 0.7.
- **EnergyPlus:** material layers (38), heat capacity (40), TABULA infiltration (41), schedules and
  setpoints (47, 49, 50).
- **Solar PV:** DSM heights and roofs (9, 14, 15, 17), sky view factor (28), the Solar API as an external
  calculator (59).
- **Demography:** census section, people and households (3, 44, 45).
- **Several syntheses of geometry** (ADE 1.1): height methods (9) give alternative LoD1 solids (16); DSM
  roofs give alternative LoD2 surfaces (17); window ratios give alternative openings (18).
