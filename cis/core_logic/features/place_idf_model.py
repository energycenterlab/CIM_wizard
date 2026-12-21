import math

import numpy as np
import shapely
from shapely import affinity


def _outline(model: dict, min_z: float):
    """Plan outline of the model above `min_z`: union of its horizontal surfaces."""
    polygons = []
    for points in model["surfaces"]["vertices"]:
        if len(points) >= 3 and np.ptp(points[:, 2]) < 0.05 and points[:, 2].min() >= min_z:
            polygon = shapely.Polygon(points[:, :2])
            if polygon.is_valid and polygon.area > 0.05:
                polygons.append(polygon)
    return shapely.union_all(shapely.buffer(polygons, 0.02)).buffer(-0.02)


def place_idf_model(model: dict, footprints, ground_z: float | None = None, above_z: float = -0.1) -> dict:
    """Georeference an IDF model on its footprint in the city: rotation + shift that best overlap it.

    The model's plan outline (its horizontal surfaces from `above_z` up, i.e. without basements) is
    turned through 360 deg in 1 deg steps and then refined (0.25 deg / 0.5 m, then 0.05 deg / 0.1 m),
    keeping the placement with the highest IoU against the union of `footprints` (EPSG:32632, e.g.
    from `load_building_footprints`). No scaling and no mirroring: an IDF is a right-handed frame.
    Model z = 0 goes to `ground_z` (default: the footprints' ground elevation). Returns a copy of the
    model with vertices in EPSG:32632 + absolute height and `placement` {iou, angle_deg, shift_x,
    shift_y, ground_z, outline (placed), footprint}.
    """
    target = shapely.union_all(footprints.geometry.to_numpy())
    if ground_z is None:
        ground_z = float(footprints["ground_elevation_m"].min())
    outline = _outline(model, above_z)

    def place(angle, dx, dy):
        turned = affinity.rotate(outline, angle, origin=(0, 0))
        c = turned.centroid
        return affinity.translate(turned, target.centroid.x - c.x + dx, target.centroid.y - c.y + dy)

    def iou(geometry):
        return geometry.intersection(target).area / geometry.union(target).area

    best = max(((iou(place(a, 0, 0)), a, 0.0, 0.0) for a in np.arange(0, 360, 1.0)), key=lambda b: b[0])
    for step_a, step_t, radius in ((0.25, 0.5, 2.0), (0.05, 0.1, 0.5)):
        _, a0, x0, y0 = best
        for angle in np.arange(a0 - 4 * step_a, a0 + 4 * step_a + 1e-9, step_a):
            for dx in np.arange(x0 - radius, x0 + radius + 1e-9, step_t):
                for dy in np.arange(y0 - radius, y0 + radius + 1e-9, step_t):
                    score = iou(place(angle, dx, dy))
                    if score > best[0]:
                        best = (score, angle, dx, dy)
    score, angle, dx, dy = best
    turned_centroid = affinity.rotate(outline, angle, origin=(0, 0)).centroid
    shift = np.array([target.centroid.x - turned_centroid.x + dx, target.centroid.y - turned_centroid.y + dy, ground_z])
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])

    placed = dict(model)
    for key in ("surfaces", "fenestrations"):
        table = model[key].copy()
        table["vertices"] = [points @ rotation.T + shift for points in table["vertices"]]
        placed[key] = table
    placed["placement"] = {"iou": round(float(score), 4), "angle_deg": round(float(angle) % 360, 2),
                           "shift_x": float(shift[0]), "shift_y": float(shift[1]), "ground_z": float(ground_z),
                           "outline": place(angle, dx, dy), "footprint": target}
    return placed
