import numpy as np
import pandas as pd
import trimesh
from pyproj import Transformer


def _roof_mesh_from_dsm(crop: dict, transformer: Transformer, below_roof_m: float = 3.0, max_tilt_deg: float = 55.0):
    z = crop["values"].astype("float32").copy()
    roof_level = np.nanpercentile(z, 80)
    z[z < roof_level - below_roof_m] = np.nan

    height, width = z.shape
    x = crop["ulx"] + (np.arange(width) + 0.5) * crop["scale_x"]
    y = crop["uly"] + (np.arange(height) + 0.5) * crop["scale_y"]
    xx, yy = np.meshgrid(x, y)
    easting, northing = transformer.transform(xx, yy)

    valid = np.isfinite(z)
    if valid.sum() < 3:
        return None
    index = np.full(z.shape, -1, dtype=np.int32)
    index[valid] = np.arange(valid.sum())
    vertices = np.column_stack([easting[valid], northing[valid], z[valid]])

    northwest, northeast = index[:-1, :-1], index[:-1, 1:]
    southeast, southwest = index[1:, 1:], index[1:, :-1]
    keep = (northwest >= 0) & (northeast >= 0) & (southeast >= 0) & (southwest >= 0)
    faces = np.column_stack([
        np.concatenate([northwest[keep], northwest[keep]]),
        np.concatenate([southwest[keep], southeast[keep]]),
        np.concatenate([southeast[keep], northeast[keep]]),
    ])
    if len(faces) == 0:
        return None

    mesh = trimesh.Trimesh(vertices, faces, process=False)
    tilt = np.degrees(np.arccos(np.clip(mesh.face_normals[:, 2], -1, 1)))
    mesh.update_faces(tilt <= max_tilt_deg)
    mesh.remove_unreferenced_vertices()
    if len(mesh.faces) == 0:
        return None
    if mesh.face_normals[:, 2].mean() < 0:
        mesh.invert()

    origin = np.array([
        mesh.vertices[:, 0].mean(),
        mesh.vertices[:, 1].mean(),
        mesh.vertices[:, 2].min(),
    ])
    mesh.apply_translation(-origin)
    mesh.metadata["origin_32632"] = origin
    return mesh


def add_dsm_roof_meshes(
    buildings: pd.DataFrame,
    below_roof_m: float = 3.0,
    max_tilt_deg: float = 55.0,
) -> pd.DataFrame:
    """Build a 3D roof `trimesh.Trimesh` from each `dsm_crop` (`roof_mesh`, `roof_mesh_method`)."""
    transformer = Transformer.from_crs("EPSG:4326", "EPSG:32632", always_xy=True)
    meshes = [
        None if crop is None else _roof_mesh_from_dsm(crop, transformer, below_roof_m, max_tilt_deg)
        for crop in buildings["dsm_crop"]
    ]
    result = buildings.copy()
    result["roof_mesh"] = meshes
    result["roof_mesh_method"] = ["cim_raster.dsm" if mesh is not None else None for mesh in meshes]
    return result
