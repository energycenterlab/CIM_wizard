import argparse, json

VECTOR = "suitable_polygons"
OUT_VEC_PREFIX = "pv_stats_day"

def build_times():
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
    return times

def main(day: int, src_mapset: str):
    times = build_times()
    out_vec = f"{OUT_VEC_PREFIX}_{day}"

    pc = {}
    i = 1

    # 0) cleanup (safe)
    pc[str(i)] = {
        "id": "cleanup_prev_vec",
        "module": "g.remove",
        "flags": "f",
        "inputs": {"type": "vector", "name": out_vec}
    }
    i += 1

    # 1) copy vector FROM src_mapset -> current mapset
    pc[str(i)] = {
        "id": "copy_vec",
        "module": "g.copy",
        "inputs": {"vector": f"{VECTOR}@{src_mapset},{out_vec}"}
    }
    i += 1

    # 2) stats for this day (rasters are in src_mapset)
    for t in times:
        beam = f"beam_{day}_{t}"
        diff = f"diff_{day}_{t}"

        pc[str(i)] = {
            "id": f"beam_{day}_{t}",
            "module": "v.rast.stats",
            "inputs": {
                "map": out_vec,
                "raster": f"{beam}@{src_mapset}",
                "method": "average",
                "column_prefix": beam
            }
        }
        i += 1

        pc[str(i)] = {
            "id": f"diff_{day}_{t}",
            "module": "v.rast.stats",
            "inputs": {
                "map": out_vec,
                "raster": f"{diff}@{src_mapset}",
                "method": "average",
                "column_prefix": diff
            }
        }
        i += 1

    # 3) add + fill columns (correct map = out_vec)
    pc[str(i)] = {
        "id": "add_polygon_id",
        "module": "v.db.addcolumn",
        "inputs": {"map": out_vec, "columns": "polygon_id integer"}
    }
    i += 1

    pc[str(i)] = {
        "id": "fill_polygon_id",
        "module": "v.db.update",
        "inputs": {"map": out_vec, "column": "polygon_id", "query_column": "cat"}
    }
    i += 1

    pc[str(i)] = {
        "id": "add_building_id",
        "module": "v.db.addcolumn",
        "inputs": {"map": out_vec, "columns": "building_id integer"}
    }
    i += 1

    pc[str(i)] = {
        "id": "fill_building_id",
        "module": "v.db.update",
        "inputs": {"map": out_vec, "column": "building_id", "query_column": "fid"}
    }
    i += 1

    # 4) export CSV
    pc[str(i)] = {
        "id": "export_csv",
        "module": "v.db.select",
        "inputs": {
            "map": out_vec,
            "separator": "comma",
            "file": f"/actinia_core/userdata/actinia-gdi/pv_input_day_{day}_wide_{src_mapset}.csv"
        }
    }

    out = f"pc_pv_day_{day}.json"
    with open(out, "w") as f:
        json.dump(pc, f, indent=2)

    print(out, "steps:", len(pc))

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", type=int, required=True)
    ap.add_argument("--src-mapset", type=str, required=True)
    args = ap.parse_args()
    main(args.day, args.src_mapset)
