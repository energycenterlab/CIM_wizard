import pandas as pd

PARQUET_PATH = "/home/farinaz/thesis/rest-sun-grass/data/actinia-data/userdata/suitable_areas/admin_epsg4326/session_716/suitable_areas.parquet"


print("\n--- Pandas columns check ---")
df = pd.read_parquet(PARQUET_PATH)
print("Columns:", list(df.columns))
print("Rows:", len(df))

print("\n--- GeoPandas geometry check ---")
try:
    import geopandas as gpd
    gdf = gpd.read_parquet(PARQUET_PATH)
    print("Type:", type(gdf))
    print("Columns:", list(gdf.columns))
    print("CRS:", gdf.crs)
    print("Active geometry name:", gdf.geometry.name)
    print(gdf.head(2))
except Exception as e:
    print("GeoPandas read failed:", repr(e))
