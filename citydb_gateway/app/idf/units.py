# Unit tables copied unchanged from citygml2idf/model/units.py
# (energycenterlab/Buildings_Models_Plugins, project_EnergyPlus_IDF; MIT License,
# Copyright (c) 2026 Meysam Mirghafoori), so a stored uom is accepted or refused exactly as the
# converter accepts or refuses it in a CityGML file (INPUT_GUIDE.md, C5).
"""ONE unit converter: to_reference(field, value, uom) -> the value in EnergyPlus units, or None.

The only change from the converter: the warning goes to the `warn` callable the caller passes
(the gateway files warnings per building in the response) instead of a module-level log.
"""

from __future__ import annotations

from collections.abc import Callable

# THE DATA — a uom is accepted only if it is listed here, spelled EXACTLY as written.
# =============================================================================================
# quantity -> (reference unit, {accepted uom: factor to multiply the value by})
QUANTITIES = {
    "length": ("m", {
        "m": 1.0, "meter": 1.0, "meters": 1.0, "metre": 1.0, "metres": 1.0,
        "mm": 0.001, "millimeter": 0.001, "millimeters": 0.001,
        "millimetre": 0.001, "millimetres": 0.001,
        "cm": 0.01, "centimeter": 0.01, "centimeters": 0.01,
        "centimetre": 0.01, "centimetres": 0.01,
        "dm": 0.1, "decimeter": 0.1, "decimetre": 0.1,
    }),

    "thermal_conductivity": ("W/(m*K)", {
        # no prefix: case carries no meaning, so both spellings are listed
        "W/(m*K)": 1.0, "W/(K*m)": 1.0, "W/(m.K)": 1.0, "W/mK": 1.0,
        "W/m/K": 1.0, "W/m-K": 1.0, "W/m*K": 1.0,
        "w/(m*k)": 1.0, "w/(k*m)": 1.0, "w/(m.k)": 1.0, "w/mk": 1.0,
        "w/m/k": 1.0, "w/m-k": 1.0, "w/m*k": 1.0,
        # prefixed: case IS the meaning (m = milli, M = mega, 10^9 apart); both are listed.
        # The all-lowercase "mw/..." is left out on purpose: milli or mega cannot be told apart.
        "mW/(m*K)": 0.001, "mW/(K*m)": 0.001, "mW/mK": 0.001, "mW/m-K": 0.001,
        "MW/(m*K)": 1e6, "MW/(K*m)": 1e6, "MW/mK": 1e6, "MW/m-K": 1e6,
        # kilo: "K" alone is kelvin, never a prefix, so lowercase "kw" is unambiguous.
        "kW/(m*K)": 1000.0, "kW/(K*m)": 1000.0, "kW/mK": 1000.0,
        "kw/(m*k)": 1000.0, "kw/(k*m)": 1000.0, "kw/mk": 1000.0,
    }),

    "density": ("kg/m3", {
        "kg/m3": 1.0, "kg/m^3": 1.0, "kg/m**3": 1.0,
        "g/cm3": 1000.0, "g/cm^3": 1000.0, "g/cm**3": 1000.0,
    }),

    "specific_heat": ("J/(kg*K)", {
        "J/(kg*K)": 1.0, "J/(K*kg)": 1.0, "J/kg/K": 1.0, "J/kg-K": 1.0, "J/kgK": 1.0,
        "j/(kg*k)": 1.0, "j/(k*kg)": 1.0, "j/kg/k": 1.0, "j/kg-k": 1.0, "j/kgk": 1.0,
        "kJ/(kg*K)": 1000.0, "kJ/(K*kg)": 1000.0, "kJ/kg/K": 1000.0, "kJ/kg-K": 1000.0,
        "kj/(kg*k)": 1000.0, "kj/(k*kg)": 1000.0, "kj/kg/k": 1000.0, "kj/kg-k": 1000.0,
        "J/(g*K)": 1000.0, "J/g/K": 1000.0, "J/gK": 1000.0,
        "j/(g*k)": 1000.0, "j/g/k": 1000.0, "j/gk": 1000.0,
    }),

    # gml:AreaType (bdgBdrySurfTotalSurfaceArea / bdgBdrySurfOpaqueSurfaceArea). measures.xsd:
    # "the unit of measure referenced by uom must be suitable for an area, such as square metres
    # or square miles" — documentation only, the restriction is EMPTY, so we declare our own list.
    "area": ("m2", {
        "m2": 1.0, "m^2": 1.0, "m**2": 1.0, "sqm": 1.0, "sq m": 1.0,
        "squaremetre": 1.0, "squaremetres": 1.0, "squaremeter": 1.0, "squaremeters": 1.0,
        "square metre": 1.0, "square metres": 1.0, "square meter": 1.0, "square meters": 1.0,
        "cm2": 0.0001, "cm^2": 0.0001,
        "dm2": 0.01, "dm^2": 0.01,
        "ft2": 0.09290304, "ft^2": 0.09290304, "sqft": 0.09290304, "sq ft": 0.09290304,
    }),

    "thermal_resistance": ("m2*K/W", {
        "m2*K/W": 1.0, "m^2*K/W": 1.0, "(m^2*K)/W": 1.0, "(m2*K)/W": 1.0,
        "m^2K/W": 1.0, "m2K/W": 1.0, "m^2*K*W^-1": 1.0,
        "m2*k/w": 1.0, "m^2*k/w": 1.0, "(m^2*k)/w": 1.0, "(m2*k)/w": 1.0,
        "m^2k/w": 1.0, "m2k/w": 1.0, "m^2*k*w^-1": 1.0,
    }),

    "u_value": ("W/(m2*K)", {
        "W/(m2*K)": 1.0, "W/(m^2*K)": 1.0, "W/(K*m2)": 1.0, "W/(K*m^2)": 1.0,
        "W/m2K": 1.0, "W/m^2K": 1.0, "W/m2-K": 1.0, "W/m^2-K": 1.0,
        "W/m2/K": 1.0, "W/m^2/K": 1.0,
        "w/(m2*k)": 1.0, "w/(m^2*k)": 1.0, "w/(k*m2)": 1.0, "w/(k*m^2)": 1.0,
        "w/m2k": 1.0, "w/m^2k": 1.0, "w/m2-k": 1.0, "w/m^2-k": 1.0,
        "w/m2/k": 1.0, "w/m^2/k": 1.0,
        # PREFIXED — case IS the meaning. No all-lowercase "mw/..." (see thermal_conductivity).
        "mW/(m2*K)": 0.001, "mW/(m^2*K)": 0.001, "mW/(K*m^2)": 0.001,
        "MW/(m2*K)": 1e6, "MW/(m^2*K)": 1e6, "MW/(K*m^2)": 1e6,
        "kW/(m2*K)": 1000.0, "kW/(m^2*K)": 1000.0, "kW/(K*m^2)": 1000.0,
        "kw/(m2*k)": 1000.0, "kw/(m^2*k)": 1000.0, "kw/(k*m^2)": 1000.0,
    }),

    # gml:ScaleType: dimensionless but uom REQUIRED, and % is legal — <gValue uom="%">60</> means
    # 0.60, so the uom must be converted. Spaced and unspaced words are different keys.
    "scale": ("1", {
        "unit interval": 1.0, "unitinterval": 1.0, "unit": 1.0, "unity": 1.0,
        "ratio": 1.0, "fraction": 1.0, "dimensionless": 1.0, "1": 1.0, "-": 1.0,
        "%": 0.01, "percent": 0.01, "pct": 0.01, "scale": 1.0,
        "permil": 0.001, "promille": 0.001, "o/oo": 0.001, "‰": 0.001,
        "ppm": 0.000001, "parts-per-million": 0.000001, "partspermillion": 0.000001,
        "parts per million": 0.000001,
    }),
    "air_change_rate": ("1/h", {
        "1/h": 1.0, "h^-1": 1.0, "ach": 1.0, "1/s": 3600.0,
    }),
}

