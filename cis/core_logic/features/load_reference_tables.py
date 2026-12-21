from pathlib import Path

import pandas as pd

DEFAULT_ARCHETYPES_DIR = (
    Path(__file__).resolve().parents[3] / "env_info_modeler" / "core_logic" / "archetypes"
)

TABLE_NAMES = [
    "periods",
    "envelope_archetypes",
    "window_door_types",
    "tabula_window_door_by_archetype",
    "system_distributions",
    "episcope_refurbishment_piedmont",
    "performance_clusters",
    "building_classes",
    "systems",
    "stock_weights",
    "episcope_piedmont_aggregates",
    "refurbishment_u_targets",
    "material",
    "layered_construction",
    "energy_systems",
]


def load_reference_tables(archetypes_dir: str | Path = DEFAULT_ARCHETYPES_DIR) -> dict[str, pd.DataFrame]:
    """Load the TABULA / EPISCOPE / EuReCa reference CSV tables."""
    root = Path(archetypes_dir)
    return {name: pd.read_csv(root / f"{name}.csv") for name in TABLE_NAMES}
