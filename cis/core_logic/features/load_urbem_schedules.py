from pathlib import Path

import pandas as pd

DEFAULT_SCHEDULE_XLSX = (
    Path(__file__).resolve().parents[3]
    / "cim-database"
    / "urbem_integrated_caterina_v1"
    / "data"
    / "archetypes"
    / "urbem_integrated_en"
    / "scheduals.xlsx"
)


def load_urbem_schedules(path: str | Path = DEFAULT_SCHEDULE_XLSX) -> pd.DataFrame:
    """Load the 8760-hour URBEM schedule table indexed by Hour_of_year."""
    raw = pd.read_excel(path, sheet_name="Schedule_8760", header=None)
    body = raw.iloc[1:]
    values = body.iloc[:, 2::3].astype(float)
    values.columns = body.iloc[0, 0::3].astype(str).tolist()
    values.index = pd.Index(body.iloc[:, 1].astype(int), name="Hour_of_year")
    return values
