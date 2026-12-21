import struct

import numpy as np
from sqlalchemy import text


def _decode_dsm_tile(payload):
    raw = payload if isinstance(payload, (bytes, bytearray)) else bytes.fromhex(payload)
    scale_x, scale_y, ulx, uly = struct.unpack_from("<4d", raw, 5)
    width, height = struct.unpack_from("<HH", raw, 57)
    flags = raw[61]
    if flags & 0x10:
        raise ValueError("DSM tile is stored outside the database.")
    if (flags & 0x0F) != 10:
        raise ValueError(f"Expected float32 DSM pixels, got pixel type {flags & 0x0F}.")
    offset = 66 if flags & 0x40 else 62
    values = np.frombuffer(raw, dtype="<f4", count=width * height, offset=offset)
    return values.reshape(height, width).copy(), ulx, uly, scale_x, scale_y


def load_dsm_mosaic(engine, table: str = "cim_raster.dsm") -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Read tiled PostGIS DSM raster into one float32 mosaic and (ulx, uly, scale_x, scale_y)."""
    meta_sql = text(f"""
        SELECT min(ST_UpperLeftX(rast)) AS ulx,
               max(ST_UpperLeftY(rast)) AS uly,
               max(ST_UpperLeftX(rast) + ST_Width(rast) * ST_ScaleX(rast)) AS lrx,
               min(ST_UpperLeftY(rast) + ST_Height(rast) * ST_ScaleY(rast)) AS lry,
               min(ST_ScaleX(rast)) AS scale_x,
               min(ST_ScaleY(rast)) AS scale_y
        FROM {table}
    """)
    tile_sql = text(f"SELECT rast FROM {table}")
    with engine.connect() as connection:
        meta = connection.execute(meta_sql).one()
        columns = int(round((meta.lrx - meta.ulx) / meta.scale_x))
        rows = int(round((meta.lry - meta.uly) / meta.scale_y))
        mosaic = np.full((rows, columns), np.nan, dtype="float32")
        for (payload,) in connection.execute(tile_sql):
            values, ulx, uly, scale_x, scale_y = _decode_dsm_tile(payload)
            column = int(round((ulx - meta.ulx) / scale_x))
            row = int(round((uly - meta.uly) / scale_y))
            height, width = values.shape
            mosaic[row : row + height, column : column + width] = values
    return mosaic, (meta.ulx, meta.uly, meta.scale_x, meta.scale_y)
