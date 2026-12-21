from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from scipy import ndimage

from .load_dtm import sample_dtm

DEFAULT_BDTRE_GPKG = (
    Path(__file__).resolve().parents[3] / "env_info_modeler" / "core_logic" / "bdtre" / "bdtre_torino_2026.gpkg"
)


class TerrainMesh:
    """Regular grid mesh over a municipality or bbox; two CCW triangles per cell."""

    def __init__(self, dtm, boundary, bbox=None, grid_m: float = 20.0, tile_m: float = 240.0):
        assert tile_m % grid_m == 0
        self.grid_m = grid_m
        self.tile_m = tile_m
        bx0, by0, bx1, by1 = boundary.bounds if bbox is None else bbox
        self.x0 = np.floor(bx0 / tile_m) * tile_m
        self.y0 = np.floor(by0 / tile_m) * tile_m
        nx = int(np.ceil((bx1 - self.x0) / grid_m))
        ny = int(np.ceil((by1 - self.y0) / grid_m))
        xs = self.x0 + np.arange(nx + 1) * grid_m
        ys = self.y0 + np.arange(ny + 1) * grid_m
        X, Y = np.meshgrid(xs, ys)
        Z = sample_dtm(dtm, X, Y)
        if np.isnan(Z).any():
            idx = ndimage.distance_transform_edt(np.isnan(Z), return_distances=False, return_indices=True)
            Z = Z[tuple(idx)]
        self.Z = Z

        ci, cj = np.meshgrid(np.arange(nx), np.arange(ny))
        cx, cy = self.x0 + (ci + 0.5) * grid_m, self.y0 + (cj + 0.5) * grid_m
        inside = shapely.contains_xy(boundary, cx, cy)
        if bbox is not None:
            inside &= (cx > bbox[0]) & (cx < bbox[2]) & (cy > bbox[1]) & (cy < bbox[3])
        ci, cj = ci[inside], cj[inside]

        def node(i, j):
            return np.stack([X[j, i], Y[j, i], Z[j, i]], axis=-1)

        sw, se, ne, nw = node(ci, cj), node(ci + 1, cj), node(ci + 1, cj + 1), node(ci, cj + 1)
        self.tri = np.concatenate([np.stack([sw, se, ne], 1), np.stack([sw, ne, nw], 1)])
        per = int(tile_m / grid_m)
        self.tile = np.concatenate([np.stack([ci // per, cj // per], 1)] * 2)
        self.poly = shapely.polygons(self.tri[:, :, :2])
        p0, p1, p2 = self.tri[:, 0], self.tri[:, 1], self.tri[:, 2]
        n = np.cross(p1 - p0, p2 - p0)
        self.a, self.b = -n[:, 0] / n[:, 2], -n[:, 1] / n[:, 2]
        self.c = p0[:, 2] - self.a * p0[:, 0] - self.b * p0[:, 1]
        self.tree = shapely.STRtree(self.poly)

    def classify(self, layers: dict[str, np.ndarray]) -> np.ndarray:
        """Ground class of each triangle from its centroid (first matching layer wins)."""
        cls = np.full(len(self.tri), "ground", dtype=object)
        cen = shapely.points(self.tri[:, :, :2].mean(axis=1))
        ctree = shapely.STRtree(cen)
        for name, geoms in reversed(list(layers.items())):
            hit = ctree.query(geoms, predicate="intersects")[1]
            cls[np.unique(hit)] = name
        return cls


def read_bdtre_polygons(gpkg_path: str | Path, layer: str, bbox=None) -> gpd.GeoDataFrame:
    """Read one BDTRE GeoPackage layer as valid single Polygons."""
    g = gpd.read_file(gpkg_path, layer=layer, bbox=bbox)
    g = g[g.geometry.notna() & ~g.geometry.is_empty].copy()
    g["geometry"] = shapely.make_valid(g.geometry.values)
    return g.explode(index_parts=False).loc[lambda d: d.geom_type == "Polygon"].reset_index(drop=True)


def build_terrain_mesh(
    dtm: tuple[np.ndarray, float, float, float, float],
    gpkg_path: str | Path = DEFAULT_BDTRE_GPKG,
    bbox=None,
    grid_m: float = 20.0,
    tile_m: float = 240.0,
) -> tuple[TerrainMesh, np.ndarray]:
    """Build a `TerrainMesh` over Torino and classify triangles (forest/green/agriculture/ground)."""
    muni = gpd.read_file(gpkg_path, layer="v_limi_comuni_piem")
    boundary = muni.geometry.iloc[muni.area.argmax()]
    mesh = TerrainMesh(dtm, boundary, bbox=bbox, grid_m=grid_m, tile_m=tile_m)
    layers = {
        k: read_bdtre_polygons(gpkg_path, v, bbox).geometry.values
        for k, v in (("forest", "v_bosco"), ("green", "v_ar_vrd"), ("agriculture", "v_cl_agr"))
    }
    ground_classes = mesh.classify(layers)
    return mesh, ground_classes
