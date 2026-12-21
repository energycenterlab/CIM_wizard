from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

REFERENCE_NAME = "buildings_with_addresses.csv"


def _normalised_wkt(geometries) -> np.ndarray:
    return shapely.to_wkt(shapely.normalize(np.asarray(geometries)), rounding_precision=6)


def assign_project_building_ids(
    buildings: gpd.GeoDataFrame,
    reference_csv: str | Path,
    min_iou: float = 0.8,
) -> gpd.GeoDataFrame:
    """Integer `building_id` n of the project's building list, written as gml:id `b_<n>` (as on 3DCityDB 65432).

    The reference is `buildings_with_addresses.csv` (DBGT principal buildings, `building_id` 0..70508): its
    row n is the building `b_<n>` of the Torino city model on 65432. DBGT publishes no building identifier,
    so a building is matched by its footprint, in this order:

    1. the same footprint (EPSG:4326, normalised, 6 decimals);
    2. else the unmatched reference footprint it overlaps most, if IoU >= `min_iou` (one to one, best first);
    3. else a new number after the reference's largest, in footprint order, so it is stable for the same input.

    Run it on the whole source before clipping to a window: rule 3 numbers depend on the buildings given.
    `building_id_method` says which rule gave the id.
    """
    reference = pd.read_csv(reference_csv, usecols=["building_id", "geometry"])
    ref_ids = reference["building_id"].to_numpy()
    ref_geom = gpd.GeoSeries.from_wkt(reference["geometry"], crs="EPSG:4326")
    source = buildings.geometry.to_crs("EPSG:4326")

    lookup = dict(zip(_normalised_wkt(ref_geom), ref_ids))
    keys = _normalised_wkt(source)
    ids = pd.array([lookup.get(k) for k in keys], dtype="Int64")
    method = np.where(pd.notna(ids), f"same footprint as {REFERENCE_NAME}", None).astype(object)

    unmatched = np.flatnonzero(pd.isna(ids))
    if len(unmatched):
        taken = set(ids.dropna().tolist())
        free = ~pd.Series(ref_ids).isin(taken).to_numpy()
        left = gpd.GeoDataFrame({"i": unmatched}, geometry=source.iloc[unmatched].to_crs("EPSG:32632").values,
                                crs="EPSG:32632")
        right = gpd.GeoDataFrame({"ref": ref_ids[free]}, geometry=ref_geom[free].to_crs("EPSG:32632").values,
                                 crs="EPSG:32632")
        pairs = gpd.sjoin(left, right, predicate="intersects")[["i", "ref"]]
        if len(pairs):
            a = left.set_index("i").geometry.loc[pairs["i"]].to_numpy()
            b = right.set_index("ref").geometry.loc[pairs["ref"]].to_numpy()
            pairs["iou"] = shapely.area(shapely.intersection(a, b)) / shapely.area(shapely.union(a, b))
            used_i, used_ref = set(), set()
            for row in pairs.loc[pairs["iou"] >= min_iou].sort_values("iou", ascending=False).itertuples():
                if row.i in used_i or row.ref in used_ref:
                    continue
                used_i.add(row.i)
                used_ref.add(row.ref)
                ids[row.i] = row.ref
                method[row.i] = f"footprint overlap IoU {row.iou:.2f} with {REFERENCE_NAME}"

    new = np.flatnonzero(pd.isna(ids))
    for k, i in enumerate(sorted(new, key=lambda i: keys[i])):
        ids[i] = int(ref_ids.max()) + 1 + k
        method[i] = f"new: not in {REFERENCE_NAME}, numbered after its last building"

    result = buildings.copy()
    result["building_id"] = ids.astype("int64")
    result["building_id_method"] = method
    if result["building_id"].duplicated().any():
        raise ValueError("assign_project_building_ids produced duplicate ids")
    return result
