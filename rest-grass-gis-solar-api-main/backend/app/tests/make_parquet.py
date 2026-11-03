import pandas as pd

df = pd.read_csv("pv_input_day17_wide_session_699.csv")

# ---------- WIDE ----------
df.to_parquet("pv_input_day17_wide.parquet", index=False)

# ---------- LONG ----------
value_cols = [
    c for c in df.columns
    if c.startswith("beam_17_") or c.startswith("diff_17_")
]

id_cols = [c for c in df.columns if c not in value_cols]

long = df.melt(
    id_vars=id_cols,
    value_vars=value_cols,
    var_name="var",
    value_name="irr_value"
)

long["component"] = long["var"].str.split("_").str[0]
long["day"] = long["var"].str.split("_").str[1]
long["time"] = (
    long["var"].str.split("_").str[2]
    + ":" +
    long["var"].str.split("_").str[3]
)
long["metric"] = long["var"].str.split("_").str[-1]

long.drop(columns=["var"], inplace=True)

long.to_parquet("pv_input_day17_long.parquet", index=False)

print("Parquet files generated successfully")
