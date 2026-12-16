"""Generate the SQLAlchemy models and Pydantic schemas from a schema snapshot.

    python tools/generate.py [src/citydb_orm/snapshot/citydb_v4.json]

Writes src/citydb_orm/models/_generated.py and src/citydb_orm/schemas/_generated.py. Do not edit those
files: change this generator (or the hand-written modules next to them) and run it again.

Mapping rules
- Every table becomes a Table object (`t_<table>`) and a mapped class (imperative table, typed
  `Mapped[...]` annotations for type checkers).
- A table whose primary key is a foreign key to a table that stores CityGML/ADE classes, and which is named
  in `objectclass.tablename`, is a subclass (joined-table inheritance): Building(CityObject),
  Ng3SolarCollector(Ng3Device(CityObject)), DymAtomicTimeseries(DymTimeseries(CityObject)), ...
  The `objectclass_id` columns of the subclass and its ancestors are one attribute.
- The discriminator is `objectclass.tablename` of the row's `objectclass_id`, read in SQL. It does not
  depend on the ids the ADEs got when they were registered in a particular database.
- A table whose primary key is a foreign key but which stores no class (ng3_building, ng3_cityobject,
  ng3_thematic_surface, ng3_opening, dym_cityobject) is an ADE hook: a 1:1 relationship named after the
  hook table (`building.ng3_building`), cascading saves and deletes.
- Every other single-column foreign key gives a many-to-one relationship named after the column without
  `_id`, and a one-to-many collection on the referenced class (except on the hubs SURFACE_GEOMETRY,
  IMPLICIT_GEOMETRY, OBJECTCLASS, ...).
- Pydantic: `<Class>Read` (from_attributes) and `<Class>Create` per class, following the same inheritance.
"""

from __future__ import annotations

import json
import keyword
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "citydb_orm"

CLASS_NAMES = {
    "cityobject": "CityObject", "cityobject_genericattrib": "CityObjectGenericAttrib", "citymodel": "CityModel",
    "cityobject_member": "CityObjectMember", "cityobjectgroup": "CityObjectGroup",
    "group_to_cityobject": "GroupToCityObject", "objectclass": "ObjectClass", "ade": "ADE",
    "database_srs": "DatabaseSRS", "tex_image": "TexImage", "textureparam": "TextureParam",
    "generic_cityobject": "GenericCityObject", "address_to_building": "AddressToBuilding",
    "solitary_vegetat_object": "SolitaryVegetationObject", "waterbod_to_waterbnd_srf": "WaterbodyToWaterboundarySurface",
    "waterboundary_surface": "WaterboundarySurface", "relief_feat_to_rel_comp": "ReliefFeatureToReliefComponent",
    "tin_relief": "TINRelief",
    "ng3_cityobject": "Ng3CityObject", "ng3_ctyobj_relation": "Ng3CityObjectRelation",
    "dym_cityobject": "DymCityObject", "dym_dynamizer": "DymDynamizer", "dym_timeseries": "DymTimeseries",
    "dym_atomictimeseries": "DymAtomicTimeseries", "dym_timeseriescomponent": "DymTimeseriesComponent",
    "dym_sensorconnection": "DymSensorConnection",
}
BACKREF_NAMES = {  # (child table, fk column) -> collection name on the referenced class
    ("cityobject_genericattrib", "cityobject_id"): "generic_attributes",
    ("cityobject_genericattrib", "parent_genattrib_id"): "children",
    ("external_reference", "cityobject_id"): "external_references",
    ("dym_dynamizer", "cityobject_dynamizers_id"): "dynamizers",
    ("thematic_surface", "building_id"): "boundary_surfaces",
    ("thematic_surface", "room_id"): "boundary_surfaces",
    ("thematic_surface", "building_installation_id"): "boundary_surfaces",
    ("building", "building_parent_id"): "building_parts",
    ("ng3_building_partition", "building_id"): "building_partitions",
    ("ng3_qualified_attribute", "building_id"): "qualified_attributes",
    ("ng3_energy_perf_cert", "building_id"): "energy_performance_certificates",
    ("ng3_refurbishment_measure", "building_id"): "refurbishment_measures",
    ("ng3_layer", "layered_construction_id"): "layers",
    ("dym_timeseriescomponent", "timeseries_id"): "components",
}
HUBS = {"surface_geometry", "implicit_geometry", "objectclass", "ade", "schema", "tex_image", "database_srs",
        "grid_coverage", "address"}
