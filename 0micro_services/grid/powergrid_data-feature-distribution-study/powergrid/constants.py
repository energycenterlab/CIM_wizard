# ISTAT region codes as used in the database (region column)
REGIONS = {
    -100: "Unknown/Not assigned",
    1:  "Piemonte",
    2:  "Valle d'Aosta",
    3:  "Lombardia",
    4:  "Trentino-Alto Adige",
    5:  "Veneto",
    6:  "Friuli-Venezia Giulia",
    7:  "Liguria",
    8:  "Emilia-Romagna",
    9:  "Toscana",
    10: "Umbria",
    11: "Marche",
    12: "Lazio",
    13: "Abruzzo",
    14: "Molise",
    15: "Campania",
    16: "Puglia",
    17: "Basilicata",
    18: "Calabria",
    19: "Sicilia",
    20: "Sardegna",
}

# source_type: data origin
SOURCE_TYPES = {
    0: "OSM (OpenStreetMap)",
    1: "Official/Proprietary",
}

# line_type codes
LINE_TYPES = {
    -100: "Unknown",
    0: "Overhead",
    1: "Underground/Cable",
    2: "Submarine",
}

# power_line_type codes
POWER_LINE_TYPES = {
    -100: "Unknown",
    0: "Transmission",
    1: "Distribution",
    2: "Service/Minor",
}

# substation_type codes
SUBSTATION_TYPES = {
    -100: "Unknown",
    1: "Transmission",
    2: "Industrial",
    3: "Traction",
    4: "Distribution",
}

# power_plant_type codes
PLANT_TYPES = {
    -100: "Unknown",
    0: "Thermal/Fossil",
    1: "Solar/PV",
    2: "Wind",
    3: "Hydro",
    4: "Nuclear",
    5: "Biomass/Other renewables",
}

# support_type codes
SUPPORT_TYPES = {
    -100: "Unknown",
    0: "Pylon/Tower",
    1: "Pole",
    2: "Portal",
}

TABLES = [
    "power_lines",
    "power_substations",
    "power_generation",
    "power_supports",
    "power_transformers",
]

# Synthetic network tables (added for future distribution network work)
SYNTHETIC_TABLES = [
    "synthetic_distribution_lines",
    "synthetic_distribution_nodes",
    "synthetic_distribution_loads",
]
