"""ER diagram of the live 3DCityDB 4.4 schema with Energy ADE 3.0 and Dynamizer ADE 1.0, for DesignER.

    python cim-database/er-diagram/extract_schema.py cim-database/er-diagram/schema.json   # refresh from the DB
    python cim-database/er-diagram/build_er.py
    python cim-database/er-diagram/render_pdf.py

build_er.py reads schema.json (tables, columns, keys, foreign keys and object classes of the citydb schema)
and writes, next to this file:
- 3dcitydb_energyade_dynamizer.er   DesignER project (https://designer.polito.it, "Open project")
- layout.json                       the same model with positions and modules, for render_pdf.py

How the relational schema maps onto the ER model, and the layout, are described in README.md.
"""

from __future__ import annotations

import json
import os
import math
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = os.environ.get("ER_NAME", "3dcitydb_energyade_dynamizer")
LAYOUT = "layout.json" if NAME == "3dcitydb_energyade_dynamizer" else f"{NAME}.layout.json"

# ---------------------------------------------------------------- modules (layout groups, PDF colours)
MODULES = [  # key, title, tables (prefix "re:" = regex)
    ("core", "Core: city objects", ["cityobject", "cityobject_genericattrib", "external_reference", "citymodel",
                                    "cityobject_member", "cityobjectgroup", "group_to_cityobject", "generalization",
                                    "address", "generic_cityobject", "cityobject_attribute", "cityobject_relation"]),
    ("geom", "Geometry and appearance", ["surface_geometry", "implicit_geometry", "grid_coverage", "appearance",
                                         "surface_data", "tex_image", "textureparam", "appear_to_surface_data", "geometry"]),
    ("meta", "Metadata and ADE registry", ["objectclass", "ade", "schema", "schema_referencing", "schema_to_objectclass",
                                           "aggregation_info", "database_srs", "index_table"]),
    ("building", "Building", ["building", "building_installation", "building_furniture", "room", "thematic_surface",
                              "opening", "opening_to_them_surface", "address_to_building"]),
    ("bridge", "Bridge", ["re:^bridge", "address_to_bridge"]),
    ("tunnel", "Tunnel", ["re:^tunnel"]),
    ("relief", "Relief", ["re:relief"]),
    ("thematic", "Land use, vegetation, water, transport, furniture",
     ["land_use", "city_furniture", "solitary_vegetat_object", "plant_cover", "waterbody", "waterboundary_surface",
      "waterbod_to_waterbnd_srf", "transportation_complex", "traffic_area", "transportation", "vegetation"]),
    ("energy", "Energy ADE 3.0 (ng3)", ["re:^ng3_"]),
    ("dynamizer", "Dynamizer ADE 1.0 (dym)", ["re:^dym_"]),
    ("synthesizer", "Synthesizer ADE 1.1 (syn)", ["re:^syn_"]),
]


def module_of(table: str) -> str:
    for key, _, tables in MODULES:
        for t in tables:
            if (t.startswith("re:") and re.search(t[3:], table)) or t == table:
                return key
    raise KeyError(f"table {table} has no module")


# ---------------------------------------------------------------- DesignER geometry (from the app's drawing code)
ENTITY_H = 100
ATTR_STEP = 24          # vertical distance between attributes in a column


def text_w(s: str, size: float) -> float:
    """Approximate width of s in the app's font (Commissioner)."""
    em = sum(0.66 if c.isupper() or c.isdigit() else 0.53 if c.islower() else 0.52 if c == "_" else 0.4 for c in s)
    return em * size


def entity_w(name: str) -> float:
    return max(180.0, text_w(name, 21) + 100)


def diamond_wh(name: str) -> tuple[float, float]:
    size = 16 if len(name) > 10 else 17
    n = 0.694 * 0.9365 ** (max(3, len(name)) / 3)
    a = max(120.0, text_w(name, size) + 20)
    return 28 / n + a, n * a + 28


