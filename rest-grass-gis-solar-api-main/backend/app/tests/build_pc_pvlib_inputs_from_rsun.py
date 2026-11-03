import json

VECTOR = "suitable_polygons"
OUT_VEC = "pv_stats_all_days"
MAPSET = "session_699"

DAYS = [17, 47, 75, 105, 135, 162, 198, 228, 258, 288, 318, 344]

# times: 04:00 → 22:00 every 15 min
times = []
h, m = 4, 0
while True:
    times.append(f"{h:02d}_{m:02d}")
    if h == 22 and m == 0:
        break
    m += 15
    if m == 60:
        m = 0
        h += 1

pc = {}
i = 1

# 1) copy vector
pc[str(i)] = {
    "id": "copy_vec",
    "module": "g.copy",
    "inputs": {
        "vector": f"{VECTOR},{OUT_VEC}"
    }
}
i += 1

# 2) statistics for all days + times
for day in DAYS:
    for t in times:
        beam = f"beam_{day}_{t}"
        diff = f"diff_{day}_{t}"

        pc[str(i)] = {
            "id": f"beam_{day}_{t}",
            "module": "v.rast.stats",
            "inputs": {
                "map": OUT_VEC,
                "raster": beam,
                "method": "average",
                "column_prefix": beam
            }
        }
        i += 1

        pc[str(i)] = {
            "id": f"diff_{day}_{t}",
            "module": "v.rast.stats",
            "inputs": {
                "map": OUT_VEC,
                "raster": diff,
                "method": "average",
                "column_prefix": diff
            }
        }
        i += 1

# 3) export full attribute table
pc[str(i)] = {
    "id": "export_csv",
    "module": "v.db.select",
    "inputs": {
        "map": OUT_VEC,
        "separator": "comma",
        "file": f"/actinia_core/userdata/superadmin/pv_input_all_days_wide_{MAPSET}.csv"
    }
}

with open("pc_pv_all_days.json", "w") as f:
    json.dump(pc, f, indent=2)

print("Process chain written:")
print("  pc_pv_all_days.json")
print("  steps:", len(pc))