# ADE element name -> which quantity it is.
FIELDS = {
    "thickness":                        "length",
    "thermalConductivity":              "thermal_conductivity",
    "density":                          "density",
    "specificHeatCapacity":             "specific_heat",
    "rValue":                           "thermal_resistance",
    "uValue":                           "u_value",
    # gml:AreaType: the LoD2 window source "total - opaque"
    "bdgBdrySurfTotalSurfaceArea":      "area",
    "bdgBdrySurfOpaqueSurfaceArea":     "area",
    # every gml:ScaleType we read
    "gValue":                           "scale",
    "fraction":                         "scale",   # transmittance/reflectance/emissivity
    "bdgBdrySurfOpeningToSurfaceRatio": "scale",
    "infiltrationRate":                 "air_change_rate",
}


def to_reference(field: str, value: float | None, uom: str | None, context: str = "",
                 warn: Callable[[str], None] | None = None) -> float | None:
    """`value` in the reference unit of `field`, or None when the uom is not accepted.

    One exact, case-sensitive lookup; only padding spaces are trimmed, and an empty uom is the
    reference unit (the converter's one leniency). An unknown uom is never assumed.
    """
    if value is None:
        return None
    quantity = FIELDS.get(field)
    if quantity is None:
        if warn:
            warn(f"{context or field}: no unit rule declared for field '{field}'; "
                 f"value unusable, using the default")
        return None
    reference, accepted = QUANTITIES[quantity]
    symbol = (uom or "").strip()
    if symbol == "":
        return float(value)
    factor = accepted.get(symbol)
    if factor is None:
        if warn:
            warn(f"{context or field}: unit '{uom}' is not accepted for {field} "
                 f"(reference unit {reference}); value unusable, using the default")
        return None
    return float(value) * factor
