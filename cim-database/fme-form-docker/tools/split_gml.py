"""Stream-split a CityGML file into chunk files by cityObjectMember position.

Usage: python -I split_gml.py <src.gml> <outdir> <spec> [<spec> ...]
spec = NAME:LIB:START-END   (LIB = 'lib' to include non-Building members such as the
                             LayeredConstructionLibrary, '' to leave them out; START-END are
                             0-based Building positions, END inclusive; END may be 'max')
Each output keeps the source root element and its namespace declarations.
"""
import sys
from pathlib import Path

from lxml import etree

src, outdir = sys.argv[1], Path(sys.argv[2])
outdir.mkdir(parents=True, exist_ok=True)
CORE = "http://www.opengis.net/citygml/2.0"
BLDG = "{http://www.opengis.net/citygml/building/2.0}Building"
GMLID = "{http://www.opengis.net/gml}id"

specs = []
for s in sys.argv[3:]:
    name, lib, rng = s.split(":")
    a, b = rng.split("-")
    specs.append(dict(name=name, lib=lib == "lib", start=int(a), end=10**9 if b == "max" else int(b), n=0, ids=[]))
last_needed = max(s["end"] for s in specs)

ctx = etree.iterparse(src, events=("start", "end"), huge_tree=True)
root = None
files = {}
bpos = -1
for ev, el in ctx:
    if ev == "start":
        if root is None:
            root = el
            nsdecl = " ".join(f'xmlns:{p}="{u}"' if p else f'xmlns="{u}"' for p, u in el.nsmap.items())
            for s in specs:
                f = open(outdir / f"{s['name']}.gml", "wb")
                f.write(b'<?xml version="1.0" encoding="utf-8"?>\n')
                f.write(f"<core:CityModel {nsdecl}>".encode())
                files[s["name"]] = f
        continue
    if el.tag != f"{{{CORE}}}cityObjectMember":
        continue
    child = next((c for c in el if isinstance(c.tag, str)), None)
    is_bldg = child is not None and child.tag == BLDG
    if is_bldg:
        bpos += 1
    data = None
    for s in specs:
        take = (s["start"] <= bpos <= s["end"]) if is_bldg else s["lib"]
        if take:
            data = data or etree.tostring(el)
            files[s["name"]].write(data)
            s["n"] += 1
            if is_bldg:
                s["ids"].append(child.get(GMLID))
    el.clear()
    while el.getprevious() is not None:
        del root[0]
    if is_bldg and bpos >= last_needed:
        break
for s in specs:
    f = files[s["name"]]
    f.write(b"</core:CityModel>\n")
    f.close()
    (outdir / f"{s['name']}_building_ids.txt").write_text("\n".join(s["ids"]) + "\n")
    print(s["name"], "members", s["n"], "buildings", len(s["ids"]))
