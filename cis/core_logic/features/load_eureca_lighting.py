from pathlib import Path

import pandas as pd


def load_eureca_lighting(csv_path: str | Path) -> pd.DataFrame:
    """EUReCA hourly lighting schedules (cim-database/dynamizer/windows/eureca_lighting.csv):
    use, day_type (weekDay | saturday | sunday), hour_ending 1-24 (local clock), lighting_W_m2, occupancy_W_m2."""
    return pd.read_csv(csv_path)
