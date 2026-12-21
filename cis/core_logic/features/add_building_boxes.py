import numpy as np
import pandas as pd
import shapely


def add_building_boxes(buildings: pd.DataFrame) -> pd.DataFrame:
    """Extrude 3D footprints by `building_height_m` into LoD1 `lod1_box_32632` MultiPolygons."""
    footprints = buildings["lod0_3d_footprint_32632"].to_numpy()
    heights = pd.to_numeric(buildings["building_height_m"], errors="coerce").to_numpy()
    boxes = []
    for footprint, height in zip(footprints, heights):
        if footprint is None or footprint.is_empty or not np.isfinite(height) or height <= 0:
            boxes.append(None)
            continue
        ground = shapely.get_coordinates(
            shapely.get_exterior_ring(footprint), include_z=True
        )[:-1]
        roof = ground.copy()
        roof[:, 2] += float(height)
        faces = [shapely.Polygon(ground), shapely.Polygon(roof)]
        for i in range(len(ground)):
            j = (i + 1) % len(ground)
            faces.append(shapely.Polygon([ground[i], ground[j], roof[j], roof[i]]))
        boxes.append(shapely.MultiPolygon(faces))
    result = buildings.copy()
    result["lod1_box_32632"] = boxes
    return result
