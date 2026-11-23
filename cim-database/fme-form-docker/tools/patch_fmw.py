"""Make a Torino/65432 copy of the Energy ADE 3.0 FME workspace. The original is not modified.

Usage: python -I patch_fmw.py <src.fmw> <dst.fmw> <new_named_connection>
Changes:
 1. version gate Tester_3: minor_revision >= 1  ->  >= 0   (accept 3DCityDB 4.4.0)
 2. EPSG:28992 -> EPSG:32632 everywhere (reader, SQLExecutors, FeatureWriters)
 3. named DB connections 'citydb4e3c2' and 'Shared 3DCityDB connection' -> <new_named_connection>
 4. final envelope step: only cityobjects without an envelope (the ones this run created),
    instead of env_building(id,1) over every building (which rewrites ~3.9 M envelopes on 65432)
 6. cut the broken existing-opening branch
 7. wrap single top-level geometries before the _geometry_name Deaggregators (see comment at step 7)
"""
import re
import sys
from pathlib import Path

src, dst, conn = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
assert re.fullmatch(r"[A-Za-z0-9_]+", conn), "use a connection name without spaces"
text = src.read_text(encoding="utf-8")
report = {}


def sub(label, old, new, expect=None, regex=False):
    global text
    n = len(re.findall(old, text)) if regex else text.count(old)
    if expect is not None and n != expect:
        raise SystemExit(f"{label}: expected {expect} matches, found {n}")
    text = re.sub(old, new, text) if regex else text.replace(old, new)
    report[label] = n


# 1. version gate (Workbench GUI copy + mapping-file factory)
sub("gate/gui", "minor_revision&lt;closeparen&gt; &gt;= 1\"", "minor_revision&lt;closeparen&gt; &gt;= 0\"", 1)
sub("gate/factory", "minor_revision<closeparen>,Tester_3)\" >= 1 ENCODED", "minor_revision<closeparen>,Tester_3)\" >= 0 ENCODED", 1)
# 2. CRS
sub("crs", "EPSG:28992", "EPSG:32632")
# 3. connections (all encodings seen in the file)
sub("conn/citydb4e3c2", "citydb4e3c2", conn)
for enc in ("Shared<space>3DCityDB<space>connection", "Shared&lt;space&gt;3DCityDB&lt;space&gt;connection",
            "Shared 3DCityDB connection", "Shared<lt>space<gt>3DCityDB<lt>space<gt>connection",
            "Shared&lt;lt&gt;space&lt;gt&gt;3DCityDB&lt;lt&gt;space&lt;gt&gt;connection"):
    sub(f"conn/{enc[:24]}", enc, conn)
# 4. envelope step: three encodings of the same statement
ENV_ALL = [
    ("env/plain", "SELECT $(citydb_schema$encode).env_building(id, 1) FROM $(citydb_schema$encode).building;",
     "SELECT $(citydb_schema$encode).env_cityobject(id, 1) FROM $(citydb_schema$encode).cityobject WHERE envelope IS NULL;"),
    ("env/fme", "SELECT<space>$(citydb_schema$encode).env_building<openparen>id<comma><space>1<closeparen><space>FROM<space>$(citydb_schema$encode).building<semicolon>",
     "SELECT<space>$(citydb_schema$encode).env_cityobject<openparen>id<comma><space>1<closeparen><space>FROM<space>$(citydb_schema$encode).cityobject<space>WHERE<space>envelope<space>IS<space>NULL<semicolon>"),
    ("env/gui", "SELECT&lt;space&gt;$(citydb_schema).env_building&lt;openparen&gt;id&lt;comma&gt;&lt;space&gt;1&lt;closeparen&gt;&lt;space&gt;FROM&lt;space&gt;$(citydb_schema).building&lt;semicolon&gt;",
     "SELECT&lt;space&gt;$(citydb_schema).env_cityobject&lt;openparen&gt;id&lt;comma&gt;&lt;space&gt;1&lt;closeparen&gt;&lt;space&gt;FROM&lt;space&gt;$(citydb_schema).cityobject&lt;space&gt;WHERE&lt;space&gt;envelope&lt;space&gt;IS&lt;space&gt;NULL&lt;semicolon&gt;"),
]
for label, old, new in ENV_ALL:
    sub(label, old, new)
