import colorsys

import mapbox_earcut as earcut
import numpy as np
import plotly.graph_objects as go

from ._wall_geometry import newell_normal


def _triangles(points: np.ndarray) -> np.ndarray:
    """Triangulate a planar 3D polygon (projected on its dominant plane, then earcut)."""
    drop = int(np.argmax(np.abs(newell_normal(points))))
    plane = np.delete(points, drop, axis=1).astype(np.float64)
    index = earcut.triangulate_float64(plane, np.array([len(plane)], dtype=np.uint32))
    return np.asarray(index, dtype=int).reshape(-1, 3)


def plot_idf_zones_3d(model: dict, opacity: float = 0.55, title: str | None = None) -> go.Figure:
    """3D view of an IDF model (placed or not): every thermal zone in its own colour, windows in blue.

    Hover shows the zone name. Coordinates are shifted to the model's lowest corner.
    """
    surfaces, fenestrations = model["surfaces"], model["fenestrations"]
    origin = np.vstack(list(surfaces["vertices"])).min(axis=0)
    figure = go.Figure()
    zones = sorted(surfaces["zone"].unique())
    for k, zone in enumerate(zones):
        xyz, ijk, n = [], [], 0
        for points in surfaces.loc[surfaces["zone"].eq(zone), "vertices"]:
            triangles = _triangles(points)
            xyz.append(points - origin)
            ijk.append(triangles + n)
            n += len(points)
        xyz, ijk = np.vstack(xyz), np.vstack(ijk)
        r, g, b = colorsys.hls_to_rgb((k * 0.618) % 1.0, 0.62, 0.55)
        figure.add_trace(go.Mesh3d(x=xyz[:, 0], y=xyz[:, 1], z=xyz[:, 2], i=ijk[:, 0], j=ijk[:, 1], k=ijk[:, 2],
                                   color=f"rgb({r * 255:.0f},{g * 255:.0f},{b * 255:.0f})", opacity=opacity,
                                   name=zone, hoverinfo="name", flatshading=True))
    if len(fenestrations):
        xyz, ijk, n = [], [], 0
        for points in fenestrations["vertices"]:
            xyz.append(points - origin)
            ijk.append(_triangles(points) + n)
            n += len(points)
        xyz, ijk = np.vstack(xyz), np.vstack(ijk)
        figure.add_trace(go.Mesh3d(x=xyz[:, 0], y=xyz[:, 1], z=xyz[:, 2], i=ijk[:, 0], j=ijk[:, 1], k=ijk[:, 2],
                                   color="#2E86C1", name="windows", hoverinfo="name", flatshading=True))
    placement = model.get("placement")
    subtitle = f" — placed with IoU {placement['iou']:.3f}, turned {placement['angle_deg']:g} deg" if placement else ""
    figure.update_layout(scene=dict(aspectmode="data"), margin=dict(l=0, r=0, t=40, b=0),
                         title=title or f"{model.get('source', 'IDF')}: {len(zones)} thermal zones{subtitle}",
                         legend=dict(font=dict(size=9)))
    return figure
