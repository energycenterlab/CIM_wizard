"""LoD4 (IFC-derived) CityGML building -> LoD3 exterior shell.

LoD4 models converted from IFC hold every wall as a solid: both faces of
interior and exterior walls, slab edges, columns. LoD3 keeps only what is
seen from outside. A polygon is kept when, from a few points just in front
of it (on either side, since IFC face orientation is not reliable), enough
rays into that half-space leave the building without hitting anything.

Polygons below `--ground` (metres, same height system as the file) are
dropped and polygons crossing it are clipped at it, so the basement does not
end up in the visualisation.

Kept polygons move from lod4MultiSurface / lod4Geometry to lod3MultiSurface /
lod3Geometry; surfaces and installations left empty are removed, and
appearance targets pointing at removed polygons are dropped. gml:ids, surface
types and attributes are unchanged.

Usage: python citygml_lod4_to_lod3.py in_lod4.gml out_lod3.gml --ground 251.0
       [--escape 0.2] [--offset 0.05]
"""
import argparse
import xml.etree.ElementTree as ET

import numpy as np
import open3d as o3d
import shapely
from shapely.geometry import Polygon

NS = {
    "core": "http://www.opengis.net/citygml/2.0",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "gml": "http://www.opengis.net/gml",
    "app": "http://www.opengis.net/citygml/appearance/2.0",
    "gen": "http://www.opengis.net/citygml/generics/2.0",
    "grp": "http://www.opengis.net/citygml/cityobjectgroup/2.0",
    "xlink": "http://www.w3.org/1999/xlink",
    "xAL": "urn:oasis:names:tc:ciq:xsdschema:xAL:2.0",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)
B, G, APP = "{%s}" % NS["bldg"], "{%s}" % NS["gml"], "{%s}" % NS["app"]
GML_ID = G + "id"


def ring_points(ring):
    return np.array(ring.find(G + "posList").text.split(), float).reshape(-1, 3)


def newell(points):
    shifted = np.roll(points, -1, axis=0)
    n = np.array([
        np.sum((points[:, 1] - shifted[:, 1]) * (points[:, 2] + shifted[:, 2])),
        np.sum((points[:, 2] - shifted[:, 2]) * (points[:, 0] + shifted[:, 0])),
        np.sum((points[:, 0] - shifted[:, 0]) * (points[:, 1] + shifted[:, 1])),
    ])
    length = np.linalg.norm(n)
    return n / length if length > 1e-12 else None


def plane_basis(normal):
    helper = np.array([0, 0, 1.0]) if abs(normal[2]) < 0.9 else np.array([1.0, 0, 0])
    u = np.cross(normal, helper)
    u /= np.linalg.norm(u)
    return u, np.cross(normal, u)


def clip_ring_above(points, z):
    """Sutherland-Hodgman clip of a closed 3D ring to the half-space height >= z."""
    pts = points[:-1]
    out = []
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        a_in, b_in = a[2] >= z, b[2] >= z
        if a_in:
            out.append(a)
        if a_in != b_in:
            t = (z - a[2]) / (b[2] - a[2])
            out.append(a + t * (b - a))
    if len(out) < 3:
        return None
    out = np.array(out)
    return np.vstack([out, out[:1]])


def sphere_directions(count=96):
    """Roughly uniform unit vectors (Fibonacci sphere)."""
    i = np.arange(count) + 0.5
    phi = np.arccos(1 - 2 * i / count)
    theta = np.pi * (1 + 5 ** 0.5) * i
    return np.column_stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)])


class Face:
    def __init__(self, polygon):
        self.element = polygon
        self.rings = [polygon.find(f"{G}exterior/{G}LinearRing")]
        self.rings += polygon.findall(f"{G}interior/{G}LinearRing")
        self.points = [ring_points(r) for r in self.rings]
        self.normal = newell(self.points[0][:-1])

    def triangles(self):
        """Triangles (n, 3, 3) of the planar polygon with its holes."""
        if self.normal is None:
            return np.empty((0, 3, 3))
        u, v = plane_basis(self.normal)
        origin = self.points[0][0]
        to2d = lambda p: np.column_stack([(p - origin) @ u, (p - origin) @ v])
        shape = Polygon(to2d(self.points[0]), [to2d(p) for p in self.points[1:]]).buffer(0)
        if shape.is_empty or shape.area < 1e-6:
            return np.empty((0, 3, 3))
        triangles = shapely.constrained_delaunay_triangles(shape)
        out = []
        for t in getattr(triangles, "geoms", [triangles]):
            xy = np.array(t.exterior.coords)[:3]
            out.append(origin + xy[:, :1] * u + xy[:, 1:2] * v)
        return np.array(out) if out else np.empty((0, 3, 3))

    def samples(self, triangles, count=5):
        """Points spread over the face: triangle centroids, largest triangles first."""
        if len(triangles) == 0:
            return np.empty((0, 3))
        areas = 0.5 * np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1)
        order = np.argsort(-areas)[:count]
        return triangles[order].mean(axis=1)