# 6. Existing-opening branch (-> FeatureWriter_55, ng3_opening) is broken in the original: AttributeKeeper_52
#    drops co_id, then AttributeRenamer_99 renames the missing co_id onto id with RENAME_SET_DEFAULT, so every
#    row reaches ng3_opening with id NULL and the translation fails. Alderaan never hit it (its openings were
#    new objects, written via FeatureWriter_68/65). The Torino GML has 0 opening ADE properties (scan), so
#    this branch is cut by feeding GeometryRemover_5 from a feature type nobody produces.
sub("cut/existing_opening_branch",
    r"(FACTORY_NAME \{ GeometryRemover_5 \}\s+INPUT\s+FEATURE_TYPE )Junction_123_Output_0_pd7WAqYA9AA=",
    r"\1__torino_cut_existing_opening_branch__", 1, regex=True)
# 7. Geometry of features with a single geometry property (found in the 2026-11-20 server trial: 0 geometry written).
#    The 8 Deaggregators that set _geometry_name are non-recursive and are followed by AttributeFilters that keep
#    only CityGML property names (lod2Solid, lod2MultiSurface, referencePoint, ...). That only works when the reader
#    hands over a generic FMEAggregate, which happens when a feature has >= 2 geometry properties (Alderaan: every
#    ThermalZone has lod1Solid + lod2Solid, every thermal boundary a referencePoint + lod2MultiSurface). Torino zones
#    have only lod2Solid and boundaries only lod2MultiSurface, so the Solid passes through unnamed and the MultiSurface
#    is split into unnamed faces; both are dropped. Fix: an inline PythonCaller in front of each such Deaggregator
#    wraps a lone top-level geometry in a one-part FMEAggregate (no-op for generic aggregates, i.e. Alderaan input).
WRAP_PY = ("import fmeobjects\n"
           "def processFeature(feature):\n"
           "    g = feature.getGeometry()\n"
           "    if g is None or type(g) is fmeobjects.FMEAggregate or isinstance(g, fmeobjects.FMENull):\n"
           "        return\n"
           "    a = fmeobjects.FMEAggregate()\n"
           "    a.appendPart(g)\n"
           "    feature.setGeometry(a)\n")
WRAP_ENC = WRAP_PY.replace(" ", "<space>").replace("\n", "<lf>").replace("(", "<openparen>").replace(")", "<closeparen>")
lines = text.split("\n")
wrapped = []
for i, line in enumerate(lines):
    m = re.match(r"FACTORY_DEF \{\*\} DeaggregateFactory\s+FACTORY_NAME \{ (\w+) \}\s+INPUT  FEATURE_TYPE (\S+)\s", line)
    if not (m and "GEOMETRY_NAME_FIELD { _geometry_name }" in line and "RECURSIVE { No }" in line):
        continue
    name, ft = m.group(1), m.group(2)
    new_ft = f"__torino_wrapped_{name}__"
    lines[i] = line.replace(f"INPUT  FEATURE_TYPE {ft} ", f"INPUT  FEATURE_TYPE {new_ft} ", 1)
    lines[i] = (f"FACTORY_DEF * PythonFactory    FACTORY_NAME {{ TorinoWrapGeometry_{name} }}    INPUT  FEATURE_TYPE {ft}"
                f"    SYMBOL_NAME processFeature    PYTHON_NAMESPACE FMEOBJECTS    SOURCE_CODE {WRAP_ENC}"
                f"    OUTPUT PYOUTPUT FEATURE_TYPE {new_ft}\n" + lines[i])
    wrapped.append(name)
if len(wrapped) != 8:
    raise SystemExit(f"wrap/deaggregators: expected 8, found {len(wrapped)}: {wrapped}")
text = "\n".join(lines)
report["wrap/deaggregators"] = len(wrapped)
if "--no-delete" in sys.argv[4:]:
    # 5. (chunk runs after the first) skip the up-front "delete all ADE data" SQL of AttributeCreator_38
    sub("nodelete/gui", r"--&lt;space&gt;Data&lt;space&gt;types.*?SELECT&lt;space&gt;1&lt;space&gt;AS&lt;space&gt;id&lt;semicolon&gt;&lt;space&gt;",
        "SELECT&lt;space&gt;1&lt;space&gt;AS&lt;space&gt;id&lt;semicolon&gt;", 1, regex=True)
    sub("nodelete/factory", r"--<space>Data<space>types.*?SELECT<space>1<space>AS<space>id<semicolon><space>",
        "SELECT<space>1<space>AS<space>id<semicolon>", 1, regex=True)
dst.write_text(text, encoding="utf-8")
left = {k: text.count(k) for k in ("28992", "citydb4e3c2", "env_building(id, 1)", "env_building<openparen>id")}
print("replacements:", report)
print("left over:", left)
