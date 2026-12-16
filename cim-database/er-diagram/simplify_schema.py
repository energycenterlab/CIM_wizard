"""Simplified (merged) version of schema.json: as few tables as possible per module.

    python cim-database/er-diagram/simplify_schema.py          # schema.json -> schema_simplified.json
    ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/build_er.py \
        cim-database/er-diagram/schema_simplified.json
    ER_NAME=3dcitydb_energyade_dynamizer_simplified python cim-database/er-diagram/render_pdf.py

This is a design proposal drawn as an ER diagram; the database is not changed.

Three steps over the whole schema, then one merge per module (MERGES below).
1. Geometry leaves the feature tables. Every geometry column (lodN_multi_surface_id, lodN_solid_id,
   lodN_implicit_rep_id, terrain intersections, multi curves, other_geom, ...) becomes rows of the one
   `geometry` table, which already points to its owner (cityobject_id) and now also says which property
   the row is (`lod`, `property`), with implicit-geometry placement (`prototype_id`, `implicit_ref_point`,
   `implicit_transformation`). Kept in place: cityobject.envelope, address.multi_point, and the
   geometry value of a generic attribute.
2. `objectclass_id` stays only in cityobject: the copies in the subclass tables say the same thing.
3. index_table (the 3DCityDB's own index bookkeeping) is left out.

Merge rules (one Merge = one table, single-table inheritance: objectclass_id of the row says what it is):
- the rows of `tables` become rows of `target`; `hooks` (ADE tables adding columns to a class) become
  columns of `target`;
- `fold`: several "belongs to" foreign keys become one column, e.g. parent_id; within one source table the
  first one listed wins and the others are dropped (a row has one parent);
- `links`: a link table (child, parent) becomes the child's parent_id; `address_links` become address_id;
- every other column is kept once (same name = same column), NOT NULL only if NOT NULL in every source;
- foreign keys from anywhere into a merged table now point to `target`.
simplified_column_map.json says where every original column went.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent

GEOMETRY_TABLES = {"surface_geometry", "implicit_geometry", "grid_coverage"}
LINKS_TO_GEOMETRY = {"textureparam"}   # appearance data of a geometry: not a geometry property of a feature
KEEP_GEOMETRY = {"cityobject.envelope", "citymodel.envelope", "address.multi_point", "cityobject_genericattrib.geomval",
                 "cityobject_genericattrib.surface_geometry_id"}
DROP_TABLES = {"index_table"}


@dataclass
class Merge:
    target: str
    tables: list[str]
    comment: str
    hooks: list[str] = field(default_factory=list)
    fold: dict[str, tuple[list[str], str | None]] = field(default_factory=dict)  # new col -> (cols, ref; None=self)
    links: list[tuple[str, str, str]] = field(default_factory=list)              # (link table, child col, parent col)
    address_links: list[tuple[str, str]] = field(default_factory=list)          # (link table, owner col)
    rename: dict[str, str | None] = field(default_factory=dict)                 # "table.col" or "col" -> new / None
    retarget: dict[str, str] = field(default_factory=dict)                      # new col -> referenced table
    pk: list[str] | None = None
    add: list[dict] = field(default_factory=list)                               # extra columns
    add_fks: list[tuple[str, str]] = field(default_factory=list)                # (col, ref; "self" = target)


def parent(*cols: str) -> dict:
    return {"parent_id": (list(cols), None)}


MERGES = [
    # ------------------------------------------------------------------------------ core
    Merge("cityobject", ["cityobject", "citymodel"], hooks=["ng3_cityobject", "dym_cityobject"],
          comment="Every city object, and the city models (objectclass CityModel), with the Energy ADE "
                  "CityObject extension (layered_construction_id)"),
    Merge("cityobject_attribute", ["cityobject_genericattrib", "external_reference"],
          fold={"parent_id": (["parent_genattrib_id"], None), "root_id": (["root_genattrib_id"], None)},
          rename={"external_reference.uri": "urival"},
          comment="Generic attributes and external references of a city object"),
    Merge("generic_cityobject", ["generic_cityobject", "cityobjectgroup", "ng3_urban_function_area"],
          comment="GenericCityObject, CityObjectGroup and Energy ADE UrbanFunctionArea (a group)"),
    Merge("cityobject_relation", ["cityobject_member", "group_to_cityobject", "generalization", "ng3_ctyobj_relation"],
          rename={"cityobject_member.citymodel_id": "source_id", "cityobject_member.cityobject_id": "target_id",
                  "group_to_cityobject.cityobjectgroup_id": "source_id",
                  "group_to_cityobject.cityobject_id": "target_id",
                  "generalization.cityobject_id": "source_id", "generalization.generalizes_to_id": "target_id",
                  "ng3_ctyobj_relation.ng3_cityobject_id": "source_id",
                  "ng3_ctyobj_relation.cityobject_id": "target_id", "ng3_ctyobj_relation.id": None},
          retarget={"source_id": "cityobject", "target_id": "cityobject"}, pk=["source_id", "target_id"],
          add=[{"name": "kind", "type": "character varying(30)", "notnull": True,
                "comment": "member | group_member | generalization | energy (relation_type says which)"}],
          comment="City model members, group members (role), generalizations, Energy ADE CityObjectRelations"),
    # ------------------------------------------------------------------------------ geometry and appearance
    Merge("geometry", ["surface_geometry", "implicit_geometry", "grid_coverage"],
          add=[{"name": "lod", "type": "integer", "notnull": False, "comment": "0..4"},
               {"name": "property", "type": "character varying(256)", "notnull": False,
                "comment": "lod2Solid, lod0FootPrint, lod1TerrainIntersection, lod3ImplicitRepresentation, ..."},
               {"name": "prototype_id", "type": "bigint", "notnull": False,
                "comment": "implicit representation: the prototype geometry"},
               {"name": "implicit_ref_point", "type": "geometry(PointZ,32632)", "notnull": False, "comment": None},
               {"name": "implicit_transformation", "type": "character varying(1000)", "notnull": False,
                "comment": None}],
          add_fks=[("prototype_id", "self")],
          comment="All geometry: surface geometry trees, implicit prototypes, raster coverages, and every geometry "
                  "property of a city object (lod, property)"),
    Merge("surface_data", ["appearance", "surface_data", "tex_image"],
          fold={"cityobject_id": (["cityobject_id", "citymodel_id"], "cityobject")},
          links=[("appear_to_surface_data", "surface_data_id", "appearance_id")],
          comment="Appearances (theme, owner), their materials and textures, and texture images"),
    # ------------------------------------------------------------------------------ metadata
    Merge("ade", ["ade", "schema"], fold=parent("ade_id"),
          comment="Registered ADEs and their XML schemas (a schema's parent_id is its ADE)"),
    # ------------------------------------------------------------------------------ buildings, bridges, tunnels
    Merge("building", ["building", "building_installation", "building_furniture", "room", "thematic_surface", "opening"],
          hooks=["ng3_building", "ng3_thematic_surface", "ng3_opening"],
          fold={"parent_id": (["building_installation_id", "room_id", "building_id", "building_parent_id"], None),
                "root_id": (["building_root_id"], None)},
          links=[("opening_to_them_surface", "opening_id", "thematic_surface_id")],
          address_links=[("address_to_building", "building_id")],
          comment="Building, BuildingPart, Room, BuildingInstallation, BuildingFurniture, boundary surfaces, "
                  "openings, with the Energy ADE building / surface / opening attributes"),
    Merge("bridge", ["bridge", "bridge_constr_element", "bridge_installation", "bridge_furniture", "bridge_room",
                     "bridge_thematic_surface", "bridge_opening"],
          fold={"parent_id": (["bridge_installation_id", "bridge_constr_element_id", "bridge_room_id", "bridge_id",
                               "bridge_parent_id"], None), "root_id": (["bridge_root_id"], None)},
          links=[("bridge_open_to_them_srf", "bridge_opening_id", "bridge_thematic_surface_id")],
          address_links=[("address_to_bridge", "bridge_id")],
          comment="Bridge, BridgePart, BridgeRoom, construction elements, installations, furniture, surfaces, openings"),
    Merge("tunnel", ["tunnel", "tunnel_installation", "tunnel_furniture", "tunnel_hollow_space",
                     "tunnel_thematic_surface", "tunnel_opening"],
          fold={"parent_id": (["tunnel_installation_id", "tunnel_hollow_space_id", "tunnel_id", "tunnel_parent_id"],
                              None), "root_id": (["tunnel_root_id"], None)},
          links=[("tunnel_open_to_them_srf", "tunnel_opening_id", "tunnel_thematic_surface_id")],
          comment="Tunnel, TunnelPart, HollowSpace, installations, furniture, surfaces, openings"),
    # ------------------------------------------------------------------------------ other CityGML modules
    Merge("relief", ["relief_feature", "relief_component", "tin_relief", "masspoint_relief", "breakline_relief",
                     "raster_relief"],
          links=[("relief_feat_to_rel_comp", "relief_component_id", "relief_feature_id")],
          comment="ReliefFeature and its TIN, mass point, break line and raster components (parent_id)"),
    Merge("transportation", ["transportation_complex", "traffic_area"], fold=parent("transportation_complex_id"),
          comment="TransportationComplex (Road, Railway, Track, Square) and its (auxiliary) traffic areas"),
    Merge("vegetation", ["solitary_vegetat_object", "plant_cover"],
          comment="SolitaryVegetationObject and PlantCover"),
    Merge("waterbody", ["waterbody", "waterboundary_surface"],
          links=[("waterbod_to_waterbnd_srf", "waterboundary_surface_id", "waterbody_id")],
          comment="WaterBody and its water surfaces, ground surfaces and closure surfaces (parent_id)"),
    # ------------------------------------------------------------------------------ Dynamizer ADE
    Merge("dym_dynamizer", ["dym_dynamizer", "dym_timeseries", "dym_atomictimeseries", "dym_timeseriescomponent",
                            "dym_sensorconnection"],
          fold=parent("timeseries_id"), rename={"cityobject_dynamizers_id": "cityobject_id"},
          comment="Dynamizers (cityobject_id, attributeref), their time series (atomic, composite, components: "
                  "parent_id) and sensor connections"),
    # ------------------------------------------------------------------------------ Energy ADE
    Merge("ng3_zone", ["ng3_building_partition", "ng3_occupants"], fold=parent("building_partition_id"),
          address_links=[("ng3_address_to_building_unit", "building_unit_id")],
          comment="Thermal zones, usage zones and building units, and their occupants (parent_id)"),
    Merge("ng3_construction", ["ng3_library", "ng3_layered_construction", "ng3_layer", "ng3_material",
                               "ng3_optical_property"], fold=parent("layered_construction_id"),
          comment="Libraries, layered constructions, their layers (parent_id, material_id), materials and optical "
                  "properties"),
    Merge("ng3_schedule", ["ng3_schedule", "ng3_schedule_component", "ng3_time_series", "ng3_weather_data"],
          fold=parent("parent_schedule_id"),
          comment="Schedules and their components (parent_id), time series, weather data"),
    Merge("ng3_system", ["ng3_device", "ng3_solar_collector", "ng3_storage_device", "ng3_device_operation",
                         "ng3_resource", "ng3_utl_ntw_connection"], fold=parent("device_id"),
          rename={"ng3_solar_collector.type": "collector_type",
                  "ng3_solar_collector.type_codespace": "collector_type_codespace"},
          comment="Devices (solar collectors, storage), their operations (parent_id), resources and demands, "
                  "utility network connections of a city object"),
    Merge("ng3_attribute", ["ng3_qualified_attribute", "ng3_energy_perf_cert", "ng3_refurbishment_measure",
                            "ng3_suitability"],
          fold={"cityobject_id": (["building_partition_id", "building_id", "cityobject_id"], "cityobject")},
          comment="Qualified attributes, energy performance certificates, refurbishment measures and suitabilities "
                  "of a building, zone or city object"),
]


# ------------------------------------------------------------------------------------------------ engine
class Simplifier:
    def __init__(self, schema: dict) -> None:
        self.s = copy.deepcopy(schema)
        self.T: dict = self.s["tables"]
        # where every original column is now: "table.col" -> "table.col" or a note
        self.where = {f"{t}.{c['name']}": f"{t}.{c['name']}" for t, info in schema["tables"].items()
                      for c in info["columns"]}

    def move(self, old: str, new: str) -> None:
        for k, v in self.where.items():
            if v == old:
                self.where[k] = new

    def fks_of(self, t: str) -> list[dict]:
        return [f for f in self.s["fks"] if f["table"] == t]

    # -------------------------------------------------------------------------- global steps
    def cityobject_tables(self) -> set[str]:
        sub, changed = {"cityobject"}, True
        while changed:
            changed = False
            for f in self.s["fks"]:
                if f["columns"] == ["id"] and f["ref_table"] in sub and f["table"] not in sub:
                    sub.add(f["table"])
                    changed = True
        return sub

    def drop_column(self, t: str, col: str, note: str) -> None:
        self.T[t]["columns"] = [c for c in self.T[t]["columns"] if c["name"] != col]
        self.s["fks"] = [f for f in self.s["fks"] if not (f["table"] == t and col in f["columns"])]
        self.move(f"{t}.{col}", note)

    def externalize_geometry(self) -> None:
        for t in list(self.T):
            if t in GEOMETRY_TABLES | LINKS_TO_GEOMETRY:
                continue
            geom_fk = {f["columns"][0] for f in self.fks_of(t) if f["ref_table"] in GEOMETRY_TABLES}
            for c in list(self.T[t]["columns"]):
                n = c["name"]
                if f"{t}.{n}" in KEEP_GEOMETRY:
                    continue
                is_geom = (n in geom_fk or c["type"].startswith("geometry") or c["type"] == "raster"
                           or re.match(r"lod\d_implicit_(ref_point|transformation)$", n))
                if is_geom:
                    m = re.match(r"lod(\d)_(.+?)(_id)?$", n)
                    lod, prop = (m.group(1), m.group(2)) if m else ("", re.sub(r"_id$", "", n))
                    where = "implicit_ref_point" if "ref_point" in n else \
                        "implicit_transformation" if "transformation" in n else \
                        "prototype_id" if "implicit_rep" in n else "geometry"
                    self.drop_column(t, n, f"geometry.{where} (row with cityobject_id = the object"
                                           + (f", lod = {lod}" if lod else "") + f", property = '{prop}')")

    def drop_subclass_objectclass(self) -> None:
        for t in self.cityobject_tables() - {"cityobject"}:
            if any(c["name"] == "objectclass_id" for c in self.T[t]["columns"]):
                self.drop_column(t, "objectclass_id", "cityobject.objectclass_id (the same value)")

    def drop_tables(self) -> None:
        for t in DROP_TABLES:
            for c in self.T[t]["columns"]:
                self.move(f"{t}.{c['name']}", "(left out: 3DCityDB index bookkeeping)")
            del self.T[t]
            self.s["fks"] = [f for f in self.s["fks"] if t not in (f["table"], f["ref_table"])]
        # aggregation_info: one relationship between object classes (child, parent), not a weak entity
        self.T["aggregation_info"]["pk"] = ["child_id", "parent_id"]

    # -------------------------------------------------------------------------- one merge
    def merge(self, m: Merge) -> None:
        T = self.T
        rows, hooks = m.tables, m.hooks
        sources = rows + hooks
        link_tables = [lt for lt, _, _ in m.links] + [lt for lt, _ in m.address_links]
        for t in sources + link_tables:
            if t not in T:
                raise KeyError(f"{m.target}: no table {t}")

        def rename(t: str, c: str) -> str | None:
            for key in (f"{t}.{c}", c):
                if key in m.rename:
                    return m.rename[key]
            for new, (cols, _) in m.fold.items():
                if c in cols:
                    own = [x["name"] for x in T[t]["columns"] if x["name"] in cols]
                    return new if c == min(own, key=cols.index) else None
            return c

        cols: dict[str, dict] = {}
        notnull: dict[str, int] = {}
        for t in sources:
            for c in T[t]["columns"]:
                new = rename(t, c["name"])
                if new is None:
                    folded = next((n for n, (cs, _) in m.fold.items() if c["name"] in cs), None)
                    self.move(f"{t}.{c['name']}", f"{m.target}.{folded} (folded: one per row)" if folded
                              else "(dropped)")
                    continue
                if t in hooks and c["name"] == "id":
                    self.move(f"{t}.id", f"{m.target}.id")
                    continue
                self.move(f"{t}.{c['name']}", f"{m.target}.{new}")
                if new not in cols:
                    cols[new] = {**c, "name": new, "notnull": False}
                    notnull[new] = 0
                if c["notnull"] and t in rows:
                    notnull[new] += 1
        for new, n in notnull.items():
            cols[new]["notnull"] = n == len(rows)
        for lt, child, par in m.links:
            cols.setdefault("parent_id", {"name": "parent_id", "type": "bigint", "notnull": False, "comment": None})
            self.move(f"{lt}.{child}", f"{m.target}.id")
            self.move(f"{lt}.{par}", f"{m.target}.parent_id")
        for lt, owner in m.address_links:
            cols.setdefault("address_id", {"name": "address_id", "type": "bigint", "notnull": False, "comment": None})
            self.move(f"{lt}.address_id", f"{m.target}.address_id (one address per row)")
            self.move(f"{lt}.{owner}", f"{m.target}.id")
        for c in m.add:
            cols[c["name"]] = {"default": None, **c}

        first = ["id", "source_id", "target_id", "kind", "parent_id", "root_id", "cityobject_id", "address_id"]
        ordered = [cols[n] for n in first if n in cols] + [c for n, c in cols.items() if n not in first]
        pk = m.pk or ["id"]

        # foreign keys of the sources, renamed, redirected and deduplicated
        fks: dict[tuple, dict] = {}
        for f in self.s["fks"]:
            if f["table"] not in sources:
                continue
            new = [rename(f["table"], c) for c in f["columns"]]
            if None in new:
                continue
            ref = f["ref_table"]
            if new == ["id"] and (ref in sources or f["table"] in hooks):
                continue                                   # inheritance / hook link inside the merge
            ref = m.target if ref in sources else ref
            fold_ref = next((r for n, (_, r) in m.fold.items() if new == [n]), None)
            ref = m.retarget.get(new[0], fold_ref or ref)
            fks.setdefault((tuple(new), ref), {**f, "name": f"{m.target}_{'_'.join(new)}_fk", "table": m.target,
                                               "columns": new, "ref_table": ref})
        extra = [(c, "self") for c in ("parent_id",) if m.links] + [("address_id", "address")
                                                                    for _ in m.address_links[:1]] + m.add_fks
        for col, ref in extra:
            ref = m.target if ref == "self" else ref
            fks.setdefault(((col,), ref), {"name": f"{m.target}_{col}_fk", "table": m.target, "columns": [col],
                                           "ref_table": ref, "ref_columns": ["id"], "on_delete": "a"})

        gone = set(sources) | set(link_tables)
        others = [{**f, "ref_table": m.target if f["ref_table"] in sources else f["ref_table"]}
                  for f in self.s["fks"] if f["table"] not in gone]
        self.s["fks"] = others + list(fks.values())
        rows_est = sum(T[t]["rows_est"] or 0 for t in rows)
        for t in gone:
            del T[t]
        T[m.target] = {"comment": m.comment, "rows_est": rows_est, "columns": ordered, "pk": pk, "unique": []}
        for o in self.s["objectclass"]:
            if o["tablename"] in sources:
                o["tablename"] = m.target
        self.s.setdefault("simplified_from", {})[m.target] = sources + link_tables

    def run(self) -> dict:
        self.drop_tables()
        self.externalize_geometry()
        self.drop_subclass_objectclass()
        for m in MERGES:
            self.merge(m)
        self.drop_subclass_objectclass()   # rows that were not CityObjects (optical properties, sensor connections,
                                           # qualified attributes) are now rows of a CityObject table
        # self references that became the same column twice are deduplicated by merge(); drop FKs to tables
        # that no longer exist (none expected)
        missing = {f["ref_table"] for f in self.s["fks"]} - set(self.T)
        if missing:
            raise RuntimeError(f"foreign keys to missing tables: {missing}")
        self.s["tables"] = dict(sorted(self.T.items()))
        return self.s


def main() -> None:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "schema.json"
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "schema_simplified.json"
    schema = json.loads(src.read_text())
    simp = Simplifier(schema)
    out = simp.run()
    dst.write_text(json.dumps(out, indent=1))
    by_table: dict[str, dict[str, str]] = {}
    for k, v in simp.where.items():
        t, c = k.split(".", 1)
        by_table.setdefault(t, {})[c] = v
    (HERE / "simplified_column_map.json").write_text(json.dumps(by_table, indent=1))
    n_cols = sum(len(t["columns"]) for t in out["tables"].values())
    print(f"{len(schema['tables'])} -> {len(out['tables'])} tables, {n_cols} columns, {len(out['fks'])} foreign keys")
    for t in sorted(out["tables"]):
        print(f"  {t}: {len(out['tables'][t]['columns'])} columns, pk {out['tables'][t]['pk']}")


if __name__ == "__main__":
    main()