# ---------------------------------------------------------------- ER model
@dataclass
class Attr:
    name: str
    card: str = "1_1"          # 1_1 mandatory, 0_1 optional (nullable column)
    ident: bool = False        # part of the internal identifier (primary key)
    ext: bool = False          # part of an external identifier
    column: dict | None = None
    x: float = 0.0             # offset from the parent's centre, as DesignER stores it
    y: float = 0.0


@dataclass
class Entity:
    name: str
    table: str
    module: str
    kind: str                  # entity | subclass | hook | isa
    attrs: list[Attr] = field(default_factory=list)
    x: float = 0.0
    y: float = 0.0


@dataclass
class Part:
    entity: str
    card: str
    ext: bool = False
    role: str = ""


@dataclass
class Rel:
    name: str
    module: str
    kind: str                  # fk | assoc | isa | hook | weak
    parts: list[Part]
    attrs: list[Attr] = field(default_factory=list)
    source: str = ""           # table.column(s) the relationship comes from
    x: float = 0.0
    y: float = 0.0


def stem(col: str) -> str:
    return col[:-3] if col.endswith("_id") else col


def build_model(schema: dict):
    T = schema["tables"]
    fks_of = defaultdict(list)
    for f in schema["fks"]:
        fks_of[f["table"]].append(f)
    has_class = {o["tablename"] for o in schema["objectclass"] if o["tablename"]}

    assoc = {t for t, info in T.items()
             if len(info["pk"]) > 1 and set(info["pk"]) <= {c for f in fks_of[t] for c in f["columns"]}}
    pk_fk = {}                                   # table -> FK whose columns are the whole primary key
    for t, info in T.items():
        for f in fks_of[t]:
            if f["columns"] == info["pk"] and t not in assoc:
                pk_fk[t] = f

    entities: dict[str, Entity] = {}
    rels: list[Rel] = []
    gen_children: list[str] = []
    for t in sorted(T):
        if t in assoc:
            continue
        kind = "entity"
        if t in pk_fk:
            parent = pk_fk[t]["ref_table"]
            if t not in has_class:
                kind = "hook"                    # ADE hook table: extra columns for an existing class
            elif parent == "cityobject":
                kind = "subclass"
            else:
                kind = "isa"                     # second-level subclass (DesignER allows one generalization level)
        entities[t] = Entity(t.upper(), t, module_of(t), kind)

    for t, e in entities.items():
        info = T[t]
        fk_cols = {c for f in fks_of[t] for c in f["columns"]}
        for c in info["columns"]:
            if c["name"] in fk_cols:
                continue
            in_pk = c["name"] in info["pk"]
            weak = in_pk and len(info["pk"]) > 1 and bool(set(info["pk"]) & fk_cols)
            e.attrs.append(Attr(c["name"], "1_1" if (c["notnull"] or in_pk) else "0_1",
                                ident=in_pk and not weak, ext=weak, column=c))

    for t, e in entities.items():
        info = T[t]
        for f in fks_of[t]:
            ref = f["ref_table"]
            if t in pk_fk and f is pk_fk[t]:
                if e.kind == "subclass":
                    gen_children.append(e.name)
                elif e.kind in ("hook", "isa"):
                    verb = "EXTENDS" if e.kind == "hook" else "IS_A"
                    rels.append(Rel(f"{e.name}_{verb}", e.module, e.kind,
                                    [Part(e.name, "1_1", ext=True), Part(ref.upper(), "0_1")],
                                    source=f"{t}.{f['columns'][0]}"))
                continue
            cols = f["columns"]
            notnull = all(next(c for c in info["columns"] if c["name"] == col)["notnull"] for col in cols)
            unique = cols in info["unique"] or cols == info["pk"]
            weak = bool(set(cols) & set(info["pk"]))          # FK inside a composite primary key
            st = "_".join(stem(c) for c in cols)
            ref_card = "0_1" if unique else "0_N"
            if ref == t:                                        # recursive: DesignER needs roles
                child_role = "child" if "parent" in st else "member" if "root" in st else "source"
                parts = [Part(e.name, "1_1" if notnull else "0_1", role=child_role), Part(e.name, ref_card, role=st)]
            else:
                parts = [Part(e.name, "1_1" if (notnull or weak) else "0_1", ext=weak), Part(ref.upper(), ref_card)]
            rels.append(Rel(f"{e.name}_{st.upper()}", e.module, "weak" if weak else "fk", parts,
                            source=f"{t}.{','.join(cols)}"))

    for t in sorted(assoc):
        info = T[t]
        fks = fks_of[t]
        fk_cols = {c for f in fks for c in f["columns"]}
        recursive = len({f["ref_table"] for f in fks}) < len(fks)
        parts = [Part(f["ref_table"].upper(), "0_N", role=stem(f["columns"][0]) if recursive else "") for f in fks]
        attrs = [Attr(c["name"], "1_1" if c["notnull"] else "0_1", column=c) for c in info["columns"] if c["name"] not in fk_cols]
        rels.append(Rel(t.upper(), module_of(t), "assoc", parts, attrs, source=t))

    names = [e.name for e in entities.values()] + [r.name for r in rels]
    dup = {n for n in names if names.count(n) > 1}
    assert not dup, f"name clash: {dup}"
    assert all(re.fullmatch(r"[A-Z_][A-Z0-9_]*", n) for n in names)
    generalization = {"parent": "CITYOBJECT", "type": "t_e", "children": sorted(gen_children)}
    return entities, rels, generalization


