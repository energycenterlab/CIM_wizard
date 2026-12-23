# Building attributes by level of detail

What a building can carry at LoD0, LoD1, LoD2 (roof) and LoD3 (windows) in 3DCityDB 65432: CityGML 2.0 +
Energy ADE 3.0 beta 7 (`ng3`) + Dynamizer ADE 1.0 (`dym`) + Synthesizer ADE 1.1 (`syn`). Written 2026-12-22.
Methods and pipeline status per attribute: `cis/core_logic/attribute_catalogue.md`.

**How to read the tables**
- **Estimate name**: the `syn_attributeestimate.targetproperty`, for one value per synthesis. **(new)** = not yet
  in `synthesis_vocabulary.py` or the catalogue.
- **Placeholder**: the table and column that holds the value natively.
- **Source**: T = TABULA, U = URBEM, E = EPC, G = computed from geometry, O = other. "E" is what an Italian
  energy certificate normally reports; no EPC table is in the repo yet, so check it against the real export.
- URBEM (`urbem_catalogue_e_pie.csv`) has no efficiencies, emission systems or DHW generators: those columns are empty.
- Lists are cumulative: LoD2 has everything of LoD1, and so on.

## Three rules

1. **The LoD decides which object can carry the value.**

   | LoD | New object | New energy information |
   |---|---|---|
   | 0 | building (footprint) | keys to find an archetype |
   | 1 | building block, one thermal zone | whole-building values: one U per element type, systems, demand |
   | 2 | roof, wall and ground surfaces | values per surface: orientation, sky view, roof build-up, PV |
   | 3 | windows and doors | values per opening: glazing, shading, solar gains |

2. **LoD1 has no walls, roof or windows.** The Energy ADE puts a U-value on a construction, and a city object
   row links to only one (`ng3_cityobject.layered_construction_id`). So a LoD1 building cannot hold separate wall,
   roof, floor and window U-values natively. Store them as estimates on the building (`cim:uWall`, ...).
3. **Two ways to keep alternatives apart** (TS_tabula, TS_urbem, TS_epc):
   - a *value*: one `syn_attributeestimate` row on the building or surface;
   - an *object* (boiler, PV collector, thermal zone, Dynamizer): one object per synthesis, with
     `syn_objectorigin.generatedin_id` set. This works for city objects only. Certificates, resources,
     refurbishment measures and constructions are plain features in the XSD and cannot carry `syn:origin`.

---

## LoD0: footprint

Mostly the keys that select an archetype.

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Footprint geometry | `cim:footprint` (geometry estimate) | – | `building.lod0_footprint_id` | O |
| Footprint area | `cim:footprintArea` (new) | m² | `ng3_qualified_attribute` type `footprintArea` | G |
| Address | `cim:address` | – | `address` through `address_to_building` | O |
| Use | `cim:buildingUse` | – | `building.function`, `building.usage` | O, E |
| Building type | `cim:buildingTypology` | – | `ng3_building.type` (`single-family house`, `multi-family house`, `apartment block`, ...) | T, U |
| Construction year or period | `cim:archetypePeriod` | year | `building.year_of_construction` (a year only; the period needs the estimate) | O, E |
| Height | `bldg:measuredHeight` | m | `building.measured_height`; typed heights in `ng3_qualified_attribute` (QualifiedHeight) | O |
| Storeys above and below ground | `bldg:storeysAboveGround`, `bldg:storeysBelowGround` | – | `building.storeys_above_ground`, `building.storeys_below_ground` | O |
| Protected building | `cim:heritageProtected` | – | `ng3_building.is_protected` | O |
| Archetype code | `cim:archetype` | – | estimate only | T, U |
| Ground elevation | `cim:groundElevation` | m | estimate only | O |
| Census section, people, households | `cim:censusSection`, `cim:people`, `cim:households` | – | estimate only | O |
| Network connection (gas, district heating) | `cim:districtHeatingConnected` | – | `ng3_utl_ntw_connection.network_type`, `ng3_utl_ntw_connection.connection_status` | O, E |
| Local weather | – | – | `ng3_weather_data`, usually on a WeatherStation shared by all buildings | O |

---

## LoD1: block model