ON_DELETE = {"c": "CASCADE", "n": "SET NULL", "r": "RESTRICT", "d": "SET DEFAULT"}


def camel(table: str) -> str:
    return CLASS_NAMES.get(table) or "".join(p[:1].upper() + p[1:] for p in table.split("_"))


def plural(name: str) -> str:
    if re.search(r"[^aeiou]y$", name):
        return name[:-1] + "ies"
    if re.search(r"(s|x|ch|sh)$", name):
        return name + "es"
    return name + "s"


def stem(col: str) -> str:
    return col[:-3] if col.endswith("_id") else col


KEYS: dict[tuple[str, str], str] = {}   # (table, column) -> attribute name, when it is not the column name


def attr_name(col: str, table: str | None = None) -> str:
    if table and (table, col) in KEYS:
        return KEYS[(table, col)]
    return col + "_" if keyword.iskeyword(col) or col in {"metadata", "registry"} else col


# ------------------------------------------------------------------------------------------------ types
@dataclass
class ColType:
    sa: str          # SQLAlchemy type expression
    py: str          # Python type for Mapped[] and Pydantic
    pyd: str = ""    # Pydantic type when it differs (constraints, geometry)


def col_type(typ: str, name: str) -> ColType:
    m = re.fullmatch(r"geometry\((\w+?)(?:,(\d+))?\)", typ)
    if m:
        gtype = m.group(1).upper()
        srid = m.group(2) or "-1"
        dim = 3 if gtype.endswith("Z") else 2
        return ColType(f'Geometry("{gtype}", srid={srid}, dimension={dim}, spatial_index=False)',
                       "WKBElement | str", "Geometry")
    if typ == "geometry":
        return ColType("Geometry(spatial_index=False)", "WKBElement | str", "Geometry")
    m = re.fullmatch(r"character varying(?:\((\d+)\))?", typ)
    if m:
        n = m.group(1)
        return ColType(f"String({n})" if n else "String", "str",
                       f"Annotated[str, Field(max_length={n})]" if n else "str")
    m = re.fullmatch(r"numeric(?:\((\d+),(\d+)\))?", typ)
    if m:
        if name.startswith("is_"):
            return ColType("NumericFlag", "bool")
        if m.group(2) == "0":
            return ColType(f"IntNumeric({m.group(1)}, 0)", "int")
        return ColType("FloatNumeric", "float")
    simple = {
        "bigint": ("BigInteger", "int"), "integer": ("Integer", "int"), "text": ("Text", "str"),
        "double precision": ("Double", "float"), "bytea": ("LargeBinary", "bytes"), "date": ("Date", "date"),
        "timestamp with time zone": ("DateTime(timezone=True)", "datetime"),
        "time without time zone": ("Time", "time"), "raster": ("Raster(spatial_index=False)", "Any"),
        "index_obj": ("NullType", "Any"),
    }
    if typ in simple:
        return ColType(*simple[typ])
    raise ValueError(f"unmapped column type {typ!r} ({name})")


# ------------------------------------------------------------------------------------------------ model
@dataclass
class Rel:
    name: str
    target: str            # target table
    col: str               # fk column (on the many side)
    many_table: str        # table holding the fk column
    one_table: str         # referenced table
    collection: bool
    back: str | None
    self_ref: bool = False
    hook: bool = False     # 1:1 ADE hook (owner side gets uselist=False + cascade)


