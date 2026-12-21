from collections import defaultdict

import numpy as np
import shapely

from .build_terrain_mesh import TerrainMesh


def drape_polygons(
    mesh: TerrainMesh,
    geoms: np.ndarray,
    lift: float,
    min_piece_area: float = 0.05,
):
    """Cut 2D polygons by terrain mesh triangles and lift them onto each triangle plane."""
    keys = np.unique(mesh.tile, axis=0)
    tile_m = mesh.tile_m
    boxes = shapely.box(
        mesh.x0 + keys[:, 0] * tile_m,
        mesh.y0 + keys[:, 1] * tile_m,
        mesh.x0 + (keys[:, 0] + 1) * tile_m,
        mesh.y0 + (keys[:, 1] + 1) * tile_m,
    )
    gi, bi = shapely.STRtree(boxes).query(geoms, predicate="intersects")
    clipped = shapely.intersection(geoms[gi], boxes[bi])
    keep = ~shapely.is_empty(clipped)
    gi, bi, clipped = gi[keep], bi[keep], clipped[keep]

    pi, ti = mesh.tree.query(clipped, predicate="intersects")
    same = (mesh.tile[ti] == keys[bi[pi]]).all(axis=1)
    pi, ti = pi[same], ti[same]
    shapely.prepare(clipped)
    whole = shapely.covers(clipped[pi], mesh.poly[ti])
    pieces = np.where(whole, mesh.poly[ti], None)
    pieces[~whole] = shapely.intersection(clipped[pi[~whole]], mesh.poly[ti[~whole]])

    out = defaultdict(list)
    for src, tk, t, geom in zip(gi[pi], bi[pi], ti, pieces):
        for part in shapely.get_parts(geom):
            if shapely.get_type_id(part) != 3 or part.area < min_piece_area:
                continue
            part = shapely.geometry.polygon.orient(part, 1.0)
            rings = []
            for ring in [part.exterior, *part.interiors]:
                xy = np.asarray(ring.coords)[:, :2]
                z = mesh.a[t] * xy[:, 0] + mesh.b[t] * xy[:, 1] + mesh.c[t] + lift
                rings.append(np.column_stack([xy, z]))
            out[(int(src), int(tk))].append(rings)
    for (src, tk), polys in out.items():
        yield src, tuple(keys[tk]), polys