### 1a. Envelope (archetype values, one per building)

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| U wall | `cim:uWall` | W/(m²K) | estimate only at LoD1 (rule 2) | T, U |
| U roof | `cim:uRoof` | W/(m²K) | estimate only at LoD1 | T, U |
| U ground floor | `cim:uFloor` | W/(m²K) | estimate only at LoD1 | T |
| U top-floor ceiling | `cim:uCeiling` | W/(m²K) | estimate only at LoD1 | T |
| U window | `cim:uWindow` | W/(m²K) | estimate only at LoD1 | T, U |
| U door | `cim:uDoor` | W/(m²K) | estimate only at LoD1 | T |
| Window g-value | `cim:gWindow` | 1 | estimate only at LoD1 | T, U |
| Window type (glazing, frame) | `cim:windowType` | – | estimate only | T |
| Window-to-floor ratio | `cim:windowToFloorRatio` | 1 | estimate only | U |
| Exterior wall, party wall, roof and ground area | `cim:exteriorWallArea`, `cim:partyWallArea`, `cim:roofArea`, `cim:groundArea` (new) | m² | `ng3_qualified_attribute` types `totalWallSurfaceArea`, `totalPartyWallSurfaceArea`, `totalRoofArea`, `totalGroundSurfaceArea` | G |
| Whole envelope area | `cim:envelopeArea` (new) | m² | `ng3_qualified_attribute` type `totalExteriorEnvelopeArea` | G, E |
| Compactness (envelope area / volume) | `cim:compactnessRatio` | 1/m | estimate only | G, U, E |
| Construction weight | `cim:constructionWeight` | – | `ng3_building.constr_weight` (`veryLight`, `light`, `medium`, `heavy`) | T |
| Attic and basement status | `cim:atticThermalStatus`, `cim:basementThermalStatus` | – | `ng3_building.attic_thm_status`, `ng3_building.basement_thm_status` (`isOnlyHeated`, `isNeitherHeatedNorCooled`, ...) | O |
| Refurbishment | `cim:refurbished`, `cim:refurbishmentType`, `cim:refurbishmentYear` | – | `ng3_refurbishment_measure.type`, `ng3_refurbishment_measure.end_date` (the XSD requires the end date) | T, E |

### 1b. Areas, volumes and the thermal zone

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Gross and net floor area | `cim:grossFloorArea`, `cim:netFloorArea` | m² | `ng3_qualified_attribute` types `grossFloorArea`, `netFloorArea` | G, E |
| Heated and cooled floor area | `cim:heatedArea`, `cim:cooledArea` (new) | m² | `ng3_qualified_attribute` types `heatedArea`, `cooledArea` | E |
| Gross and heated volume | `cim:grossVolume`, `cim:heatedVolume` (second is new) | m³ | `ng3_qualified_attribute` types `grossVolume`, `heatedVolume` | G, E |
| Heated, cooled | `cim:isHeated`, `cim:isCooled` | – | `ng3_building_partition.is_heated`, `ng3_building_partition.is_cooled` | U, E |
| Infiltration | `cim:airChangeRate` | 1/h | `ng3_building_partition.infiltration_rate` | U |
| Heat capacity | `cim:heatCapacity` | J/K | `ng3_building_partition.heat_capacity` | T (layers) |

### 1c. Use, people and internal gains (usage zone)

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Dwellings | `cim:numberOfUnits` | – | `ng3_building_partition.num_of_building_units` | O |
| Occupants | `cim:people`, `cim:occupancyDensity` | –, 1/m² | `ng3_occupants.num_of_occupants` (the density is an estimate) | U, O |
| Occupant heat | `cim:occupantHeat` (new) | W/person | `ng3_occupants.heat_diss` | U |
| Internal gains, total | `cim:internalGains` (new) | W/m² | `ng3_building_partition.int_heat_gains` | U (occupants + lighting + equipment) |
| Lighting power | `cim:lightingPowerDensity` | W/m² | density: estimate; total power: LightingDevice `ng3_device.installed_power` | U |
| Equipment power | `cim:equipmentPowerDensity` | W/m² | density: estimate; total power: GenericElectricalDevice `ng3_device.installed_power` | U |
| Heating and cooling setpoint, setback | `cim:heatingSetpoint`, `cim:heatingSetback`, `cim:coolingSetpoint` (new) | °C | `ng3_schedule.usage_value`, `ng3_schedule.idle_value`, linked by `ng3_building_partition.heating_schedule_id` and `ng3_building_partition.cooling_schedule_id` | U |
| Heating and cooling hours | `cim:heatingHoursPerDay`, `cim:coolingHoursPerDay` | h | `ng3_schedule.start_usage_time`, `ng3_schedule.end_usage_time` | U |
| Ventilation rate | `cim:ventilationRate` (new) | l/(s·person) | `ng3_schedule` through `ng3_building_partition.ventilation_schedule_id` | U |