@dataclass
class Cls:
    table: str
    name: str
    parent: str | None = None        # parent table (inheritance)
    hook_of: str | None = None
    combined: set[str] = field(default_factory=set)   # columns that are one attribute with the ancestors'
    rels: list[Rel] = field(default_factory=list)
    classes: list[dict] = field(default_factory=list)  # objectclass rows stored in this table


def build(snap: dict) -> dict[str, Cls]:
    T = snap["tables"]
    fks_of = defaultdict(list)
    for f in snap["fks"]:
        fks_of[f["table"]].append(f)
    has_class = {o["tablename"] for o in snap["objectclass"] if o["tablename"]}
    classes = {t: Cls(t, camel(t)) for t in T}
    for o in snap["objectclass"]:
        if o["tablename"] in classes:
            classes[o["tablename"]].classes.append(o)
    for t, c in classes.items():
        for f in fks_of[t]:
            if f["columns"] == T[t]["pk"] and len(f["columns"]) == 1 and f["ref_table"] != t:
                if t in has_class and f["ref_table"] in has_class | {"cityobject"}:
                    c.parent = f["ref_table"]
                else:
                    c.hook_of = f["ref_table"]
    # inherited column names: id always; objectclass_id when an ancestor has it
    for t, c in classes.items():
        if c.parent:
            c.combined.add("id")
            own = {col["name"] for col in T[t]["columns"]}
            for anc in ancestors(classes, t):
                if "objectclass_id" in own and "objectclass_id" in {col["name"] for col in T[anc]["columns"]}:
                    c.combined.add("objectclass_id")

    # a subclass column with the name of an ancestor's column is a different attribute: prefix it
    for t, c in classes.items():
        inherited = {col["name"] for a in ancestors(classes, t) for col in T[a]["columns"]}
        short = re.sub(r"^(ng3|dym)_", "", t)
        for col in T[t]["columns"]:
            if col["name"] in inherited and col["name"] not in c.combined:
                KEYS[(t, col["name"])] = f"{short}_{col['name']}"
    taken: dict[str, set[str]] = {t: {attr_name(col["name"], t) for col in T[t]["columns"]} for t in T}

    def family(t: str) -> set[str]:   # names visible in t: its own, its ancestors', its descendants'
        names = set(taken[t])
        for a in ancestors(classes, t):
            names |= taken[a]
        for d in descendants(classes, t):
            names |= taken[d]
        return names

    def free(t: str, name: str) -> str:
        n, i = name, 2
        while n in family(t):
            n = f"{name}_rel" if i == 2 else f"{name}_rel{i}"
            i += 1
        taken[t].add(n)
        return n

    for t in sorted(T):
        c = classes[t]
        multi = defaultdict(int)
        for f in fks_of[t]:
            multi[f["ref_table"]] += 1
        for f in sorted(fks_of[t], key=lambda f: f["columns"]):
            col, ref = f["columns"][0], f["ref_table"]
            if len(f["columns"]) != 1 or col in c.combined:
                continue
            if c.parent and col == "id":
                continue
            if c.hook_of and col == "id":                       # ADE hook: 1:1 both ways
                fwd = free(t, ref if ref != "cityobject" else "cityobject")
                back = free(ref, t)
                rel = Rel(fwd, ref, col, t, ref, False, back, hook=True)
                c.rels.append(rel)
                classes[ref].rels.append(Rel(back, t, col, t, ref, False, fwd, hook=True))
                continue
            fwd = free(t, stem(col))
            self_ref = ref == t
            back = None
            if ref not in HUBS:
                want = BACKREF_NAMES.get((t, col))
                if not want:
                    want = (f"{stem(col)}_members" if stem(col).endswith("root") else f"{stem(col)}_children") if self_ref else plural(t)
                    if multi[ref] > 1 and not self_ref:
                        want = f"{plural(t)}_by_{stem(col)}"
                back = free(ref, want)
            c.rels.append(Rel(fwd, ref, col, t, ref, False, back, self_ref=self_ref))
            if back:
                classes[ref].rels.append(Rel(back, t, col, t, ref, True, fwd, self_ref=self_ref))
    return classes


