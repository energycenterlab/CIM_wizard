import geopandas as gpd

DBGT_TO_SCHEMA = {
    "categoria_uso": "landuse_category",
    "epoca_costruzione": "construction_period",
    "numero_piani": "floor_count_raw",
    "altezza_edificio": "building_height_m",
    "valenza_storica": "heritage_status",
    "nome": "name",
    "qt_gronda": "eave_elevation_m",
    "qt_suolo": "ground_elevation_m",
    "gruppo": "filter_buildings_outof_polygons",
}
METHODS = {
    "lod0_footprint_method": "DBGT",
    "filter_buildings_outof_polygons_method": "DBGT",
    "landuse_category_method": "DBGT",
    "construction_period_method": "DBGT",
    "floor_count_raw_method": "DBGT",
    "building_height_method": "DBGT",
    "heritage_status_method": "DBGT",
    "name_method": "DBGT",
    "eave_elevation_method": "DBGT",
    "ground_elevation_method": "DBGT",
    "addresses_method": "civici_202211.csv",
    "number_of_addresses_method": "assign_addresses_to_buildings",
}
EXPRESS_ORDER = [
    "lod0_footprint_4326", "lod0_footprint_method",
    "building_id", "building_id_method",
    "landuse_category", "landuse_category_method",
    "filter_buildings_outof_polygons", "filter_buildings_outof_polygons_method",
    "construction_period", "construction_period_method",
    "floor_count_raw", "floor_count_raw_method",
    "building_height_m", "building_height_method",
    "eave_elevation_m", "eave_elevation_method",
    "ground_elevation_m", "ground_elevation_method",
    "heritage_status", "heritage_status_method",
    "name", "name_method",
    "addresses", "addresses_method",
    "number_of_addresses", "number_of_addresses_method",
]


def to_express_schema(buildings: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """DBGT fields onto the express schema, each with a `_method` provenance column.

    The geometry becomes `lod0_footprint_4326`. DBGT fields outside the schema
    (codice_intesa, transito, descrizione) are dropped.
    """
    result = buildings.rename(columns=DBGT_TO_SCHEMA).rename_geometry("lod0_footprint_4326")
    for column, method in METHODS.items():
        result[column] = method
    return result[EXPRESS_ORDER]
