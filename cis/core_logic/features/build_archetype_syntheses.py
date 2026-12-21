import re

import numpy as np
import pandas as pd

from .synthesis_vocabulary import METHOD_TYPE, TABULA, URBEM, VOCABULARY

# Columns whose per-building rule label lives in another column's `_method`.
LABEL_COLUMN = {"archetype_code": "catalogue_period_method"}


def _slug(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "_", str(text).lower()).strip("_")


def _period_years(periods: pd.DataFrame) -> dict:
    """TABULA period id -> 'YYYY-YYYY' (open lower bound: '-YYYY'), the format of URBEM's catalogue periods."""
    out = {}
    for row in periods.itertuples(index=False):
        start = "" if pd.isna(row.year_from) else str(int(row.year_from))
        end = "" if pd.isna(row.year_to) else str(int(row.year_to))
        out[row.period_id] = f"{start}-{end}"
    return out


def _text(value) -> str:
    if isinstance(value, (bool, np.bool_)):
        return "true" if value else "false"
    if isinstance(value, (float, np.floating)) and float(value).is_integer():
        return str(int(value))
    return str(value)


def _estimates(frame: pd.DataFrame, mapping: dict, synthesis_id: str, convert: dict) -> pd.DataFrame:
    rows = []
    for column, (prop, function) in mapping.items():
        if column not in frame.columns:
            continue
        values = frame[column].map(convert[column]) if column in convert else frame[column]
        label_col = LABEL_COLUMN.get(column, f"{column}_method")
        labels = frame[label_col] if label_col in frame.columns else pd.Series(None, index=frame.index)
        uom = VOCABULARY[prop][0]
        for building_id, value, label in zip(frame["building_id"], values, labels):
            if value is None or (not isinstance(value, str) and pd.isna(value)):
                continue
            variant = _slug(label) if isinstance(label, str) and label not in ("None", "nan") else ""
            rows.append({
                "building_id": building_id,
                "synthesis_id": synthesis_id,
                "method_id": f"{function}.{variant}" if variant else function,
                "function": function,
                "property": prop,
                "value": None if uom else _text(value),
                "numeric": float(value) if uom else np.nan,
                "uom": uom,
            })
    return pd.DataFrame(rows)


def build_archetype_syntheses(
    tabula: pd.DataFrame,
    urbem: pd.DataFrame,
    periods: pd.DataFrame,
    tabula_seed: int = 42,
    urbem_seed: int = 0,
    base_model: str = "torino_dt_v2.5",
) -> dict:
    """Two syntheses of the same buildings for the Synthesizer ADE: TS_tabula and TS_urbem.

    `tabula`: buildings after section 3 (TABULA / EPISCOPE columns); `urbem`: `distribute_urbem_catalogue`
    output; `periods`: the TABULA reference table `periods`. Every value is written under the shared names of
    `synthesis_vocabulary.VOCABULARY`, so the two syntheses can be compared attribute by attribute.

    A method's id is the feature calculator function that computed the value, plus the per-building rule
    label the function records in `<column>_method` when it has one (`distribute_urbem_catalogue.catalogue_mean`).
    Returns {"syntheses", "methods", "estimates", "vocabulary"} as DataFrames; `estimates` has one row per
    building, synthesis and attribute: building_id, synthesis_id, method_id, function, property,
    value (text) or numeric + uom.
    """
    years = _period_years(periods)
    estimates = pd.concat([
        _estimates(tabula, TABULA, "TS_tabula", {"archetype_period_id": years.get}),
        _estimates(urbem, URBEM, "TS_urbem", {}),
    ], ignore_index=True)

    methods = (
        estimates.groupby(["synthesis_id", "method_id", "function"], sort=False)["property"]
        .agg(lambda p: sorted(set(p))).rename("target_properties").reset_index()
    )
    methods["method_type"] = methods["function"].map(METHOD_TYPE).fillna("rule")
    methods["variant"] = [m[len(f) + 1:] for m, f in zip(methods["method_id"], methods["function"])]
    methods["reference"] = "cis/core_logic/features/" + methods["function"] + ".py"
    methods["name"] = [
        f"{f}" + (f" ({v.replace('_', ' ')})" if v else "") for f, v in zip(methods["function"], methods["variant"])
    ]
    methods["step"] = methods.groupby("synthesis_id").cumcount() + 1

    syntheses = pd.DataFrame([
        {"synthesis_id": "TS_tabula", "name": "TABULA / EPISCOPE archetypes",
         "purpose": "Residential archetype, envelope U-values, systems and refurbishment from TABULA / EPISCOPE",
         "random_seed": tabula_seed, "base_model": base_model},
        {"synthesis_id": "TS_urbem", "name": "URBEM archetypes",
         "purpose": "URBEM archetype and its catalogue metrics (U-values, internal loads, plant sizes)",
         "random_seed": urbem_seed, "base_model": base_model},
    ])
    vocabulary = pd.DataFrame(
        [(name, uom, text) for name, (uom, text) in VOCABULARY.items()], columns=["property", "uom", "description"]
    )
    return {"syntheses": syntheses, "methods": methods, "estimates": estimates, "vocabulary": vocabulary}


def compare_syntheses(estimates: pd.DataFrame, properties: list[str] | None = None) -> pd.DataFrame:
    """Wide table: one row per building, one column per (attribute, synthesis), for side-by-side comparison."""
    frame = estimates if properties is None else estimates[estimates["property"].isin(properties)]
    shown = frame.assign(shown=frame["value"].where(frame["value"].notna(), frame["numeric"].round(3).astype(str)))
    return shown.pivot_table(index="building_id", columns=["property", "synthesis_id"], values="shown", aggfunc="first")
