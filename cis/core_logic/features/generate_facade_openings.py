import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.ops import substring

from ._wall_geometry import building_levels, vertical_polygon
from .parse_floor_count import parse_floor_count


def _floor_bands(z0: float, z1: float, n_floors: int) -> list[tuple[float, float, int]]:
    step = (z1 - z0) / n_floors
    return [(z0 + i * step, z0 + (i + 1) * step, i) for i in range(n_floors)]


def generate_facade_openings(
    wall_classes: gpd.GeoDataFrame,
    buildings: pd.DataFrame,
    bay_m: float = 5.0,
    window_wall_ratio: float = 0.20,
    window_height_share: float = 0.90,
    window_classes: tuple[str, ...] = ("exposed_opening", "exposed_opaque"),
    storey_height_m: float = 3.0,
) -> gpd.GeoDataFrame:
    """Cut the classified walls into per-floor facade pieces with one window per `bay_m` bay.

    Floors come from `floor_count_raw` ('6+1' -> 7, '5+s' -> 5), else the eave height divided by
    `storey_height_m`. On every wall piece of a class in `window_classes` and at least `bay_m` long,
    each floor gets `length // bay_m` windows, centred in their bays, `window_height_share` of the
    floor tall and wide enough that windows cover `window_wall_ratio` of the floor band.
    Party walls stay whole (floor_index -1); shorter walls stay opaque.
    Returns one row per piece: wall_class (`exposed_opening` = a window, `exposed_opaque`, `party`),
    floor_index, z_bottom/z_top, area_m2, the parent `surface_id`, `opening_id` (windows only),
    `line_2d` (the 2D stretch) and `geometry`, an outward-facing vertical 3D polygon (EPSG:32632).
    """
    z_ground, z_eave = building_levels(buildings)
    floors = parse_floor_count(buildings["floor_count_raw"]) if "floor_count_raw" in buildings else None
    if floors is None:
        floors = pd.Series(np.nan, index=buildings.index)
    estimated = np.round((z_eave - z_ground) / storey_height_m)
    n_floors = np.where(floors.to_numpy(dtype=float) >= 1, floors.to_numpy(dtype=float), estimated)
    levels = {
        building_id: (float(z0), float(z1), int(max(n, 1)))
        for building_id, z0, z1, n in zip(buildings["building_id"].to_numpy(), z_ground, z_eave, n_floors)
        if np.isfinite(z0) and np.isfinite(z1) and z1 > z0 and np.isfinite(n)
    }

    def piece(row, wall_class, line, z0, z1, floor_index, opening_id=None):
        length = float(line.length)
        return {
            "building_id": row.building_id,
            "surface_id": row.surface_id,
            "wall_id": row.wall_id,
            "wall_piece_id": row.wall_piece_id,
            "is_courtyard": row.is_courtyard,
            "azimuth_deg": row.azimuth_deg,
            "floor_index": floor_index,
            "wall_class": wall_class,
            "opening_id": opening_id,
            "length_m": length,
            "z_bottom": z0,
            "z_top": z1,
            "height_m": z1 - z0,
            "area_m2": length * (z1 - z0),
            "neighbor_building_id": row.neighbor_building_id,
            "line_2d": line,
        }

    width_share = window_wall_ratio / window_height_share
    records = []
    for row in wall_classes.itertuples(index=False):
        line = row.geometry
        if row.wall_class == "party" or row.wall_class not in window_classes:
            records.append(piece(row, row.wall_class, line, float(row.z_bottom), float(row.z_top), -1))
            continue
        level = levels.get(row.building_id)
        if level is None:
            continue
        length = float(line.length)
        n_openings = int(length // bay_m)
        for z0, z1, floor_index in _floor_bands(*level):
            lo, hi = max(float(row.z_bottom), z0), min(float(row.z_top), z1)
            floor_height = hi - lo
            if floor_height < 0.05:
                continue
            if n_openings < 1 or length < 0.05:
                records.append(piece(row, "exposed_opaque", line, lo, hi, floor_index))
                continue
            open_height = floor_height * window_height_share
            open_bottom = lo + (floor_height - open_height) / 2
            open_top = open_bottom + open_height
            bay = length / n_openings
            open_width = width_share * bay
            for i in range(n_openings):
                bay_start, bay_end = i * bay, (i + 1) * bay
                opening_start = bay_start + (bay - open_width) / 2
                opening_end = opening_start + open_width
                opening = substring(line, opening_start, opening_end)
                window_id = f"{row.surface_id}_f{floor_index}_win_{i}"
                records.append(piece(row, "exposed_opaque", substring(line, bay_start, opening_start), lo, hi, floor_index))
                records.append(piece(row, "exposed_opaque", opening, lo, open_bottom, floor_index))
                records.append(piece(row, "exposed_opening", opening, open_bottom, open_top, floor_index, window_id))
                records.append(piece(row, "exposed_opaque", opening, open_top, hi, floor_index))
                records.append(piece(row, "exposed_opaque", substring(line, opening_end, bay_end), lo, hi, floor_index))

    facades = pd.DataFrame.from_records(records)
    if facades.empty:
        return gpd.GeoDataFrame(facades, geometry=[], crs="EPSG:32632")
    facades = facades.loc[(facades["height_m"] >= 0.05) & (facades["length_m"] >= 0.01)].reset_index(drop=True)
    polygons = [vertical_polygon(line, z0, z1) for line, z0, z1 in
                zip(facades["line_2d"], facades["z_bottom"], facades["z_top"])]
    return gpd.GeoDataFrame(facades, geometry=polygons, crs="EPSG:32632")
