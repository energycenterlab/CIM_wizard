"""Geometry in the Pydantic layer: EWKT text, e.g. "SRID=32632;POINT Z (395000 4990000 240)".

Accepted on input: EWKT or WKT text, hex (E)WKB, a GeoJSON-like mapping, a shapely geometry, or a
GeoAlchemy2 element. Input without SRID gets DEFAULT_SRID, the SRID of the snapshot the models were
generated from (`citydb_orm.SRID`). On output, values read from the database (GeoAlchemy2 WKBElement)
become EWKT; geometry types shapely cannot represent (PolyhedralSurface, TIN) stay hex EWKB.

EWKT strings can be assigned to ORM geometry columns as they are: GeoAlchemy2 binds them through
ST_GeomFromEWKT.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import BeforeValidator

from citydb_orm.snapshot import SRID as DEFAULT_SRID

_EWKT = re.compile(r"^\s*SRID=(\d+);(.+)$", re.S | re.I)
_HEX = re.compile(r"^[0-9a-fA-F]+$")
_WKT_START = re.compile(r"^\s*(POINT|LINESTRING|POLYGON|MULTI\w+|GEOMETRYCOLLECTION|POLYHEDRALSURFACE|TIN|TRIANGLE)\b",
                        re.I)


def to_ewkt(value: Any, srid: int | None = None) -> str | None:
    if value is None:
        return None
    srid = srid or DEFAULT_SRID
    try:  # GeoAlchemy2 elements: WKBElement (read from the DB), WKTElement
        from geoalchemy2.elements import WKBElement, WKTElement
    except ImportError:  # pragma: no cover
        WKBElement = WKTElement = ()  # type: ignore[assignment]
    if isinstance(value, WKTElement):
        text = value.data
        return text if _EWKT.match(text) else f"SRID={value.srid if value.srid > 0 else srid};{text}"
    if isinstance(value, WKBElement):
        return _from_wkb(bytes(value.data), value.srid if value.srid > 0 else srid)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _from_wkb(bytes(value), srid)
    if isinstance(value, str):
        m = _EWKT.match(value)
        if m:
            return f"SRID={m.group(1)};{m.group(2).strip()}"
        if _WKT_START.match(value):
            return f"SRID={srid};{value.strip()}"
        if _HEX.match(value) and len(value) % 2 == 0:
            return _from_wkb(bytes.fromhex(value), srid)
        raise ValueError("not WKT, EWKT or hex WKB")
    if isinstance(value, Mapping) and "type" in value:
        from shapely.geometry import shape

        return f"SRID={srid};{shape(value).wkt}"
    if hasattr(value, "wkt") and hasattr(value, "geom_type"):  # shapely
        return f"SRID={srid};{value.wkt}"
    raise ValueError(f"unsupported geometry value of type {type(value).__name__}")


def _from_wkb(data: bytes, srid: int) -> str:
    try:
        import shapely

        geom = shapely.from_wkb(data)
        embedded = shapely.get_srid(geom)
        return f"SRID={embedded or srid};{geom.wkt}"
    except Exception:  # PolyhedralSurface, TIN: no shapely type, keep the bytes
        return data.hex().upper()


Geometry = Annotated[str, BeforeValidator(to_ewkt)]
"""A geometry field: EWKT text (hex EWKB for types shapely cannot read)."""