# ---------------------------------------------------------------- attribute fans
def _label_w(a: Attr) -> float:
    return text_w(a.name, 16) + (40 if a.card != "1_1" and not a.ident else 0)


def place_attrs(attrs: list[Attr], w: float, h: float) -> tuple[float, float]:
    """Attributes as lollipops around their parent, as offsets from its centre (what DesignER stores).

    DesignER puts each label on the side of the parent given by the parent's diagonals (slope h/w): left/right
    of the circle, or centred above/below it. So: two columns left and right (labels pointing outwards); when
    they would have to move far out to stay inside the left/right wedge, the rest goes to one row above and one
    row below the parent (labels centred). Returns the footprint (width, height) for the layout."""
    if not attrs:
        return w, h
    k = h / w
    n = len(attrs)
    dx0 = w / 2 + 90
    cap = max(1, int(2 * (k * dx0 - 12) / ATTR_STEP) + 1)          # per side column at dx0
    rows = {"top": [], "bottom": []}
    if n <= 2 * cap:
        cols = [attrs[: math.ceil(n / 2)], attrs[math.ceil(n / 2):]]
    else:
        cols = [attrs[:cap], attrs[cap: 2 * cap]]
        rest = attrs[2 * cap:]
        row_y = h / 2 + 70
        limit = row_y / k - 20                                         # stay inside the top/bottom wedge
        for name in ("top", "bottom"):
            while rest:
                trial = rows[name] + [rest[0]]
                span = sum(_label_w(a) + 16 for a in trial)
                if span / 2 > limit and rows[name]:
                    break
                rows[name] = trial
                rest = rest[1:]
        # whatever is left goes back to the columns, which then move out as far as needed
        for i, a in enumerate(rest):
            cols[i % 2].append(a)
    widest = 0.0
    half_h = h / 2
    for side, col in ((-1, cols[0]), (1, cols[1])):
        m = len(col)
        dy_max = (m - 1) / 2 * ATTR_STEP
        dx = max(w / 2 + 70, dy_max / k + 25)
        for i, a in enumerate(col):
            a.x = side * dx
            a.y = (i - (m - 1) / 2) * ATTR_STEP
            widest = max(widest, dx + 20 + _label_w(a))
        half_h = max(half_h, dy_max + 18)
    for name, sign in (("top", -1), ("bottom", 1)):
        row = rows[name]
        if not row:
            continue
        widths = [_label_w(a) + 16 for a in row]
        x = -sum(widths) / 2
        for a, wd in zip(row, widths):
            a.x = x + wd / 2
            a.y = sign * (h / 2 + 70)
            x += wd
        widest = max(widest, sum(widths) / 2)
        half_h = max(half_h, h / 2 + 70 + 45)
    return 2 * widest + 20, 2 * half_h + 10


