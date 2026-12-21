import pandas as pd


def parse_floor_count(raw_floors: pd.Series) -> pd.Series:
    """DBGT numero_piani as a number: '5' -> 5, '6+1' -> 7, '5+s' -> 5 (basement not counted)."""
    raw = raw_floors.astype("string").str.lower().str.strip()
    floor_count = pd.to_numeric(raw, errors="coerce")
    plus = raw.str.extract(r"^(\d+)\+(\d+)$")
    plus_total = pd.to_numeric(plus[0], errors="coerce") + pd.to_numeric(plus[1], errors="coerce")
    basement = pd.to_numeric(raw.str.extract(r"^(\d+)\+s$", expand=False), errors="coerce")
    return floor_count.fillna(plus_total).fillna(basement)