def ancestors(classes: dict[str, Cls], t: str) -> list[str]:
    out = []
    while classes[t].parent:
        t = classes[t].parent
        out.append(t)
    return out


def descendants(classes: dict[str, Cls], t: str) -> list[str]:
    out = [c.table for c in classes.values() if c.parent == t]
    for d in list(out):
        out += descendants(classes, d)
    return out


def ordered(classes: dict[str, Cls]) -> list[Cls]:
    done, out = set(), []

    def visit(t: str) -> None:
        if t in done:
            return
        if classes[t].parent:
            visit(classes[t].parent)
        done.add(t)
        out.append(classes[t])

    for t in sorted(classes):
        visit(t)
    return out


def default_class(c: Cls) -> str | None:
    if c.table == "cityobject":      # abstract; custom classes stored there must be named explicitly
        return None
    concrete = [o for o in c.classes if not o["classname"].startswith(("_", "Abstract"))]
    if len(concrete) == 1:
        return concrete[0]["classname"]
    top = [o for o in concrete if o["is_toplevel"]]
    return top[0]["classname"] if len(top) == 1 else None


# ------------------------------------------------------------------------------------------------ writers
HEADER = '"""GENERATED by tools/generate.py from snapshot/citydb_v4.json ({version}, SRID {srid}). Do not edit."""\n'