# ---------------------------------------------------------------- layout
# Three tiers. DesignER draws the generalization as one comb: a bar 150 px below CITYOBJECT and a vertical line
# from every child up to it. So CITYOBJECT sits on top, the modules hang below it in one row with their
# CityObject subclasses along their top edge, and the hubs most relationships point to (SURFACE_GEOMETRY,
# IMPLICIT_GEOMETRY, OBJECTCLASS) sit in a bottom tier, so their many relationships run straight down.
GROUPS = [  # layout group, tier, title
    ("core_top", "top", "Core: CityObject, generic attributes, external references, city model"),
    ("thematic", "mid", "Land use, vegetation, water, transportation, city furniture"),
    ("relief", "mid", "Relief"),
    ("tunnel", "mid", "Tunnel"),
    ("bridge", "mid", "Bridge"),
    ("building", "mid", "Building"),
    ("core_mid", "mid", "Core: groups, generic city objects, addresses"),
    ("energy", "mid", "Energy ADE 3.0 (ng3)"),
    ("dynamizer", "mid", "Dynamizer ADE 1.0 (dym)"),
    ("synthesizer", "mid", "Synthesizer ADE 1.1 (syn)"),
    ("meta", "bottom", "Metadata and ADE registry"),
    ("geom", "bottom", "Geometry and appearance"),
]
CORE_TOP = {"CITYOBJECT", "CITYOBJECT_GENERICATTRIB", "EXTERNAL_REFERENCE", "CITYMODEL", "CITYOBJECT_ATTRIBUTE"}
HUBS = {"SURFACE_GEOMETRY", "IMPLICIT_GEOMETRY", "OBJECTCLASS", "CITYOBJECT", "GEOMETRY"}
GAP = 450
ROW_H = 4200.0          # target height of the middle row
FILL = 0.45
TOP_GAP = 650           # CITYOBJECT above the middle row (its comb bar is 150 px below it)
BOTTOM_GAP = 1100


def group_of_entity(e: Entity) -> str:
    if e.module == "core":
        return "core_top" if e.name in CORE_TOP else "core_mid"
    return e.module


