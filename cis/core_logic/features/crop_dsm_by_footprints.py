import numpy as np
import pandas as pd
import shapely


def crop_dsm_by_footprints(
    buildings: pd.DataFrame,
    mosaic: np.ndarray,
    transform: tuple[float, float, float, float],
    footprint_column: str = "lod0_footprint_4326",
) -> pd.DataFrame:
    """Crop an EPSG:4326 DSM mosaic to each building footprint (`dsm_crop`, `dsm_crop_method`)."""
    origin_x, origin_y, scale_x, scale_y = transform
    rows, columns = mosaic.shape
    footprints = buildings[footprint_column].to_numpy()
    crops = []
    methods = []
    for footprint in footprints:
        min_x, min_y, max_x, max_y = shapely.bounds(footprint)
        column0 = max(0, int(np.floor((min_x - origin_x) / scale_x)))
        column1 = min(columns, int(np.ceil((max_x - origin_x) / scale_x)))
        row0 = max(0, int(np.floor((max_y - origin_y) / scale_y)))
        row1 = min(rows, int(np.ceil((min_y - origin_y) / scale_y)))
        if column1 <= column0 or row1 <= row0:
            crops.append(None)
            methods.append(None)
            continue
        window = mosaic[row0:row1, column0:column1]
        x = origin_x + (np.arange(column0, column1) + 0.5) * scale_x
        y = origin_y + (np.arange(row0, row1) + 0.5) * scale_y
        xx, yy = np.meshgrid(x, y)
        inside = shapely.contains_xy(footprint, xx, yy)
        values = np.where(inside, window, np.nan).astype("float32")
        if not np.isfinite(values).any():
            crops.append(None)
            methods.append(None)
            continue
        crops.append({
            "values": values,
            "ulx": origin_x + column0 * scale_x,
            "uly": origin_y + row0 * scale_y,
            "scale_x": scale_x,
            "scale_y": scale_y,
            "crs": "EPSG:4326",
        })
        methods.append("cim_raster.dsm")
    result = buildings.copy()
    result["dsm_crop"] = crops
    result["dsm_crop_method"] = methods
    return result
