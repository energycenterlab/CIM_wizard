from __future__ import annotations

from typing import Any, Dict, List, Optional

RESULT_TYPES = {"vector", "raster", "tabular"}
RESULT_FORMATS = {
    "grass_vector",
    "grass_raster",
    "geoparquet",
    "parquet",
    "geojson",
    "gpkg",
    "gtiff",
    "csv",
    "json",
}


class ResultManifest:
    def grass_vector_uri(self, *, location: str, mapset: str, name: str) -> str:
        return f"grass://{location}/{mapset}/vector/{name}"

    def grass_raster_uri(self, *, location: str, mapset: str, name: str) -> str:
        return f"grass://{location}/{mapset}/raster/{name}"

    def result_entry(
        self,
        *,
        result_type: str,
        result_format: str,
        path: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        rt = str(result_type).strip().lower()
        rf = str(result_format).strip().lower()
        if rt not in RESULT_TYPES:
            raise ValueError(f"invalid result_type={result_type!r}")
        if rf not in RESULT_FORMATS:
            raise ValueError(f"invalid result_format={result_format!r}")
        out: Dict[str, Any] = {
            "result_type": rt,
            "result_format": rf,
            "path": str(path),
        }
        if metadata:
            out["metadata"] = metadata
        return out

    def unique_manifest(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen = set()
        out: List[Dict[str, Any]] = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            k = (
                str(e.get("result_type") or ""),
                str(e.get("result_format") or ""),
                str(e.get("path") or ""),
            )
            if not k[0] or not k[1] or not k[2] or k in seen:
                continue
            seen.add(k)
            out.append(e)
        return out