def force_layout(names, sizes, edges, lines, seed=1, iters=2500, gravity=0.004, band=None, prefer_x=1.0, ymax=None):
    """Small force layout for one module.

    names, sizes: nodes and their footprints (w, h); edges: (i, j, rest, k) springs; lines: (i, axis, value, k),
    a spring from node i to the line axis=value (axis 0 = x, 1 = y), used to pull subclasses to the top edge and
    hub relationships to the bottom edge. Footprints are pushed apart until no two overlap. band: (ymin, ymax)
    every footprint must stay inside (so the module grows sideways); prefer_x > 1 resolves overlaps sideways
    more often than up/down."""
    import numpy as np
    rng = np.random.default_rng(seed)
    n = len(names)
    wh = np.array(sizes, dtype=float)
    spread = math.sqrt(wh.prod(axis=1).sum()) * 0.7
    p = rng.uniform(-spread, spread, (n, 2))
    for i, axis, value, _ in lines:
        p[i, axis] = value
    ei = np.array([e[0] for e in edges], dtype=int)
    ej = np.array([e[1] for e in edges], dtype=int)
    el = np.array([e[2] for e in edges], dtype=float)
    ek = np.array([e[3] for e in edges], dtype=float)
    li = np.array([l[0] for l in lines], dtype=int)
    la = np.array([l[1] for l in lines], dtype=int)
    lv = np.array([l[2] for l in lines], dtype=float)
    lk = np.array([l[3] for l in lines], dtype=float)
    half = wh / 2 + 14                                   # footprint half sizes + margin
    sx = half[:, 0][:, None] + half[:, 0][None, :]
    sy = half[:, 1][:, None] + half[:, 1][None, :]
    eye = np.eye(n, dtype=bool)

    ymax_arr = np.array([ymax.get(nm, np.inf) for nm in names]) if ymax else None

    def clamp(p):
        if ymax_arr is not None:
            p[:, 1] = np.minimum(p[:, 1], ymax_arr)
        if band:
            lo = band[0] + wh[:, 1] / 2
            hi = band[1] - wh[:, 1] / 2
            p[:, 1] = np.clip(p[:, 1], np.minimum(lo, hi), np.maximum(lo, hi))

    def overlap_push(p, strength, pref=prefer_x):
        d = p[None, :, :] - p[:, None, :]                # d[i, j] = p[j] - p[i]
        ox = sx - np.abs(d[..., 0])
        oy = sy - np.abs(d[..., 1])
        hit = (ox > 0) & (oy > 0) & ~eye
        f = np.zeros_like(p)
        if not hit.any():
            return f, 0
        along_x = ox < oy * pref
        sgnx = np.where(d[..., 0] >= 0, 1.0, -1.0)
        sgny = np.where(d[..., 1] >= 0, 1.0, -1.0)
        push_x = np.where(hit & along_x, ox * sgnx, 0.0)
        push_y = np.where(hit & ~along_x, oy * sgny, 0.0)
        f[:, 0] = -push_x.sum(axis=1) * strength
        f[:, 1] = -push_y.sum(axis=1) * strength
        return f, int(hit.sum() // 2)

    for it in range(iters):
        t = 1 - it / iters
        f = np.zeros_like(p)
        if len(ei):
            d = p[ej] - p[ei]
            dist = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-6)
            mag = ek * (dist - el) / dist
            fe = d * mag[:, None]
            np.add.at(f, ei, fe)
            np.add.at(f, ej, -fe)
        if len(li):
            np.add.at(f, (li, la), lk * (lv - p[li, la]))
        f -= gravity * p * np.array([0.6, 1.0])
        fo, _ = overlap_push(p, 0.5 if it > iters * 0.15 else 0.05)
        f += fo
        step = np.clip(f * 0.4, -60 * t - 4, 60 * t + 4)
        p += step
        clamp(p)
    for k in range(4000):                                # final clean-up: no overlaps at all
        fo, hits = overlap_push(p, 0.5, pref=prefer_x * (1 + k / 400))
        if not hits:
            break
        p += np.clip(fo, -40, 40)
        clamp(p)
    return {nm: (float(x), float(y)) for nm, (x, y) in zip(names, p)}


