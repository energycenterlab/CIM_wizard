import uuid

import geopandas as gpd
import shapely

BUILDING_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "cim_wizard/building")


def add_building_ids(
    buildings: gpd.GeoDataFrame,
    source: str = "DBGT",
    precision_m: float = 0.1,
) -> gpd.GeoDataFrame:
    """Deterministic uuid5 building_id from the source name and the rounded footprint.

    DBGT publishes no per-building identifier (codice_intesa is the national
    class code 020102), so the key is the footprint rounded in EPSG:32632.
    """
    metric = buildings.geometry.to_crs("EPSG:32632").to_numpy()
    keys = shapely.to_wkt(shapely.set_precision(metric, precision_m), rounding_precision=3)
    result = buildings.copy()
    result["building_id"] = [str(uuid.uuid5(BUILDING_NAMESPACE, f"{source}|{key}")) for key in keys]
    result["building_id_method"] = f"uuid5({source}, footprint rounded {precision_m} m EPSG:32632)"
    return result
