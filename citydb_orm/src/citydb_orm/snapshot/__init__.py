"""The schema snapshot the models were generated from (tools/introspect.py → citydb_v4.json)."""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import Any


@cache
def load() -> dict[str, Any]:
    return json.loads(files(__name__).joinpath("citydb_v4.json").read_text())


SRID: int = load()["srid"]
CITYDB_VERSION: str = load()["citydb_version"]
ADES: list[dict[str, Any]] = load()["ade"]