def layout(entities: dict[str, Entity], rels: list[Rel], gen: dict) -> tuple[dict, dict, dict]:
    by_name = {e.name: e for e in entities.values()}
    rel_by = {r.name: r for r in rels}
    foot = {}
    for e in entities.values():
        foot[e.name] = place_attrs(e.attrs, entity_w(e.name), ENTITY_H)
    for r in rels:
        foot[r.name] = place_attrs(r.attrs, *diamond_wh(r.name))
    egroup = {e.name: group_of_entity(e) for e in entities.values()}
    rgroup = {}
    for r in rels:
        own = [egroup[p.entity] for p in r.parts if egroup[p.entity] == r.module or
               (r.module == "core" and egroup[p.entity].startswith("core"))]
        local = [egroup[p.entity] for p in r.parts if p.entity not in HUBS]
        rgroup[r.name] = (own or local or [egroup[r.parts[0].entity]])[0]
    allgroup = {**egroup, **rgroup}
    members = defaultdict(list)
    for n, g in allgroup.items():
        members[g].append(n)
    groups_used = [x for x in GROUPS if members[x[0]]]   # a module with no tables (syn_ before 1.0) is left out
    tier = {g: t for g, t, _ in groups_used}
    mids = [g for g, t, _ in groups_used if t == "mid"]
    order = {g: i for i, g in enumerate(mids)}
    area = {g: sum(foot[n][0] * foot[n][1] for n in members[g]) for g in tier}
    row_h = ROW_H

    # Each module is laid out on its own. Links leaving the module become pulls towards a line: up to the top
    # edge for CityObject subclasses, down to the bottom edge for relationships to the hubs, left/right for the
    # neighbouring modules. Inside the module, springs keep relationships next to their entities.
    local = {}
    for g, t, _ in groups_used:
        mem = members[g]
        idx = {n: i for i, n in enumerate(mem)}
        hh = row_h / 2 if t == "mid" else math.sqrt(area[g] / FILL) * 0.4
        hw = area[g] / FILL / (2 * hh) / 2
        edges, lines = [], []

        def toward(i, other_group, k):
            if t == "mid" and tier[other_group] != "mid":
                lines.append((i, 1, -hh if tier[other_group] == "top" else hh, k))
            elif t == "mid":
                lines.append((i, 0, -hw if order[other_group] < order[g] else hw, k * 0.5))
            else:
                lines.append((i, 1, hh if t == "top" else -hh, k))

        for r in rels:
            if r.name not in idx:
                continue
            for p in r.parts:
                if p.entity in idx:
                    rest = (min(foot[r.name]) + min(foot[p.entity])) / 2
                    edges.append((idx[r.name], idx[p.entity], rest, 0.06))
                else:
                    toward(idx[r.name], egroup[p.entity], 0.04)
        for c in gen["children"]:
            if c in idx and gen["parent"] not in idx:
                lines.append((idx[c], 1, -hh, 0.25))
            elif gen["parent"] in idx and c not in idx:
                lines.append((idx[gen["parent"]], 1, hh, 0.1))
        for r in rels:     # relationships kept in another module pull the entity they point at towards it
            if r.name in idx:
                continue
            for p in r.parts:
                if p.entity in idx:
                    toward(idx[p.entity], rgroup[r.name], 0.005)
        ceiling = None
        if gen["parent"] in idx:       # nothing of the top tier below CITYOBJECT: its comb bar runs there
            co_y = hh - foot[gen["parent"]][1] / 2
            ceiling = {n: co_y - (foot[gen["parent"]][1] + foot[n][1]) / 2 + 40 for n in mem if n != gen["parent"]}
            ceiling = {n: min(v, co_y - 80) for n, v in ceiling.items()}
        pos = force_layout(mem, [foot[n] for n in mem], edges, lines, seed=7 + len(local), ymax=ceiling,
                           band=(-hh, hh) if t == "mid" else (-4 * hh, hh) if t == "top" else None,
                           prefer_x=2.0 if t == "mid" else 1.0)
        xs = [pos[n][0] - foot[n][0] / 2 for n in mem] + [pos[n][0] + foot[n][0] / 2 for n in mem]
        ys = [pos[n][1] - foot[n][1] / 2 for n in mem] + [pos[n][1] + foot[n][1] / 2 for n in mem]
        x0, y0 = min(xs), min(ys)
        local[g] = ({n: (pos[n][0] - x0, pos[n][1] - y0) for n in mem}, (max(xs) - x0, max(ys) - y0))

    # place the modules: the middle row left to right, top-aligned; the top tier with CITYOBJECT straight above
    # the row's centre; the bottom tier centred below the row
    sizes = {g: local[g][1] for g in tier}
    x = 0.0
    origin = {}
    for g in mids:
        origin[g] = (x, 0.0)
        x += sizes[g][0] + GAP
    row_w = x - GAP
    mid_h = max(sizes[g][1] for g in mids)
    cx = row_w / 2
    lx, ly = local["core_top"][0]["CITYOBJECT"]
    origin["core_top"] = (cx - lx, -TOP_GAP - ly)
    bottoms = [g for g, t, _ in groups_used if t == "bottom"]
    bw = sum(sizes[g][0] for g in bottoms) + GAP * (len(bottoms) - 1)
    x = cx - bw / 2
    for g in bottoms:
        origin[g] = (x, mid_h + BOTTOM_GAP)
        x += sizes[g][0] + GAP
    # DesignER opens with the model origin in the middle of the screen: put it just below CITYOBJECT's comb
    shift = cx
    origin = {g: (ox - shift, oy) for g, (ox, oy) in origin.items()}
    boxes = {}
    for g, _, title in groups_used:
        ox, oy = origin[g]
        for n, (lx, ly) in local[g][0].items():
            o = by_name.get(n) or rel_by[n]
            o.x, o.y = round(ox + lx), round(oy + ly)
        boxes[g] = {"title": title, "x0": ox, "y0": oy, "w": sizes[g][0], "h": sizes[g][1]}
    return foot, boxes, allgroup


