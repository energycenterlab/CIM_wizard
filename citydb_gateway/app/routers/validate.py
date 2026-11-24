from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile

from app.api_docs import errors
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


@router.post("/validate/citygml", summary="Validate a CityGML file", responses=errors(413))
def validate_citygml_upload(
    file: UploadFile = File(..., description="CityGML 2.0 document, optionally with Energy ADE 3.0 (nrg3)"),
    engine: Engine = Query("lxml", description="lxml (fast, line numbers) or xmlschema (XPath errors, streams big files)"),
    max_errors: int = Query(100, ge=1, le=1000, description="Stop after this many errors"),
) -> dict[str, Any]:
    """XSD validation against CityGML 2.0, GML 3.1.1 and Energy ADE 3.0 beta 7, fully offline.

    Send the file as multipart form field `file` (at most 200 MB). The report is
    `{valid, engine, errors: [{line, path, message}], truncated, filename}`.
    """
    path = spool_upload(file, get_settings().UPLOAD_MAX_BYTES, suffix=".gml")
    try:
        report = validate_citygml(path, engine=engine, max_errors=max_errors)
    finally:
        path.unlink(missing_ok=True)
    return asdict(report) | {"filename": file.filename}


@router.post("/validate/cityjson", summary="Validate a CityJSON file", responses=errors(413))
def validate_cityjson_upload(
    file: UploadFile = File(..., description="CityJSON 2.0 document"),
    max_errors: int = Query(100, ge=1, le=1000, description="Stop after this many errors"),
) -> dict[str, Any]:
    """CityJSON 2.0 checks, fully offline: the official schema, declared extensions, vertex
    indices, semantics and parent/child references (a subset of cjval).

    Send the file as multipart form field `file` (at most 200 MB). The report is
    `{valid, errors: [{path, message}], truncated, filename}`.
    """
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