### 1d. Energy plants

A plant is a device attached to the building (`ng3_device.cityobject_id`); its class says what it is.

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Heating system (centralised, autonomous) | `cim:heatingSystem` | – | estimate only | T, U, E |
| Generator type | `cim:heatGenerator` (new) | – | class of the device: Boiler, HeatPump, GenericDevice (e.g. district-heating substation) | T, U, E |
| Heating power | `cim:heatingPower` | kW | `ng3_device.installed_power` | U, E |
| Efficiency or COP | `cim:heatingEfficiency` (new) | 1 | `ng3_device.nominal_efficiency`, meaning in `ng3_device.efficiency_indicator` | E, O (EUReCA defaults) |
| Condensing boiler | `cim:hasCondensation` (new) | – | `ng3_device.has_condensation` | E |
| Heat pump source and rating temperatures | `cim:heatSource` (new) | –, °C | `ng3_device.heat_source`, `ng3_device.cop_source_temp`, `ng3_device.cop_operation_temp` | E |
| Year of manufacture | `cim:generatorYear` (new) | year | `ng3_device.year_of_manufacture` | E |
| Service and seasonal efficiency | `cim:seasonalEfficiency` (new) | 1 | `ng3_device_operation.type` (`spaceHeating`, `domesticHotWater`, `spaceCooling`, ...), `ng3_device_operation.yearly_global_efficiency` | E |
| Emission system (radiators, fan coils, floor) | `cim:emissionSystem` (new) | – | estimate only | E, O (EUReCA defaults) |
| Hot water system, power, temperature | `cim:dhwSystem`, `cim:dhwPower`, `cim:dhwTemperature` | –, kW, °C | the DHW device; stored temperature in `ng3_storage_device.preparation_temp` | T, U, E |
| Hot water tank | `cim:dhwStorageVolume` (new) | m³ | `ng3_storage_device.volume`, `ng3_storage_device.thm_losses_factor` | E |
| Cooling system and power | `cim:coolingSystem` (new), `cim:coolingPower` | –, kW | GenericDevice or HeatPump: `ng3_device.installed_power` | U, E |
| Battery | `cim:batteryCapacity` (new) | kWh | `ng3_storage_device.power_capacity`, `ng3_storage_device.batt_techn` | O |
| Energy carrier | `cim:energyCarrier` | – | `ng3_resource.energy_carrier` (`naturalGas`, `electricity`, `hotWater`, ...); district heating is `ng3_resource.source` = `districtHeating` | T, U, E |

### 1e. Performance and demand

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| EPC class | `cim:epcClass` | A4…G | `ng3_energy_perf_cert.label` | E |
| EPC index (non-renewable primary energy) | `cim:primaryEnergy` | kWh/(m²a) | `ng3_energy_perf_cert.value` | E |
| EPC dates, method, link | – | – | `ng3_energy_perf_cert.issue_date`, `ng3_energy_perf_cert.expiration_date`, `ng3_energy_perf_cert.cert_method`, `ng3_energy_perf_cert.cert_uri` | E |
| Heating, cooling, DHW and electricity demand | `cim:heatingDemand`, `cim:coolingDemand`, `cim:dhwDemand`, `cim:electricityDemand` (last three new) | kWh/a or kWh/(m²a) | `ng3_resource.amount` with `ng3_resource.enduse`, `ng3_resource.type` (`useful`, `final`, `primary`), `ng3_resource.operation_type` = `demands` | E, O (EUReCA, EnergyPlus) |
| Peak load | `cim:peakHeatingLoad` (new) | kW | `ng3_resource.maximum_load` | O |
| CO₂, cost | `cim:co2Emissions`, `cim:energyCost` (new) | kg/a, €/a | `ng3_resource.co2_equivalent`, `ng3_resource.costs_money` | E, O |
| Performance level | `cim:performanceLevel` | – | estimate only | T |

An EPC in Italy normally covers one dwelling, not the building. Attach it to a BuildingUnit
(`ng3_energy_perf_cert.building_partition_id`), and write the building value as an estimate, for example the
area-weighted mean of its units.

