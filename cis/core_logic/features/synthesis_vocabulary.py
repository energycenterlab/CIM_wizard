"""The attribute names every synthesis writes, so syntheses of one city model can be compared side by side.

A synthesis (Synthesizer ADE `syn:AttributeEstimate`) stores one value per building and attribute under
`syn:targetProperty`. Each source names its quantities its own way (`u_wall` in TABULA, `U-value of the wall`
in URBEM), so every source is mapped onto the one list below. A new synthesis (e.g. energy performance
certificates) adds its own mapping and reuses these names; a quantity no source had before gets a new row.

VOCABULARY: name -> (uom or None for text, description). Units follow the Energy ADE writer's style
(`W/(K*m^2)`, `m^2`); `1` = dimensionless, `Cel` = degree Celsius (UCUM).
TABULA, URBEM: source column -> (name, feature calculator function that computed the column).
"""

U = "W/(K*m^2)"

VOCABULARY = {
    "cim:archetype": (None, "archetype code of the source's catalogue"),
    "cim:buildingTypology": (None, "building typology of the source (TABULA SFH / MFH / AB, URBEM subtype)"),
    "cim:archetypePeriod": (None, "construction period of the archetype, 'YYYY-YYYY' or '-YYYY'"),
    "cim:uWall": (U, "U-value of the external walls"),
    "cim:uRoof": (U, "U-value of the roof"),
    "cim:uCeiling": (U, "U-value of the top-floor ceiling"),
    "cim:uFloor": (U, "U-value of the ground floor"),
    "cim:uWindow": (U, "U-value of the windows"),
    "cim:uDoor": (U, "U-value of the external doors"),
    "cim:gWindow": ("1", "solar energy transmittance (g-value) of the glazing"),
    "cim:windowType": (None, "window type code"),
    "cim:doorType": (None, "door type code"),
    "cim:windowToFloorRatio": ("1", "window area over floor area"),
    "cim:compactnessRatio": ("1/m", "envelope area over heated volume"),
    "cim:heatingSystem": (None, "heating system type"),
    "cim:energyCarrier": (None, "energy carrier of the heating system"),
    "cim:dhwSystem": (None, "domestic hot water system"),
    "cim:refurbished": (None, "true if the envelope was refurbished"),
    "cim:refurbishmentType": (None, "kind of refurbishment"),
    "cim:performanceLevel": (None, "performance cluster level"),
    "cim:occupancyDensity": ("1/m^2", "people per floor area"),
    "cim:lightingPowerDensity": ("W/m^2", "installed lighting power per floor area"),
    "cim:equipmentPowerDensity": ("W/m^2", "equipment power per floor area"),
    "cim:airChangeRate": ("1/h", "air changes per hour"),
    "cim:heatingHoursPerDay": ("h", "daily operating time of the heating system"),
    "cim:coolingHoursPerDay": ("h", "daily operating time of the cooling system"),
    "cim:heatingPower": ("kW", "total heating power"),
    "cim:coolingPower": ("kW", "total cooling power"),
    "cim:dhwTemperature": ("Cel", "temperature of the domestic hot water"),
    "cim:dhwPower": ("kW", "power of the domestic hot water system"),
}

# TABULA / EPISCOPE (section 3). `cim:archetypePeriod` comes from `archetype_period_id` through the
# reference table `periods` (P2 -> 1919-1945), see build_archetype_syntheses.
TABULA = {
    "tabula_size_class": ("cim:buildingTypology", "assign_tabula_size_class"),
    "archetype_period_id": ("cim:archetypePeriod", "assign_archetype_period_and_class"),
    "tabula_archetype": ("cim:archetype", "assign_envelope_u_values"),
    "u_wall": ("cim:uWall", "assign_envelope_u_values"),
    "u_roof": ("cim:uRoof", "assign_envelope_u_values"),
    "u_ceiling": ("cim:uCeiling", "assign_envelope_u_values"),
    "u_floor": ("cim:uFloor", "assign_envelope_u_values"),
    "u_window": ("cim:uWindow", "assign_envelope_u_values"),
    "g_window": ("cim:gWindow", "assign_envelope_u_values"),
    "window_type_id": ("cim:windowType", "assign_envelope_u_values"),
    "u_door": ("cim:uDoor", "assign_envelope_u_values"),
    "door_type_id": ("cim:doorType", "assign_envelope_u_values"),
    "heating_system_type": ("cim:heatingSystem", "assign_system_distribution"),
    "energy_carrier": ("cim:energyCarrier", "assign_system_distribution"),
    "dhw_system": ("cim:dhwSystem", "assign_system_distribution"),
    "refurbished": ("cim:refurbished", "assign_refurbishment_distribution"),
    "refurbishment_type": ("cim:refurbishmentType", "assign_refurbishment_distribution"),
    "cluster_performance_level": ("cim:performanceLevel", "assign_performance_cluster"),
}

# URBEM (section 4): archetype from `assign_urbem_archetypes`, metrics from `distribute_urbem_catalogue`.
URBEM = {
    "building_subtype": ("cim:buildingTypology", "assign_urbem_archetypes"),
    "catalogue_period": ("cim:archetypePeriod", "assign_urbem_archetypes"),
    "archetype_code": ("cim:archetype", "assign_urbem_archetypes"),
    "U-value of the wall": ("cim:uWall", "distribute_urbem_catalogue"),
    "U-value of the roof": ("cim:uRoof", "distribute_urbem_catalogue"),
    "U-value of the windows": ("cim:uWindow", "distribute_urbem_catalogue"),
    "w2f (window to floor)": ("cim:windowToFloorRatio", "distribute_urbem_catalogue"),
    "Compactness ratio": ("cim:compactnessRatio", "distribute_urbem_catalogue"),
    "Occupancy density": ("cim:occupancyDensity", "distribute_urbem_catalogue"),
    "Lighting power density": ("cim:lightingPowerDensity", "distribute_urbem_catalogue"),
    "Equipment power density": ("cim:equipmentPowerDensity", "distribute_urbem_catalogue"),
    "Air exchange rate": ("cim:airChangeRate", "distribute_urbem_catalogue"),
    "Daily operating time of the heating system": ("cim:heatingHoursPerDay", "distribute_urbem_catalogue"),
    "Daily operating time of the cooling system": ("cim:coolingHoursPerDay", "distribute_urbem_catalogue"),
    "Total heating power": ("cim:heatingPower", "distribute_urbem_catalogue"),
    "Total cooling power": ("cim:coolingPower", "distribute_urbem_catalogue"),
    "Temperature of DHW": ("cim:dhwTemperature", "distribute_urbem_catalogue"),
    "DHW system power": ("cim:dhwPower", "distribute_urbem_catalogue"),
}

# Synthesizer ADE MethodType code per feature calculator function.
METHOD_TYPE = {
    "assign_tabula_size_class": "rule",
    "assign_archetype_period_and_class": "lookupTable",
    "assign_envelope_u_values": "lookupTable",
    "assign_system_distribution": "statisticalImputation",
    "assign_refurbishment_distribution": "statisticalImputation",
    "assign_performance_cluster": "statisticalImputation",
    "assign_urbem_archetypes": "rule",
    "distribute_urbem_catalogue": "statisticalImputation",
}
