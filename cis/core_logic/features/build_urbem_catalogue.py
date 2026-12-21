import math
from pathlib import Path

import pandas as pd

DEFAULT_URBEM_DIR = (
    Path(__file__).resolve().parents[3]
    / "cim-database"
    / "urbem_integrated_caterina_v1"
    / "data"
    / "archetypes"
    / "urbem_integrated_en"
)

PERIODS = [
    "-1930", "1931-1940", "1941-1950", "1951-1960", "1961-1970",
    "1971-1980", "1981-1990", "1991-2000", "2001-2010", "2011-",
]
FULL = [
    "uom", "mean value", "standard deviation",
    "Q1 (first quartile)", "median value", "Q3 (third quartile)",
]
MEAN_ONLY = ["uom", "mean value"]

NUMERIC = {
    "Compactness ratio": ("Compactness ratio", FULL, "main"),
    "Window to useful floor area ratio": ("w2f (window to floor)", FULL, "main"),
    "U-value of the roof": ("U-value of the roof", MEAN_ONLY, "main"),
    "U-value of the wall": ("U-value of the wall", MEAN_ONLY, "main"),
    "U-value of the windows": ("U-value of the windows", FULL, "main"),
    "Occupancy density": ("Occupancy density", MEAN_ONLY, "main"),
    "Lighting power density": ("Lighting power density", MEAN_ONLY, "main"),
    "Equipment power density": ("Equipment power density", MEAN_ONLY, "main"),
    "Air exchange rate": ("Air exchange rate", FULL, "main"),
    "Daily operating time of the heating system": ("Daily operating time of the heating system", FULL, "time"),
    "Daily operating time of the cooling system": ("Daily operating time of the cooling system", MEAN_ONLY, "time"),
    "Total heating power": ("Total heating power", FULL, "additional"),
    "Total cooling power": ("Total cooling power", FULL, "additional"),
    "Temperature of DHW": ("Temperature of DHW", MEAN_ONLY, "additional"),
    "DHW system power": ("DHW system power", FULL, "additional"),
}
UWG = {
    "Heating set-point, occupied hours": ("Heating set-point occupied hours", True),
    "Heating set-point, setback": ("Heating set-point setback", True),
    "Cooling set-point": ("Cooling set-point", True),
    "Ventilation rate per person q_p": ("Ventilation rate per person", True),
    "Ventilation rate per m² q_B": ("Ventilation rate per m2", True),
    "Occupant heat, total / latent fraction": ("Occupant heat total", True),
    "Window solar factor g (SHGC)": ("Window solar factor g (SHGC)", False),
    "Roof albedo": ("Roof albedo", False),
    "Wall albedo": ("Wall albedo", False),
    "Surface emissivity": ("Surface emissivity", False),
    "Domestic hot water, daily volume": ("Domestic hot water daily volume", True),
    "Heating capacity per m²": ("Heating capacity per m2", True),
    "Cooling capacity per m²": ("Cooling capacity per m2", True),
}
UWG_TEXT = {"Heating hours and window": "Heating hours and window"}
CATEGORICAL = {
    "Roof type": "roof type",
    "External walls type": "External walls type",
    "Windows type": "Windows type",
    "Type of ventilation": "Type of ventilation",
    "Heating system type": "Heating system type",
    "Heating generator": "Heating generator",
    "Energy carrier": "Energy carrier",
    "Heating emission sub-system": "Heating emission sub-system",
    "Cooling system type": "Cooling system type",
    "Cooling emission sub-system": "Cooling emission sub-system",
    "DHW system type": "DHW system type",
    "DHW generator": "DHW generator",
    "Heating efficiency or COP": "Heating efficiency or COP",
    "Cooling efficiency or EER": "Cooling efficiency or EER",
}
LAYOUT = {
    "main": [5, 6, 7, 8, 9, 10],
    "time": [4, 6, 7, 8, 9, 10],
    "additional": [3, 4, 5, 6, 7, 8],
}


def _clean(value):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    return None if text in {"", "-", "–"} else text


def _num(value):
    text = _clean(value)
    if text is None:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def _label(value):
    text = _clean(value)
    return None if text is None else text.replace("*", "").strip()


def _read_sheet(path: Path, sheet: str, building_type: str, building_subtype: str | None) -> dict:
    raw = pd.read_excel(path, sheet_name=sheet, header=None)
    row = {
        "building_type": building_type,
        "building_subtype": building_subtype,
        "construction_period": sheet,
        "climate_zone": _clean(raw.iloc[3, 1]),
        "region": _clean(raw.iloc[0, 1]),
        "archetype_code": _clean(raw.iloc[0, 10]),
    }
    for prefix, stats, _ in NUMERIC.values():
        for stat in stats:
            row[f"{prefix} {stat}"] = None
    for col in CATEGORICAL.values():
        row[col] = None
    row["UWG period class"] = None
    for prefix, has_uom in UWG.values():
        if has_uom:
            row[f"{prefix} uom"] = None
        row[f"{prefix} value"] = None
    row["Occupant heat latent fraction"] = None
    for col in UWG_TEXT.values():
        row[col] = None

    seen_additional = False
    for i in range(10, len(raw)):
        label = _label(raw.iloc[i, 1])
        if label is None:
            continue
        if label == "Data" and _clean(raw.iloc[i, 2]) == "Symbol":
            seen_additional = True
            continue
        if label in CATEGORICAL:
            row[CATEGORICAL[label]] = _clean(raw.iloc[i, 3])
            continue
        if label in NUMERIC:
            prefix, stats, layout = NUMERIC[label]
            if (layout == "additional") != seen_additional:
                continue
            idx = LAYOUT[layout]
            values = [_clean(raw.iloc[i, idx[0]])] + [_num(raw.iloc[i, c]) for c in idx[1:]]
            for stat, value in zip(FULL, values):
                if stat in stats:
                    row[f"{prefix} {stat}"] = value
        if label.startswith("C1-C5 class of the period"):
            row["UWG period class"] = label.split(":")[-1].strip()
            continue
        if label in UWG_TEXT:
            row[UWG_TEXT[label]] = _clean(raw.iloc[i, 6])
            continue
        if label in UWG:
            prefix, has_uom = UWG[label]
            if has_uom:
                row[f"{prefix} uom"] = _clean(raw.iloc[i, 5])
            row[f"{prefix} value"] = _num(raw.iloc[i, 6])
            if label.startswith("Occupant heat"):
                latent = _clean(raw.iloc[i, 7])
                row["Occupant heat latent fraction"] = (
                    _num(latent.replace("latent", "")) if latent else None
                )
    return row


def build_urbem_catalogue(urbem_dir: str | Path = DEFAULT_URBEM_DIR) -> pd.DataFrame:
    """Read the 4 URBEM Excel scorecards (40 rows: 4 types x 10 construction periods)."""
    root = Path(urbem_dir)
    scorecards = [
        ("residential", "apartment_block", root / "RES_APPBLOCK_E_PIE_integrated.xlsx"),
        ("residential", "single_house", root / "RES_SINGLE_E_PIE_integrated.xlsx"),
        ("office", None, root / "OFF_E_PIE_integrated.xlsx"),
        ("educational", None, root / "EDUC_E_PIE_integrated.xlsx"),
    ]
    rows = [
        _read_sheet(path, sheet, btype, subtype)
        for btype, subtype, path in scorecards
        for sheet in PERIODS
    ]
    return pd.DataFrame(rows)
