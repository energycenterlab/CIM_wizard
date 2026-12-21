"""Keep the 1.0 object class ids after a Transform (run it after every Transform, before Register).

ADE Manager numbers the classes in its own graph order, so a class added in 1.1 (GeometryEstimate) would push
the 1.0 classes up by one. Object class ids are stored in every cityobject row of a registered database, so a
compatible version must keep them. Registration reads them from schema-mapping/schema-mapping.xml; the generated
CREATE/DROP SQL does not contain them.

    python3 tools/pin_class_ids.py            (from the package folder)
"""
import re
import sys
from pathlib import Path

PINNED = {  # type id in the mapping -> object class id
    "syn_ObjectOriginType": 14000,
    "syn_AttributeEstimateType": 14001,
    "syn_SynthesisMethodType": 14002,
    "syn_SynthesisType": 14003,
    "syn_SynthesisStepType": 14004,
    "syn_MethodParameterType": 14005,
    "syn_GeometryEstimateType": 14006,   # 1.1
}

path = Path(__file__).resolve().parents[1] / "schema-mapping" / "schema-mapping.xml"
text = path.read_text()
found = {}
for type_id, class_id in PINNED.items():
    pattern = re.compile(rf'(id="{type_id}"[^>]*?objectClassId=")(\d+)(")')
    text, n = pattern.subn(lambda m: f"{m.group(1)}{class_id}{m.group(3)}", text)
    found[type_id] = n
if any(n != 1 for n in found.values()):
    sys.exit(f"unexpected mapping, nothing written: {found}")
ids = re.findall(r'objectClassId="(\d+)"', text)
if sorted(map(int, ids)) != sorted(PINNED.values()):
    sys.exit(f"mapping has other object classes: {ids}")
path.write_text(text)
print("pinned:", ", ".join(f"{k.removeprefix('syn_').removesuffix('Type')} {v}" for k, v in PINNED.items()))
