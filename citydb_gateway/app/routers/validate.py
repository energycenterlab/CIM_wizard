from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from app.settings import get_settings
from app.validation.cityjson import validate_cityjson
from app.validation.xsd import Engine, validate_citygml

router = APIRouter(tags=["validate"])

CHUNK_BYTES = 1024 * 1024


def spool_upload(upload: UploadFile, max_bytes: int, suffix: str) -> Path:
    """Copy an upload to a temporary file, refusing anything above `max_bytes` (HTTP 413)."""
    handle = tempfile.NamedTemporaryFile(prefix="citydb_gateway_", suffix=suffix, delete=False)
    path = Path(handle.name)
    written = 0
    try:
        with handle:
            while chunk := upload.file.read(CHUNK_BYTES):
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(413, detail=f"upload is larger than {max_bytes} bytes")
                handle.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


@router.post("/validate/citygml")
def validate_citygml_upload(
    file: UploadFile = File(..., description="CityGML 2.0 document, optionally with Energy ADE 3.0 (nrg3)"),
    engine: Engine = Query("lxml", description="lxml (fast, line numbers) or xmlschema (XPath errors, streams big files)"),
    max_errors: int = Query(100, ge=1, le=1000),
) -> dict[str, Any]:
    """XSD validation against the offline CityGML 2.0 + GML 3.1.1 + Energy ADE 3.0 beta 7 bundle."""
    path = spool_upload(file, get_settings().UPLOAD_MAX_BYTES, suffix=".gml")
    try:
        report = validate_citygml(path, engine=engine, max_errors=max_errors)
    finally:
        path.unlink(missing_ok=True)
    return asdict(report) | {"filename": file.filename}


@router.post("/validate/cityjson")
def validate_cityjson_upload(
    file: UploadFile = File(..., description="CityJSON 2.0 document"),
    max_errors: int = Query(100, ge=1, le=1000),
) -> dict[str, Any]:
    """CityJSON 2.0 schema + extension + reference checks (offline subset of cjval)."""
    path = spool_upload(file, get_settings().UPLOAD_MAX_BYTES, suffix=".json")
    try:
        try:
            document = json.loads(path.read_bytes())
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            return {"valid": False, "errors": [{"path": "/", "message": f"not valid JSON: {error}"}],
                    "truncated": False, "filename": file.filename}
        report = validate_cityjson(document, max_errors=max_errors)
    finally:
        path.unlink(missing_ok=True)
    return asdict(report) | {"filename": file.filename}
