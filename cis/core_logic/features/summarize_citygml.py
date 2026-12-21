import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pandas as pd

GML_ID = "{http://www.opengis.net/gml}id"
XLINK = "{http://www.w3.org/1999/xlink}href"
COUNT = {"Window", "Door", "ThermalZone", "X3DMaterial", "ImplicitGeometry"}


def summarize_citygml(paths) -> pd.DataFrame:
    """Check and count CityGML files: one row per file.

    Each file is streamed (iterparse, so large files are fine) to confirm it is well-formed XML and
    to count its top-level city objects by type, windows and doors, thermal zones, X3D materials and
    implicit geometries, plus how many gml:ids are duplicated and how many local xlinks or appearance
    targets (#id) point at nothing. Columns: file, MB, objects, object_types, Window, Door, ThermalZone, X3DMaterial,
    ImplicitGeometry, duplicate_ids, dangling_xlinks, ok.
    """
    rows = []
    for path in map(Path, paths):
        row = {"file": path.name, "MB": round(path.stat().st_size / 1e6, 2)}
        top, inner, ids, hrefs = Counter(), Counter(), Counter(), set()
        depth, member_depth = 0, None
        try:
            for event, element in ET.iterparse(path, events=("start", "end")):
                name = element.tag.rsplit("}", 1)[-1]
                if event == "start":
                    depth += 1
                    if name == "cityObjectMember":
                        member_depth = depth
                    elif member_depth is not None and depth == member_depth + 1:
                        top[name] += 1
                    if name in COUNT:
                        inner[name] += 1
                    if element.get(GML_ID):
                        ids[element.get(GML_ID)] += 1
                    href = element.get(XLINK)
                    if href and href.startswith("#"):
                        hrefs.add(href[1:])
                else:
                    if name == "target" and (element.text or "").startswith("#"):
                        hrefs.add(element.text[1:])   # appearance targets must exist too
                    depth -= 1
                    if name == "cityObjectMember":
                        member_depth = None
                    element.clear()
            row.update({
                "objects": sum(top.values()),
                "object_types": ", ".join(f"{k} {v:,}" for k, v in top.most_common()),
                **{k: inner.get(k, 0) for k in sorted(COUNT)},
                "duplicate_ids": sum(1 for v in ids.values() if v > 1),
                "dangling_xlinks": len(hrefs - set(ids)),
            })
            row["ok"] = row["duplicate_ids"] == 0 and row["dangling_xlinks"] == 0
        except ET.ParseError as error:
            row.update({"objects": 0, "object_types": f"XML error: {error}", "ok": False})
        rows.append(row)
    return pd.DataFrame(rows)
