from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Connection

from app.citydb.meta import read_meta
from app.db import get_conn
from app.settings import get_settings

router = APIRouter(tags=["meta"])


@router.get("/meta", summary="Database facts")
def get_meta(request: Request, conn: Connection = Depends(get_conn)) -> dict[str, Any]:
    """3DCityDB version, storage SRS, registered ADEs, object counts and building extent.

    Cached in-process for META_CACHE_SECONDS, because the counts scan 4 M city objects.
    """
    max_age = get_settings().META_CACHE_SECONDS
    cached: tuple[float, dict[str, Any]] | None = getattr(request.app.state, "meta_cache", None)
    if cached is not None and time.monotonic() - cached[0] < max_age:
        return cached[1]
    meta = read_meta(conn)
    request.app.state.meta_cache = (time.monotonic(), meta)
    return meta