**Dynamizer at LoD1:** hourly heating and cooling load, indoor temperature, internal gains, device power, meters.

---

## LoD2: roof

Now the roof is an object (RoofSurface), so each slope has its own values. Walls and ground surfaces take the
same `ng3_thematic_surface` columns.

### 2a. Geometry-driven

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Roof type | `bldg:roofType` | – | `building.roof_type` | O |
| Area | `cim:surfaceArea` | m² | `ng3_thematic_surface.total_surf_area` | G |
| Opaque area, opening ratio (skylights) | `cim:opaqueArea`, `cim:windowToWallRatio` | m², 1 | `ng3_thematic_surface.opaque_surf_area`, `ng3_thematic_surface.open_to_surf_ratio` | G |
| Orientation | `cim:roofAzimuth` | deg | `ng3_thematic_surface.azimuth` | G |
| Tilt | `cim:roofPitch` | deg | `ng3_thematic_surface.inclination` | G |
| Sky and ground view factor | `cim:skyViewFactor`, `cim:groundViewFactor` (second is new) | 1 | `ng3_thematic_surface.sky_view_factor`, `ng3_thematic_surface.ground_view_factor` | G |
| Zone below the roof | – | – | `ng3_them_surf_to_thermal_zone` | G |

### 2b. Roof construction

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| U-value | `cim:uRoof` | W/(m²K) | `ng3_layered_construction.u_value`, linked by `ng3_cityobject.layered_construction_id` | T, U |
| Thickness | `cim:surfaceThickness` (new) | m | `ng3_thematic_surface.thickness` | T |
| Heat capacity | `cim:surfaceHeatCapacity` (new) | J/(m²K) | `ng3_thematic_surface.heat_capacity` | T (layers) |
| Layers: order, thickness | – | m | `ng3_layer.thickness`, `ng3_layer.material_id` | T |
| Material: conductivity, density, specific heat | – | W/(mK), kg/m³, J/(kgK) | `ng3_material.thm_conductivity`, `ng3_material.density`, `ng3_material.spec_heat_capacity` | T |
| Embodied energy and carbon | – | per kg | `ng3_material.embodied_energy`, `ng3_material.embodied_carbon` | O |
| Albedo | `cim:roofAlbedo` (new) | 1 | `ng3_optical_property`, class Reflectance: `ng3_optical_property.fraction`, `outside`, `solar` | U |
| Emissivity | `cim:roofEmissivity` (new) | 1 | `ng3_optical_property`, class Emissivity, `outside` | U |
| Insulated roof | `cim:roofInsulated` (new) | – | on the building: `ng3_refurbishment_measure.type` = `insulatedRoof` | T, E |
| Green or cool roof | `cim:roofCover` (new) | – | estimate only | O |

### 2c. Solar

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Yearly irradiation | `cim:roofIrradiation` (new) | kWh/(m²a) | `ng3_weather_data.yearly_value`, type `globalSolarIrradiance`, on the roof surface | O (Solar API) |
| Shading | `cim:shadowingFactor` (new) | 1 | `ng3_weather_data.yearly_value`, type `shadowingFactor` | O |
| Suitability for PV | `cim:pvSuitability` (new) | 0–1 | `ng3_suitability.value`, `ng3_suitability.reason` (its code list is empty: define your own codes) | O |
| PV area | `cim:pvArea` | m² | PhotovoltaicCollector: `ng3_solar_collector.module_area`, geometry `ng3_solar_collector.lod2_multi_surface_id` | O, E |
| PV peak power, module efficiency | `cim:pvPeakPower`, `cim:pvEfficiency` (second is new) | kWp, 1 | `ng3_device.installed_power`, `ng3_device.nominal_efficiency` | O, E |
| PV cell, tilt, azimuth | – | –, deg | `ng3_solar_collector.cell_type`, `ng3_solar_collector.inclination`, `ng3_solar_collector.azimuth` | O |
| PV yield | `cim:pvYield` | kWh/a | `ng3_resource.amount`, `operation_type` = `produces`, `status` = `actual` or `potential` | O (Solar API) |
| Solar thermal | `cim:solarThermalArea` (new) | m² | SolarThermalCollector: `ng3_solar_collector.aperture_area`, `ng3_solar_collector.opt_efficiency`, `ng3_solar_collector.lin_heat_loss_coeff` | E, O |