def write_models(snap: dict, classes: dict[str, Cls]) -> str:
    T = snap["tables"]
    fk_by = {(f["table"], f["columns"][0]): f for f in snap["fks"] if len(f["columns"]) == 1}
    poly = sorted({"cityobject"} | {t for t in classes if "cityobject" in ancestors(classes, t)})
    L = [HEADER.format(version=snap["citydb_version"], srid=snap["srid"]), "# ruff: noqa: E501",
         "from __future__ import annotations", "",
         "from datetime import date, datetime, time", "from typing import Any", "",
         "from geoalchemy2 import Geometry, Raster, WKBElement",
         "from sqlalchemy import (BigInteger, Column, Date, DateTime, Double, ForeignKey, Integer, LargeBinary, "
         "Sequence, String, Table, Text, Time, UniqueConstraint, case, func, literal, select, text)",
         "from sqlalchemy.orm import Mapped, column_property, relationship",
         "from sqlalchemy.types import NullType", "",
         "from citydb_orm.models.base import Base, FloatNumeric, IntNumeric, NumericFlag", "",
         "metadata = Base.metadata", "",
         "# ---------------------------------------------------------------------------- tables"]
    for t in sorted(T):
        info = T[t]
        L.append(f't_{t} = Table(\n    "{t}", metadata,')
        if info["comment"]:
            pass
        for col in info["columns"]:
            ct = col_type(col["type"], col["name"])
            args = [f'"{col["name"]}"', ct.sa]
            f = fk_by.get((t, col["name"]))
            if f:
                od = ON_DELETE.get(f["on_delete"])
                args.append(f'ForeignKey("{f["ref_table"]}.{f["ref_columns"][0]}", name="{f["name"]}"'
                            + (f', ondelete="{od}"' if od else "") + ")")
            d = col["default"] or ""
            m = re.match(r"nextval\('(?:\w+\.)?(\w+)'::regclass\)", d)
            if m:
                args.append(f'Sequence("{m.group(1)}", metadata=metadata)')
            if col["name"] in info["pk"]:
                args.append("primary_key=True")
                if len(info["pk"]) == 1 and not m and col_type(col["type"], "").py == "int":
                    args.append("autoincrement=False")
            elif col["notnull"]:
                args.append("nullable=False")
            if d and not m:
                args.append(f"server_default=text({d!r})")
            if attr_name(col["name"], t) != col["name"]:
                args.append(f'key="{attr_name(col["name"], t)}"')
            if col["comment"]:
                args.append(f"comment={col['comment']!r}")
            L.append(f"    Column({', '.join(args)}),")
        for u in info["unique"]:
            L.append(f"    UniqueConstraint({', '.join(repr(c) for c in u)}),")
        if info["comment"]:
            L.append(f"    comment={info['comment']!r},")
        L.append(")")
    L += ["", "# ---------------------------------------------------------------------------- discriminator",
          "POLYMORPHIC_TABLES = frozenset({" + ", ".join(f'"{t}"' for t in poly) + "})",
          '"""Tables of CityObject subclasses; a row\'s class is objectclass.tablename of its objectclass_id."""',
          "_class_table = select(func.coalesce(t_objectclass.c.tablename, \"cityobject\")).where(",
          "    t_objectclass.c.id == t_cityobject.c.objectclass_id).correlate(t_cityobject).scalar_subquery()",
          "DISCRIMINATOR = case((_class_table.in_(POLYMORPHIC_TABLES), _class_table), else_=literal(\"cityobject\"))",
          "", "", "# ---------------------------------------------------------------------------- classes"]
    for c in ordered(classes):
        base = classes[c.parent].name if c.parent else "Base"
        L += ["", f"class {c.name}({base}):"]
        doc = [f"Table {c.table}."]
        if c.classes:
            doc.append("Classes: " + ", ".join(o["classname"] for o in c.classes) + ".")
        if c.hook_of:
            doc.append(f"ADE hook: extra columns of {classes[c.hook_of].name}, reached as "
                       f"`{classes[c.hook_of].name}.{[r.name for r in classes[c.hook_of].rels if r.hook and r.many_table == c.table][0]}`.")
        L.append(f'    """{" ".join(doc)}"""')
        L.append("")
        L.append(f"    __table__ = t_{c.table}")
        dc = default_class(c)
        if c.table == "cityobject":
            L.append('    __mapper_args__ = {"polymorphic_on": DISCRIMINATOR, "polymorphic_identity": "cityobject"}')
        elif c.parent:
            L.append(f'    __mapper_args__ = {{"polymorphic_identity": "{c.table}", '
                     f'"inherit_condition": t_{c.table}.c.id == t_{c.parent}.c.id}}')
        if c.classes:
            L.append(f"    __citydb_classes__ = ({', '.join(repr(o['classname']) for o in c.classes)},)")
            L.append(f"    __citydb_default_class__ = {dc!r}")
        for col in T[c.table]["columns"]:
            ct = col_type(col["type"], col["name"])
            a = attr_name(col["name"], c.table)
            opt = "" if (col["notnull"] or col["name"] in T[c.table]["pk"]) else " | None"
            if col["name"] == "objectclass_id" and "objectclass_id" in c.combined:
                cols = [f"t_{c.table}.c.objectclass_id"] + [
                    f"t_{anc}.c.objectclass_id" for anc in ancestors(classes, c.table)
                    if "objectclass_id" in {x["name"] for x in T[anc]["columns"]}]
                L.append(f"    objectclass_id: Mapped[int{opt}] = column_property({', '.join(cols)})")
            else:
                L.append(f"    {a}: Mapped[{ct.py}{opt}]")
        for r in c.rels:
            L.append("    " + rel_code(r, classes))
    names = sorted([c.name for c in classes.values()] + [f"t_{t}" for t in T])
    L += ["", "", "__all__ = [" + ", ".join(f'"{n}"' for n in names + ["DISCRIMINATOR", "POLYMORPHIC_TABLES",
                                                                         "TABLE_CLASSES"]) + "]"]
    L += ["", "", "TABLE_CLASSES: dict[str, type[Base]] = {"]
    L += [f'    "{c.table}": {c.name},' for c in ordered(classes)]
    L += ["}", ""]
    return "\n".join(L)