# ---------------------------------------------------------------- DesignER project file
def card_code(c: str) -> str:
    return c.replace("_", "..").replace("0", "zero").replace("1", "one").replace("N", "many")


def attr_code(a: Attr) -> str:
    flags = (["id"] if a.ident else []) + (["external"] if a.ext else []) + (["optional"] if a.card.startswith("0_") else [])
    return a.name + (f" ({', '.join(flags)})" if flags else "")


def er_code(entities, rels, gen) -> str:
    out = "/* Entities */\n"
    for e in entities.values():
        out += f"entity {e.name}" + (" {\n    " + ",\n    ".join(attr_code(a) for a in e.attrs) + "\n}" if e.attrs else "") + "\n"
    out += "\n/* Relationships */\n"
    for r in rels:
        parts = ",\n    ".join(f"{p.entity}" + (f' "{p.role}"' if p.role else "") + ": " + card_code(p.card)
                               + (" external" if p.ext else "") for p in r.parts)
        out += f"relationship {r.name} (\n    {parts}\n)"
        out += (" {\n    " + ",\n    ".join(attr_code(a) for a in r.attrs) + "\n}" if r.attrs else "") + "\n"
    out += "\n/* Generalizations */\n"
    out += f"{gen['parent']} <= {{\n    " + ",\n    ".join(gen["children"]) + "\n} (total, exclusive)\n"
    return out.strip()


def designer_project(entities, rels, gen) -> dict:
    items, ids = [], {}
    uid = 1

    def new_id():
        nonlocal uid
        uid += 1
        return uid - 1

    def attr_items(attrs, parent_id):
        for a in attrs:
            items.append({"__type": "Attribute", "_id": new_id(), "_name": a.name, "_identifier": a.ident,
                          "_externalIdentifier": a.ext, "_cardinality": "1_1" if a.ident else a.card,
                          "_parentId": parent_id, "_x": round(a.x), "_y": round(a.y)})

    for e in entities.values():
        ids[e.name] = new_id()
        items.append({"__type": "Entity", "_id": ids[e.name], "_name": e.name, "_x": e.x, "_y": e.y, "_mag": False})
        attr_items(e.attrs, ids[e.name])
    for r in rels:
        rid = new_id()
        items.append({"__type": "Relationship", "_id": rid, "_name": r.name, "_x": r.x, "_y": r.y})
        for p in r.parts:
            items.append({"__type": "Participation", "_id": new_id(), "_entityId": ids[p.entity], "_tableId": None,
                          "_relationshipId": rid, "_cardinality": p.card, "_externalIdentifier": p.ext, "_role": p.role})
        attr_items(r.attrs, rid)
    gid = new_id()
    items.append({"__type": "Generalization", "_id": gid, "_type": gen["type"], "_entityId": ids[gen["parent"]]})
    for c in gen["children"]:
        items.append({"__type": "GeneralizationChild", "_id": new_id(), "_entityId": ids[c], "_generalizationId": gid})

    def empty_model():
        return {"uid": 1, "erCode": "", "sqlCode": "", "itemsArray": [], "itemsMap": {}, "sqlLinearCode": ""}

    model = {"uid": uid, "erCode": er_code(entities, rels, gen), "sqlCode": "", "itemsArray": items,
             "itemsMap": {str(i["_id"]): i for i in items}, "sqlLinearCode": ""}
    return {
        "_main": {"step": "erDesign", "restructuringHappened": False, "draftSaved": True, "showMenu": False,
                  "showModal": False, "containerWidth": 500, "containerHeight": 580, "uid": 1},
        "erDesign": {"model": model, "edited": True, "sceneResetToken": None, "selectedItemId": None,
                     "selectedTool": None, "oldRenamingValue": "", "renamingValue": "", "showRenamingInput": False,
                     "showRenamingRoleInput": False, "showCardinalityMenu": False,
                     "showGeneralizationTypeMenu": False, "showExportMenu": False, "showNotes": False},
        "erRestructuring": {"model": empty_model(), "edited": False, "sceneResetToken": None, "selectedItemId": None,
                            "oldRenamingValue": "", "renamingValue": "", "showRenamingInput": False,
                            "showRenamingRoleInput": False, "showMultivalueAttributeMenu": False,
                            "showCompositeAttributeMenu": False, "showGeneralizationMenu": False,
                            "showExportMenu": False},
        "erTranslation": {"model": empty_model(), "edited": False, "sceneResetToken": None, "selectedItemId": None,
                          "oldRenamingValue": "", "renamingValue": "", "showRenamingInput": False,
                          "showOneToManyTypeBRelationshipMenu": False, "showOneToOneTypeBRelationshipMenu": False,
                          "showOneToOneTypeCRelationshipMenu": False, "showExportMenu": False},
        "schemaDesign": {"model": empty_model(), "edited": False, "sceneResetToken": None, "selectedItemId": None,
                         "oldRenamingValue": "", "renamingValue": "", "showRenamingInput": False,
                         "showDataTypeOptions": False, "showReorderingMenu": False, "showExportMenu": False},
        "editorData": None,
        "showNotesDataMenu": False,
    }


