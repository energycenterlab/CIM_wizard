import pandas as pd

csv_path = r"C:\Users\Farinaz\Documents\roof_points_static_raw.csv"
out_path = r"C:\Users\Farinaz\Documents\points_static.parquet"

# Read CSV
df = pd.read_csv(csv_path)

# Ensure horizon columns in correct order (step=20)
h_cols = [f"h{ang:03d}" for ang in range(0, 360, 20)]  # 000..340

missing = [c for c in h_cols if c not in df.columns]
if missing:
    raise ValueError(f"Missing horizon columns: {missing}")

# Build horizon_angles as list<float>
df["horizon_angles"] = df[h_cols].values.tolist()

# Keep only required columns in exact order
df_out = df[["point_id", "x", "y", "slope", "aspect", "horizon_angles"]]

# Write parquet
df_out.to_parquet(out_path, index=False)

print("Wrote:", out_path)
print("Rows:", len(df_out))
print(df_out.head(3))
