"""Table store of the Snakemake pipeline: a stand-in for the CIM database.

Snakemake only sees fake files: `<state_dir>/tables/<table>.done` says "table <table> is written".
It holds a small JSON receipt (step, rows, columns, time), and Snakemake orders the steps by these files.
The data itself sits behind `read()` / `write()`. Today it is a pickle per table in `<state_dir>/store/`,
so DataFrames, GeoDataFrames with several geometry columns, the terrain mesh, dicts and lists all
round-trip unchanged. To move a table into PostGIS, change these two functions; the Snakefile and the
steps do not change, because they only name tables.

    from pipeline_store import read
    residential = read("residential_final")      # any table, in a notebook or a REPL
"""

from __future__ import annotations

import json
import os
import pickle
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("CIM_PIPELINE_STATE", HERE / ".pipeline"))


def flag_path(table: str) -> Path:
    """The fake file Snakemake tracks for `table`."""
    return STATE_DIR / "tables" / f"{table}.done"


def data_path(table: str) -> Path:
    return STATE_DIR / "store" / f"{table}.pkl"


def read(table: str):
    path = data_path(table)
    if not path.exists():
        raise FileNotFoundError(f"table {table!r} is not in the store ({path}); run the step that writes it first")
    with path.open("rb") as f:
        return pickle.load(f)


def write(table: str, obj) -> None:
    path = data_path(table)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        pickle.dump(obj, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)


def mark_written(table: str, step: str, obj) -> None:
    """Write the fake file of `table` with a receipt of `obj`. Called after every table of a step is stored."""
    flag = flag_path(table)
    flag.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "table": table,
        "step": step,
        "backend": "pickle",
        "location": str(data_path(table)),
        "bytes": data_path(table).stat().st_size,
        "written_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **describe(obj),
    }
    flag.write_text(json.dumps(receipt, indent=2, default=str) + "\n")


def describe(obj) -> dict:
    """A short summary of a stored object for the receipt."""
    if obj is None:
        return {"kind": "none"}
    if hasattr(obj, "shape") and hasattr(obj, "columns"):
        return {"kind": type(obj).__name__, "rows": int(obj.shape[0]), "columns": [str(c) for c in obj.columns]}
    if isinstance(obj, dict):
        return {"kind": "dict", "keys": [str(k) for k in obj][:50]}
    if isinstance(obj, (list, tuple)):
        return {"kind": type(obj).__name__, "items": len(obj)}
    return {"kind": type(obj).__name__}
