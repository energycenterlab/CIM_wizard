"""Windows-only CityGML for visualisation: every LoD3 window moved outward off its wall.

The source windows lie in their wall's plane, so a viewer that draws walls and
windows together shows z-fighting. This writes a copy holding, per building,
only its wall surfaces' windows (no wall geometry), each shifted `offset` metres
along the wall's outward normal. Building, surface and window gml:ids are kept,
so a click in the viewer still names the real object. For display only; the
database model is not changed.

The outward normal is the Newell normal of the wall's exterior ring
(CityGML rings run counter-clockwise seen from outside).

Expects the layout written by citygml_export.py: one cityObjectMember per line.
Usage: python window_offset_gml.py core.gml windows.gml [offset_m=0.05]
"""
import sys
import xml.etree.ElementTree as ET

import numpy as np

NS = {
    "core": "http://www.opengis.net/citygml/2.0",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "gml": "http://www.opengis.net/gml",
    "gen": "http://www.opengis.net/citygml/generics/2.0",
    "xlink": "http://www.w3.org/1999/xlink",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)
B = "{%s}" % NS["bldg"]
G = "{%s}" % NS["gml"]
WRAP_OPEN = "<wrap " + " ".join(f'xmlns:{p}="{u}"' for p, u in NS.items()) + ">"


def newell_normal(points):
    shifted = np.roll(points, -1, axis=0)
    normal = np.array([
        np.sum((points[:, 1] - shifted[:, 1]) * (points[:, 2] + shifted[:, 2])),
        np.sum((points[:, 2] - shifted[:, 2]) * (points[:, 0] + shifted[:, 0])),
        np.sum((points[:, 0] - shifted[:, 0]) * (points[:, 1] + shifted[:, 1])),
    ])
    length = np.linalg.norm(normal)
    return normal / length if length > 0 else None


def coords(pos_list):
    return np.array(pos_list.text.split(), float).reshape(-1, 3)


def windows_only(building, offset):
    """Strip the building to wall surfaces with offset windows; None if it has no windows."""
    kept = 0
    for child in list(building):
        if child.tag != B + "boundedBy":
            if child.tag not in (G + "name", B + "class", B + "function"):
                building.remove(child)
            continue
        surface = child[0]
        windows = surface.findall(f"{B}opening/{B}Window")
        wall = surface.find(f"{B}lod2MultiSurface//{G}exterior//{G}posList")
        normal = newell_normal(coords(wall)[:-1]) if wall is not None else None
        if not windows or normal is None:
            building.remove(child)
            continue
        for element in list(surface):
            if element.tag != B + "opening":
                surface.remove(element)
        for window in windows:
            for pos_list in window.iter(G + "posList"):
                moved = coords(pos_list) + offset * normal
                pos_list.text = " ".join(f"{v:.4f}" for v in moved.ravel())
            kept += 1
    return kept


def main(source, target, offset=0.05):
    offset = float(offset)
    buildings = windows = 0
    open_tag, close_tag = "<core:cityObjectMember>", "</core:cityObjectMember>"
    with open(source, encoding="utf-8") as src, open(target, "w", encoding="utf-8") as out:
        for line in src:
            # A line holds header text, whole members, or both (small files are one line).
            pieces = line.split(open_tag)
            out.write(pieces[0].rstrip("\n") + ("\n" if len(pieces) > 1 else ""))
            for piece in pieces[1:]:
                member_text, tail = piece.split(close_tag, 1)
                member = ET.fromstring(WRAP_OPEN + open_tag + member_text + close_tag + "</wrap>")[0]
                building = member.find(B + "Building")
                count = windows_only(building, offset) if building is not None else 0
                if count:
                    body = ET.tostring(member, encoding="unicode")
                    # ElementTree repeats namespace declarations; the CityModel header declares them.
                    for prefix, uri in NS.items():
                        body = body.replace(f' xmlns:{prefix}="{uri}"', "")
                    out.write(body + "\n")
                    buildings += 1
                    windows += count
                out.write(tail.strip() + ("\n" if tail.strip() else ""))
    print(f"{target}: {buildings} buildings, {windows} windows offset by {offset} m")


if __name__ == "__main__":
    main(*sys.argv[1:4])