def main(source, target, ground, escape, offset):
    tree = ET.parse(source)
    root = tree.getroot()

    # 1. Clip at the ground; drop polygons fully below it.
    faces = []
    removed_below = clipped = 0
    for owner in root.iter():
        for member in list(owner.findall(f"{G}surfaceMember")):
            polygon = member.find(G + "Polygon")
            if polygon is None:
                continue
            face = Face(polygon)
            if face.points[0][:, 2].max() < ground:
                owner.remove(member)
                removed_below += 1
                continue
            if face.points[0][:, 2].min() < ground:
                new_rings = [clip_ring_above(p, ground) for p in face.points]
                if new_rings[0] is None:
                    owner.remove(member)
                    removed_below += 1
                    continue
                for ring, interior, pts in zip(face.rings, [False] + [True] * (len(face.rings) - 1), new_rings):
                    if pts is None:  # hole fully below ground: drop the hole
                        polygon.remove(next(i for i in polygon.findall(G + "interior") if i.find(G + "LinearRing") is ring))
                        continue
                    ring.find(G + "posList").text = " ".join(f"{v:.4f}" for v in pts.ravel())
                face = Face(polygon)
                clipped += 1
            faces.append((owner, member, face))

    # 2. Ray-casting scene of every remaining polygon.
    all_triangles, owner_face = [], []
    face_triangles = []
    for index, (_, _, face) in enumerate(faces):
        t = face.triangles()
        face_triangles.append(t)
        all_triangles.append(t)
        owner_face += [index] * len(t)
    tris = np.concatenate([t for t in all_triangles if len(t)]).astype(np.float32)
    scene = o3d.t.geometry.RaycastingScene()
    vertices = tris.reshape(-1, 3)
    scene.add_triangles(o3d.core.Tensor(vertices), o3d.core.Tensor(np.arange(len(vertices), dtype=np.uint32).reshape(-1, 3)))

    directions = sphere_directions()
    rays, ray_face, ray_side = [], [], []
    for index, (_, _, face) in enumerate(faces):
        if face.normal is None:
            continue
        for side in (1, -1):
            n = side * face.normal
            dirs = directions[directions @ n > 0.1]
            for p in face.samples(face_triangles[index]):
                origin = p + offset * n
                rays.append(np.hstack([np.repeat(origin[None], len(dirs), 0), dirs]))
                ray_face.append(np.full(len(dirs), index))
                ray_side.append(np.full(len(dirs), side))
    rays = np.concatenate(rays).astype(np.float32)
    ray_face = np.concatenate(ray_face)
    hit = np.isfinite(scene.cast_rays(o3d.core.Tensor(rays))["t_hit"].numpy())

    # Escape fraction per face = best over its sides and sample points; approximated
    # per face and side by the share of its rays that left the building.
    escaped = np.bincount(ray_face, weights=~hit, minlength=len(faces))
    total = np.bincount(ray_face, minlength=len(faces))
    ray_side = np.concatenate(ray_side)
    best = np.zeros(len(faces))
    for side in (1, -1):
        m = ray_side == side
        e = np.bincount(ray_face[m], weights=~hit[m], minlength=len(faces))
        t = np.bincount(ray_face[m], minlength=len(faces))
        best = np.maximum(best, np.divide(e, t, out=np.zeros(len(faces)), where=t > 0))
    keep = best >= escape

    # 3. Remove hidden polygons, rename lod4 -> lod3, drop empty containers.
    kept_ids = set()
    for (owner, member, face), k in zip(faces, keep):
        if k:
            kept_ids.add(face.element.get(GML_ID))
        else:
            owner.remove(member)
    parent_of = {child: parent for parent in root.iter() for child in parent}
    for kind in ("lod4MultiSurface", "lod4Geometry"):
        for element in list(root.iter(B + kind)):
            if not element.findall(f".//{G}Polygon"):
                parent_of[element].remove(element)
            else:
                element.tag = B + kind.replace("lod4", "lod3")
    removed_features = 0
    for building in root.iter(B + "Building"):
        for prop in list(building):
            if prop.tag in (B + "boundedBy", B + "outerBuildingInstallation"):
                if not prop.findall(f".//{G}Polygon"):
                    building.remove(prop)
                    removed_features += 1
    for container in root.iter(APP + "X3DMaterial"):
        for t in list(container.findall(APP + "target")):
            if (t.text or "").lstrip("#") not in kept_ids:
                container.remove(t)

    # 4. Envelope.
    coords = np.vstack([ring_points(r) for r in root.iter(G + "LinearRing")])
    lower = root.find(f"{G}boundedBy/{G}Envelope/{G}lowerCorner")
    upper = root.find(f"{G}boundedBy/{G}Envelope/{G}upperCorner")
    if lower is not None:
        lower.text = " ".join(f"{v:.4f}" for v in coords.min(0))
        upper.text = " ".join(f"{v:.4f}" for v in coords.max(0))

    tree.write(target, encoding="utf-8", xml_declaration=True)
    print(f"polygons: {len(faces) + removed_below} in, {removed_below} below ground, {clipped} clipped at ground, "
          f"{int((~keep).sum())} hidden, {int(keep.sum())} kept; {removed_features} empty surfaces/installations removed")
    print("escape-fraction histogram (faces):", np.histogram(best, bins=[0, 0.01, 0.05, 0.1, 0.2, 0.3, 0.5, 1.01])[0].tolist())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source")
    parser.add_argument("target")
    parser.add_argument("--ground", type=float, required=True)
    parser.add_argument("--escape", type=float, default=0.2, help="share of rays that must leave the building")
    parser.add_argument("--offset", type=float, default=0.05, help="ray start distance in front of the face [m]")
    args = parser.parse_args()
    main(args.source, args.target, args.ground, args.escape, args.offset)