def main() -> None:
    schema = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "schema.json").read_text())
    entities, rels, gen = build_model(schema)
    foot, boxes, groups = layout(entities, rels, gen)
    project = designer_project(entities, rels, gen)
    (HERE / f"{NAME}.er").write_text(json.dumps(project, separators=(",", ":")))
    lay = {"modules": [{"key": k, "title": t} for k, t, _ in MODULES if any(e.module == k for e in entities.values())], "groups": boxes,
           "entities": [{"name": e.name, "table": e.table, "module": e.module, "group": groups[e.name], "kind": e.kind,
                         "x": e.x, "y": e.y,
                         "w": entity_w(e.name), "foot": foot[e.name],
                         "attrs": [{"name": a.name, "card": a.card, "ident": a.ident, "ext": a.ext, "x": a.x, "y": a.y,
                                    "type": a.column["type"] if a.column else ""} for a in e.attrs]}
                        for e in entities.values()],
           "relationships": [{"name": r.name, "module": r.module, "group": groups[r.name], "kind": r.kind,
                              "source": r.source, "x": r.x, "y": r.y,
                              "wh": diamond_wh(r.name), "foot": foot[r.name],
                              "parts": [vars(p) for p in r.parts],
                              "attrs": [{"name": a.name, "card": a.card, "ident": a.ident, "ext": a.ext, "x": a.x,
                                         "y": a.y, "type": a.column["type"] if a.column else ""} for a in r.attrs]}
                             for r in rels],
           "generalization": gen, "version": schema.get("version"), "ade": schema.get("ade")}
    (HERE / LAYOUT).write_text(json.dumps(lay, indent=1))
    kinds = defaultdict(int)
    for e in entities.values():
        kinds[e.kind] += 1
    rk = defaultdict(int)
    for r in rels:
        rk[r.kind] += 1
    n_attr = sum(len(e.attrs) for e in entities.values()) + sum(len(r.attrs) for r in rels)
    xs = [o.x for o in list(entities.values()) + rels]
    ys = [o.y for o in list(entities.values()) + rels]
    print(f"{len(entities)} entities {dict(kinds)}, {len(rels)} relationships {dict(rk)}, {n_attr} attributes, "
          f"generalization {gen['parent']} with {len(gen['children'])} children; "
          f"extent {max(xs) - min(xs):.0f} x {max(ys) - min(ys):.0f} px; {len(project['erDesign']['model']['itemsArray'])} items")


if __name__ == "__main__":
    main()