def rel_code(r: Rel, classes: dict[str, Cls]) -> str:
    many, one = r.many_table, r.one_table
    join = f"t_{many}.c.{attr_name(r.col, many)} == t_{one}.c.id"
    fk = f"[t_{many}.c.{attr_name(r.col, many)}]"
    target = classes[r.target].name
    kw = [f'"{target}"', f"primaryjoin=lambda: {join}", f"foreign_keys=lambda: {fk}"]
    if r.self_ref:
        kw.append(f"remote_side=lambda: [t_{one}.c.id]" if not r.collection else f"remote_side=lambda: {fk}")
    if r.back:
        kw.append(f'back_populates="{r.back}"')
    if r.hook:
        owner_side = r.target == many    # this relationship lives on the hook's base class
        if owner_side:
            kw += ["uselist=False", 'cascade="all, delete-orphan"']
            return f'{r.name}: Mapped[{target} | None] = relationship({", ".join(kw)})'
        return f'{r.name}: Mapped[{target}] = relationship({", ".join(kw)})'
    if r.collection:
        return f'{r.name}: Mapped[list[{target}]] = relationship({", ".join(kw)})'
    return f'{r.name}: Mapped[{target} | None] = relationship({", ".join(kw)})'


def write_schemas(snap: dict, classes: dict[str, Cls]) -> str:
    T = snap["tables"]
    L = [HEADER.format(version=snap["citydb_version"], srid=snap["srid"]), "# ruff: noqa: E501",
         "from __future__ import annotations", "",
         "from datetime import date, datetime, time", "from typing import Annotated, Any", "",
         "from pydantic import Field", "",
         "from citydb_orm.schemas.base import CityDBCreate, CityDBRead",
         "from citydb_orm.schemas.geometry import Geometry", ""]
    seq_id = {t for t in T if any(c["name"] == "id" and (c["default"] or "").startswith("nextval")
                                  for c in T[t]["columns"])}
    for c in ordered(classes):
        own = [col for col in T[c.table]["columns"] if col["name"] not in c.combined]
        for kind in ("Read", "Create"):
            base = f"{classes[c.parent].name}{kind}" if c.parent else f"CityDB{kind}"
            L += ["", f"class {c.name}{kind}({base}):", f'    """{kind} schema of table {c.table}."""', ""]
            n = 0
            for col in own:
                name = col["name"]
                if kind == "Create" and name == "id" and (c.table in seq_id or c.hook_of):
                    continue
                ct = col_type(col["type"], name)
                typ = ct.pyd or ct.py
                a = attr_name(name, c.table)
                required = col["notnull"] and not (col["default"] or "")
                if kind == "Create" and name == "objectclass_id":
                    required = False      # filled from __citydb_default_class__ at flush
                if required:
                    L.append(f"    {a}: {typ}")
                else:
                    L.append(f"    {a}: {typ} | None = None")
                n += 1
            if not n:
                L.append("    pass")
    names = sorted(f"{c.name}{k}" for c in classes.values() for k in ("Read", "Create"))
    L += ["", "", "__all__ = [" + ", ".join(f'"{n}"' for n in names + ["SCHEMAS"]) + "]"]
    L += ["", "", "SCHEMAS: dict[str, tuple[type[CityDBRead], type[CityDBCreate]]] = {"]
    L += [f'    "{c.table}": ({c.name}Read, {c.name}Create),' for c in ordered(classes)]
    L += ["}", ""]
    return "\n".join(L)


def main() -> None:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else PKG / "snapshot" / "citydb_v4.json"
    snap = json.loads(src.read_text())
    classes = build(snap)
    out_m = PKG / "models" / "_generated.py"
    out_s = PKG / "schemas" / "_generated.py"
    out_m.write_text(write_models(snap, classes))
    out_s.write_text(write_schemas(snap, classes))
    subprocess.run([sys.executable, "-m", "ruff", "format", "-q", str(out_m), str(out_s)], check=False)
    kinds = defaultdict(int)
    for c in classes.values():
        kinds["subclass" if c.parent else "hook" if c.hook_of else "plain"] += 1
    print(f"{len(classes)} classes {dict(kinds)}, {sum(len(c.rels) for c in classes.values())} relationships")


if __name__ == "__main__":
    main()