`ng3_resource.status` = `potential` keeps the PV that *could* be built apart from the PV that exists.

**Dynamizer at LoD2:** hourly irradiance per slope, PV production, roof surface temperature.

---

## LoD3: windows

Each window is an object (`opening`), so gains and losses can be computed per window.

| Attribute | Estimate name | Unit | Placeholder | Source |
|---|---|---|---|---|
| Area | `cim:openingArea` | m² | `ng3_opening.area` | G |
| Orientation, tilt | `cim:openingAzimuth`, `cim:openingInclination` (second is new) | deg | `ng3_opening.azimuth`, `ng3_opening.inclination` | G |
| Sky and ground view factor | `cim:skyViewFactor`, `cim:groundViewFactor` (second is new) | 1 | `ng3_opening.sky_view_factor`, `ng3_opening.ground_view_factor` | G |
| Window-to-wall ratio (on the wall) | `cim:windowToWallRatio` | 1 | `ng3_thematic_surface.open_to_surf_ratio` | G, U |
| U-value | `cim:uWindow` | W/(m²K) | `ng3_layered_construction.u_value` | T, U |
| g-value | `cim:gWindow` | 1 | `ng3_layered_construction.g_value` | T, U |
| Glazed share (1 − frame share) | `cim:glazingRatio` (new) | 1 | `ng3_layered_construction.glazing_ratio` | O |
| Transmittance: solar, visible, infrared | `cim:visibleTransmittance` (new) | 1 | `ng3_optical_property`, class Transmittance, `ng3_optical_property.wavelength_range` | O |
| Emissivity (low-e glass) | `cim:windowEmissivity` (new) | 1 | `ng3_optical_property`, class Emissivity | O |
| Glass panes and gas gap | – | m, m²K/W | `ng3_layer`; the gap is a Gas: `ng3_material.r_value`, `ng3_material.is_ventilated` | T |
| Window type (glazing, frame) | `cim:windowType` | – | `ng3_layered_construction.library_code` or the estimate | T |
| Replaced windows | `cim:windowsReplaced` (new) | – | on the building: `ng3_refurbishment_measure.type` = `changedWindows` | T, E |
| Shading device: type, side | `cim:shadingType` (new) | – | MovableShadingDevice on the window: `ng3_device.type` (`curtain`, `shutter`, `blind`), `ng3_device.installation_side` | O |
| Shading device: cover, transmittance | `cim:shadingCoverRatio` (new) | 1 | `ng3_device.max_cover_ratio`, `ng3_device.transmittance_id` | O |
| Shading schedule | – | – | `ng3_device_operation.schedule_id`, `ng3_device_operation.type` = `shading` | O |
| Fixed shading on the window | `cim:windowShadowingFactor` (new) | 1 | `ng3_weather_data.yearly_value`, type `shadowingFactor` | G |
| Air permeability, openable share | `cim:windowAirPermeability`, `cim:openableRatio` (new) | m³/(h·m²), 1 | estimate only | O |
| Doors: U-value | `cim:uDoor` | W/(m²K) | `ng3_layered_construction.u_value` on the Door | T |

**Dynamizer at LoD3:** window light on and off (already used in the viewer), shading position, window opening,
solar gain per window.

**Volume:** 65432 has 1,406,058 windows. If a value is the same for all windows of a building, as archetype U and
g are, write **one** estimate on the building. Use per-window rows only for values that differ between windows,
such as orientation, view factors and shadowing.

---

## What 65432 holds today (22 Dec 2026)

| | Filled | Empty |
|---|---|---|
| LoD0 | height and function (52,002 of 52,003 buildings), storeys above ground (49,603), footprint area, protected flag | footprint geometry; storeys below ground; year of construction (only 1,759); building type |
| LoD1 | gross floor area, gross volume, heated flag | LoD1 geometry; construction weight; attic and basement status; infiltration; heat capacity |
| LoD2 | surface geometry; area, azimuth, tilt and adiabatic flag; U-values in 76 constructions | sky view factor, opaque area, thickness, heat capacity, layers |
| LoD3 | window geometry; opening ratio on walls | all `ng3_opening` columns, g-values, links from windows to a construction |
| Devices, EPCs, refurbishment, occupants, resources | – | all |
| Syntheses | – | none loaded |

The surface figures come from a 1% sample of rows.
