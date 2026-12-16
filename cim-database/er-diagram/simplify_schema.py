"""Simplified (merged) version of schema.json: one table per feature family.

    python cim-database/er-diagram/simplify_schema.py          # schema.json -> schema_simplified.json
    ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/build_er.py \
        cim-database/er-diagram/schema_simplified.json
    ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/render_pdf.py

Three families are each folded into one table (single-table inheritance, `objectclass_id` says what a row is):

  building  <- building, building_installation, building_furniture, room, thematic_surface, opening,
               opening_to_them_surface, address_to_building,
               and the Energy ADE hooks ng3_building, ng3_thematic_surface, ng3_opening (energy attributes)
  bridge    <- bridge, bridge_constr_element, bridge_installation, bridge_furniture, bridge_room,
               bridge_thematic_surface, bridge_opening, bridge_open_to_them_srf, address_to_bridge
  tunnel    <- tunnel, tunnel_installation, tunnel_furniture, tunnel_hollow_space, tunnel_thematic_surface,
               tunnel_opening, tunnel_open_to_them_srf

Column rules inside a family:
- every "belongs to" foreign key (building_parent_id, building_id, room_id, building_installation_id, the
  opening -> thematic surface link, ...) becomes one self reference `parent_id`; the most specific one wins
  (a wall surface of a room points to the room, a window to its wall);
- `*_root_id` becomes `root_id` (the top-level building / bridge / tunnel);
- `lodN_brep_id` becomes `lodN_multi_surface_id` (both are surface_geometry roots);
- address link tables become an `address_id` column (one address per row: a simplification);
- every other column is kept once (same name = same column); it is NOT NULL only if it is NOT NULL in every
  merged table.
Foreign keys from other tables into a merged table (ng3_building_partition.building_id,
ng3_them_surf_to_thermal_zone.thematic_surface_id, ng3_qualified_attribute.building_id, ...) are redirected to it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

FAMILIES = {
    "building": {
        "tables": ["building", "building_installation", "building_furniture", "room", "thematic_surface", "opening"],
        "hooks": ["ng3_building", "ng3_thematic_surface", "ng3_opening"],
        # most specific parent first: when a table has several, the first one present is kept
        "parent": ["building_installation_id", "room_id", "building_id", "building_parent_id"],
        "root": ["building_root_id"],
        "open_link": ("opening_to_them_surface", "opening_id", "thematic_surface_id"),
        "address_link": ("address_to_building", "building_id"),
    },
    "bridge": {
        "tables": ["bridge", "bridge_constr_element", "bridge_installation", "bridge_furniture", "bridge_room",
                   "bridge_thematic_surface", "bridge_opening"],
        "hooks": [],
        "parent": ["bridge_installation_id", "bridge_constr_element_id", "bridge_room_id", "bridge_id",
                   "bridge_parent_id"],
        "root": ["bridge_root_id"],
        "open_link": ("bridge_open_to_them_srf", "bridge_opening_id", "bridge_thematic_surface_id"),
        "address_link": ("address_to_bridge", "bridge_id"),
    },
    "tunnel": {
        "tables": ["tunnel", "tunnel_installation", "tunnel_furniture", "tunnel_hollow_space",
                   "tunnel_thematic_surface", "tunnel_opening"],
        "hooks": [],
        "parent": ["tunnel_installation_id", "tunnel_hollow_space_id", "tunnel_id", "tunnel_parent_id"],
        "root": ["tunnel_root_id"],
        "open_link": ("tunnel_open_to_them_srf", "tunnel_opening_id", "tunnel_thematic_surface_id"),
        "address_link": None,
    },
}

COMMENTS = {
    "building": "Merged: Building, BuildingPart, Room, BuildingInstallation, BuildingFurniture, boundary surfaces, "
                "openings (objectclass_id tells which), with Energy ADE building / surface / opening attributes",
    "bridge": "Merged: Bridge, BridgePart, BridgeRoom, BridgeConstructionElement, BridgeInstallation, "
              "BridgeFurniture, boundary surfaces, openings (objectclass_id tells which)",
    "tunnel": "Merged: Tunnel, TunnelPart, HollowSpace, TunnelInstallation, TunnelFurniture, boundary surfaces, "
              "openings (objectclass_id tells which)",
}


def simplify(schema: dict) -> tuple[dict, dict]:
    T = schema["tables"]
    fks = schema["fks"]
    redirect: dict[str, str] = {}            # old table -> merged table
    for fam, spec in FAMILIES.items():
        for t in spec["tables"] + spec["hooks"]:
            redirect[t] = fam
    link_tables = {spec["open_link"][0] for spec in FAMILIES.values()} | \
                  {spec["address_link"][0] for spec in FAMILIES.values() if spec["address_link"]}
    mapping: dict[str, dict] = {}            # report: old table.column -> new column

    new_tables: dict[str, dict] = {}
    new_fks: list[dict] = []

    for fam, spec in FAMILIES.items():
        members = spec["tables"]
        cols: dict[str, dict] = {}           # new name -> column
        present: dict[str, int] = {}         # new name -> how many member tables have it NOT NULL
        fam_fks: dict[tuple, dict] = {}
        fam_map: dict[str, str] = {}

        def rename(table: str, col: str) -> str | None:
            if col in spec["root"]:
                return "root_id"
            if col in spec["parent"]:
                own = [c["name"] for c in T[table]["columns"] if c["name"] in spec["parent"]]
                best = min(own, key=spec["parent"].index)
                return "parent_id" if col == best else None
            if col.endswith("_brep_id"):
                return col.replace("_brep_id", "_multi_surface_id")
            return col

        def add_col(table: str, c: dict, force_null: bool = False) -> None:
            new = rename(table, c["name"])
            fam_map[f"{table}.{c['name']}"] = new or "(dropped: a more specific parent_id is kept)"
            if new is None:
                return
            if new not in cols:
                cols[new] = {"name": new, "type": c["type"], "notnull": False, "comment": c.get("comment")}
                present[new] = 0
            if c["notnull"] and not force_null:
                present[new] += 1

        for t in members:
            for c in T[t]["columns"]:
                add_col(t, c)
        for h in spec["hooks"]:
            for c in T[h]["columns"]:
                if c["name"] != "id":
                    add_col(h, c, force_null=True)
                else:
                    fam_map[f"{h}.id"] = "id"
        # parent_id from the opening <-> thematic surface link, address_id from the address link
        lt, op_col, ts_col = spec["open_link"]
        fam_map[f"{lt}.{op_col}"] = "id (rows that are openings)"
        fam_map[f"{lt}.{ts_col}"] = "parent_id"
        if "parent_id" not in cols:
            cols["parent_id"] = {"name": "parent_id", "type": "bigint", "notnull": False, "comment": None}
            present["parent_id"] = 0
        if spec["address_link"]:
            at, _ = spec["address_link"]
            fam_map[f"{at}.address_id"] = "address_id"
            fam_map[f"{at}.{spec['address_link'][1]}"] = "id"
            cols.setdefault("address_id", {"name": "address_id", "type": "bigint", "notnull": False, "comment": None})

        for name, c in cols.items():
            c["notnull"] = present.get(name, 0) == len(members)

        # column order: id, objectclass_id, parent_id, root_id, address_id, then the rest as met
        first = ["id", "objectclass_id", "parent_id", "root_id", "address_id"]
        ordered = [cols[n] for n in first if n in cols] + [c for n, c in cols.items() if n not in first]
        rows = sum(T[t]["rows_est"] or 0 for t in members)
        new_tables[fam] = {"comment": COMMENTS[fam], "rows_est": rows, "columns": ordered, "pk": ["id"],
                           "unique": []}

        # outgoing foreign keys of the family, renamed and deduplicated
        for f in fks:
            if f["table"] not in members and f["table"] not in spec["hooks"]:
                continue
            if f["table"] in spec["hooks"] and f["columns"] == ["id"]:
                continue                                         # hook -> its base table: now the same row
            newc = [rename(f["table"], c) for c in f["columns"]]
            if None in newc:
                continue
            ref = redirect.get(f["ref_table"], f["ref_table"])
            key = (tuple(newc), ref)
            if key not in fam_fks:
                fam_fks[key] = {**f, "name": f"{fam}_{'_'.join(newc)}_fk", "table": fam, "columns": newc,
                                "ref_table": ref}
        for (c, r) in [(("parent_id",), fam), (("address_id",), "address")]:
            if c[0] in cols and (c, r) not in fam_fks:
                fam_fks[(c, r)] = {"name": f"{fam}_{c[0]}_fk", "table": fam, "columns": list(c), "ref_table": r,
                                   "ref_columns": ["id"], "on_delete": "a"}
        new_fks += fam_fks.values()
        mapping[fam] = fam_map

    # every other table is kept; foreign keys into merged tables are redirected
    for t, info in T.items():
        if t in redirect or t in link_tables:
            continue
        new_tables[t] = info
    for f in fks:
        if f["table"] in redirect or f["table"] in link_tables:
            continue
        new_fks.append({**f, "ref_table": redirect.get(f["ref_table"], f["ref_table"])})

    objectclass = [{**o, "tablename": redirect.get(o["tablename"], o["tablename"])} for o in schema["objectclass"]]
    out = {**schema, "tables": dict(sorted(new_tables.items())), "fks": new_fks, "objectclass": objectclass,
           "simplified_from": {fam: spec["tables"] + spec["hooks"] +
                               [spec["open_link"][0]] + ([spec["address_link"][0]] if spec["address_link"] else [])
                               for fam, spec in FAMILIES.items()}}
    return out, mapping


def main() -> None:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "schema.json"
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "schema_simplified.json"
    schema = json.loads(src.read_text())
    out, mapping = simplify(schema)
    dst.write_text(json.dumps(out, indent=1))
    (HERE / "simplified_column_map.json").write_text(json.dumps(mapping, indent=1))
    n_cols = sum(len(t["columns"]) for t in out["tables"].values())
    print(f"{len(schema['tables'])} -> {len(out['tables'])} tables, {n_cols} columns, {len(out['fks'])} foreign keys")
    for fam in FAMILIES:
        t = out["tables"][fam]
        print(f"  {fam}: {len(t['columns'])} columns, ~{t['rows_est']} rows")


if __name__ == "__main__":
    main()
