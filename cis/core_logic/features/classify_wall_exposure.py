from collections import defaultdict

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.ops import substring

from ._wall_geometry import building_levels

OPENING_RATIO = {"exposed_opening": 0.20, "exposed_opaque": 0.0, "party": 0.0}


def _cuts(length: float, breaks) -> list[float]:
    points = [0.0]
    for value in sorted(breaks):
        value = min(max(float(value), 0.0), length)
        if value - points[-1] < 0.05:
            continue
        points.append(value)
    if length - points[-1] < 0.05:
        points[-1] = length
    else:
        points.append(length)
    return points


def _vertical_bands(z0: float, z1: float, covering: list, height_tol_m: float) -> list:
    """Split one wall stretch into (z_bottom, z_top, class, neighbour) bands by the neighbours touching it."""
    party = []
    for n0, n1, neighbor_id in covering:
        lo, hi = max(z0, n0), min(z1, n1)
        if hi <= lo:
            continue
        if 0 <= z1 - hi < height_tol_m:
            hi = z1
        if 0 <= lo - z0 < height_tol_m:
            lo = z0
        if hi - lo < 0.05:
            continue
        party.append((lo, hi, neighbor_id))
    if not party:
        neighbor_id = max(covering, key=lambda item: item[1])[2]
        return [(z0, z1, "exposed_opaque", neighbor_id)]
    party.sort()
    merged = [list(party[0])]
    for lo, hi, neighbor_id in party[1:]:
        if lo > merged[-1][1] + 0.05:
            merged.append([lo, hi, neighbor_id])
        elif hi > merged[-1][1]:
            merged[-1][1] = hi
            merged[-1][2] = neighbor_id
    bands = []
    cursor = z0
    for lo, hi, neighbor_id in merged:
        if lo - cursor >= 0.05:
            bands.append((cursor, lo, "exposed_opaque", neighbor_id))
        bands.append((lo, hi, "party", neighbor_id))
        cursor = hi
    if z1 - cursor >= 0.05:
        bands.append((cursor, z1, "exposed_opaque", merged[-1][2]))
    return bands


def classify_wall_exposure(
    walls: gpd.GeoDataFrame,
    neighbours: pd.DataFrame,
    gap_m: float = 0.5,
    min_shared_m: float = 1.0,
    height_tol_m: float = 1.0,
) -> gpd.GeoDataFrame:
    """Cut every wall into pieces by the neighbouring footprints and classify each piece.

    - `party`: shared with a neighbour within `gap_m` over at least `min_shared_m`, at the heights
      both buildings cover (adiabatic, no windows);
    - `exposed_opaque`: touches a neighbour but sticks out above (or below) it: a blind wall;
    - `exposed_opening`: free facade, gets windows.
    `neighbours` holds every building that can touch a wall (pass all buildings, not only the
    ones the walls belong to). Columns: building_id, lod0_footprint_32632 and the height fields.
    Adds `wall_piece_id`, `surface_id` (b_<building>_wall_<piece>), `opening_ratio`, `is_adiabatic`.
    """
    z_ground, z_eave = building_levels(neighbours)
    others = gpd.GeoDataFrame(
        {"building_id": neighbours["building_id"].to_numpy(), "z_ground": z_ground, "z_eave": z_eave},
        geometry=gpd.GeoSeries(neighbours["lod0_footprint_32632"].to_numpy(), crs="EPSG:32632"),
    )
    others = others[
        others.geometry.notna() & ~others.geometry.is_empty
        & others["z_ground"].notna() & others["z_eave"].notna()
    ].reset_index(drop=True)

    lines = walls.geometry.to_numpy()
    tree = shapely.STRtree(others.geometry.to_numpy())
    wall_index, neighbor_index = tree.query(lines, predicate="dwithin", distance=gap_m)
    different = walls["building_id"].to_numpy()[wall_index] != others["building_id"].to_numpy()[neighbor_index]
    wall_index, neighbor_index = wall_index[different], neighbor_index[different]
    covered = shapely.intersection(
        lines[wall_index], shapely.buffer(others.geometry.to_numpy()[neighbor_index], gap_m)
    )
    long_enough = shapely.length(covered) >= min_shared_m
    wall_index, neighbor_index, covered = wall_index[long_enough], neighbor_index[long_enough], covered[long_enough]

    hits = defaultdict(list)
    neighbor_ground = others["z_ground"].to_numpy()
    neighbor_eave = others["z_eave"].to_numpy()
    neighbor_ids = others["building_id"].to_numpy()
    for w_i, n_i, geom in zip(wall_index, neighbor_index, covered):
        line = lines[w_i]
        for part in shapely.get_parts(geom):
            if part.geom_type != "LineString":
                continue
            coordinates = shapely.get_coordinates(part)
            lo, hi = sorted((
                float(line.project(shapely.Point(coordinates[0]))),
                float(line.project(shapely.Point(coordinates[-1]))),
            ))
            if hi - lo < min_shared_m:
                continue
            hits[int(w_i)].append((lo, hi, float(neighbor_ground[n_i]), float(neighbor_eave[n_i]), neighbor_ids[n_i]))

    building_ids = walls["building_id"].to_numpy()
    wall_ids = walls["wall_id"].to_numpy()
    courtyard = walls["is_courtyard"].to_numpy()
    azimuth = walls["azimuth_deg"].to_numpy()
    lengths = walls["length_m"].to_numpy()
    wall_ground = walls["z_ground"].to_numpy()
    wall_eave = walls["z_eave"].to_numpy()

    rows = []
    for i in range(len(walls)):
        length = float(lengths[i])
        z0, z1 = float(wall_ground[i]), float(wall_eave[i])
        pieces = hits.get(i, [])
        plan = _cuts(length, [0.0, length, *[value for piece in pieces for value in piece[:2]]])
        for start, end in zip(plan, plan[1:]):
            mid = (start + end) / 2
            covering = [
                (n0, n1, neighbor_id)
                for lo, hi, n0, n1, neighbor_id in pieces
                if lo - 0.01 <= mid <= hi + 0.01
            ]
            segment = substring(lines[i], start, end)
            bands = (
                _vertical_bands(z0, z1, covering, height_tol_m)
                if covering else [(z0, z1, "exposed_opening", None)]
            )
            for z_bottom, z_top, wall_class, neighbor_id in bands:
                rows.append({
                    "building_id": building_ids[i],
                    "wall_id": wall_ids[i],
                    "is_courtyard": bool(courtyard[i]),
                    "azimuth_deg": azimuth[i],
                    "length_m": end - start,
                    "z_bottom": z_bottom,
                    "z_top": z_top,
                    "height_m": z_top - z_bottom,
                    "area_m2": (end - start) * (z_top - z_bottom),
                    "wall_class": wall_class,
                    "neighbor_building_id": neighbor_id,
                    "geometry": segment,
                })

    wall_classes = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:32632")
    if wall_classes.empty:
        return wall_classes
    wall_classes.insert(2, "wall_piece_id", wall_classes.groupby("building_id").cumcount().to_numpy())
    wall_classes.insert(
        3, "surface_id",
        "b_" + wall_classes["building_id"].astype(str) + "_wall_" + wall_classes["wall_piece_id"].astype(str),
    )
    wall_classes["opening_ratio"] = wall_classes["wall_class"].map(OPENING_RATIO).astype(float)
    wall_classes["is_adiabatic"] = wall_classes["wall_class"].eq("party")
    return wall_classes
