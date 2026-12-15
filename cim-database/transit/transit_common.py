"""Shared pieces of the Torino transit loaders: database connection, the Comune boundary, the relief surface
(exact heights of the torino_v2_relief TIN) and line densification.

The relief in 3DCityDB (lineage torino_v2_relief, env_info_modeler/core_logic/ground_to_citygml.py) is a regular
20 m grid with two triangles per cell (south-west, south-east, north-east) and (south-west, north-east, north-west).
Relief.z() rebuilds the grid nodes from the database triangles once (cached in data/relief_grid.npz) and
interpolates on the same triangles, so anything placed with it sits exactly on the relief. Roads are that surface
lifted by 0.30 m (ROAD_LIFT there).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DATA = HERE / "data"
sys.path.insert(0, str(REPO / "cim-database/dynamizer/windows"))
import load_window_lights as W  # noqa: E402  (password(), one(), add_genattr())

BOUNDARY = REPO / "cim-database/torino_boundary.geojson"
RELIEF_CACHE = DATA / "relief_grid.npz"
RELIEF_LINEAGE = "torino_v2_relief"
GRID = 20.0
ROAD_LIFT = 0.30
MODES = {0: "tram", 1: "metro", 2: "rail", 3: "bus", 7: "funicular"}


def connect(host: str = "130.192.238.11", port: int = 65432, app: str = "transit"):
    import psycopg2
    return psycopg2.connect(host=host, port=port, dbname="citydb", user="cim_wizard_user", password=W.password(),
                            application_name=app)


def comune_boundary():
    """Comune di Torino (OSM relation 43992) as one shapely geometry in EPSG:32632."""
    import geopandas as gpd
    return gpd.read_file(BOUNDARY).to_crs(32632).union_all()


class Relief:
    """Heights of the torino_v2_relief TIN at any EPSG:32632 point (NaN outside it)."""

    def __init__(self, cur=None):
        if RELIEF_CACHE.exists():
            d = np.load(RELIEF_CACHE)
            self.Z, self.x0, self.y0 = d["Z"], float(d["x0"]), float(d["y0"])
            return
        if cur is None:
            raise SystemExit(f"{RELIEF_CACHE} missing: pass a database cursor once to build it")
        sys.path.insert(0, str(REPO / "cim-database/dynamizer/trees"))
        import trees_to_3dtiles as T
        cur.execute("""SELECT ST_AsBinary(s.geometry) FROM citydb.surface_geometry s
                       JOIN citydb.cityobject c ON c.id = s.cityobject_id
                       WHERE c.lineage = %s AND s.geometry IS NOT NULL""", (RELIEF_LINEAGE,))
        pts = np.vstack([T.parse_polygon_wkb(r[0]) for r in cur.fetchall()])
        self.x0, self.y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        i = np.rint((pts[:, 0] - self.x0) / GRID).astype(int)
        j = np.rint((pts[:, 1] - self.y0) / GRID).astype(int)
        assert np.allclose(self.x0 + i * GRID, pts[:, 0], atol=0.01), "relief is not on a 20 m grid"
        self.Z = np.full((j.max() + 1, i.max() + 1), np.nan)
        self.Z[j, i] = pts[:, 2]
        RELIEF_CACHE.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(RELIEF_CACHE, Z=self.Z, x0=self.x0, y0=self.y0)

    def z(self, x, y) -> np.ndarray:
        x, y = np.asarray(x, float), np.asarray(y, float)
        fx, fy = (x - self.x0) / GRID, (y - self.y0) / GRID
        i, j = np.floor(fx).astype(int), np.floor(fy).astype(int)
        ok = (i >= 0) & (j >= 0) & (i < self.Z.shape[1] - 1) & (j < self.Z.shape[0] - 1)
        i, j = np.where(ok, i, 0), np.where(ok, j, 0)
        u, v = fx - i, fy - j
        sw, se = self.Z[j, i], self.Z[j, i + 1]
        ne, nw = self.Z[j + 1, i + 1], self.Z[j + 1, i]
        lower = sw + u * (se - sw) + v * (ne - se)        # triangle sw, se, ne (u >= v)
        upper = sw + v * (nw - sw) + u * (ne - nw)        # triangle sw, ne, nw (u < v)
        return np.where(ok, np.where(u >= v, lower, upper), np.nan)

    def z_filled(self, x, y, search: float = 60.0) -> np.ndarray:
        """z(), with a point off the relief taking the height of the nearest relief node within `search` m."""
        z = self.z(x, y)
        bad = np.isnan(z)
        if bad.any():
            jj, ii = np.nonzero(~np.isnan(self.Z))
            nx, ny = self.x0 + ii * GRID, self.y0 + jj * GRID
            from scipy.spatial import cKDTree
            d, k = cKDTree(np.column_stack([nx, ny])).query(np.column_stack([np.asarray(x)[bad], np.asarray(y)[bad]]))
            z[bad] = np.where(d <= search, self.Z[jj[k], ii[k]], np.nan)
        return z


def densify(coords: np.ndarray, step: float) -> np.ndarray:
    """(n, 2) polyline -> (m, 2) with no segment longer than `step` (original vertices kept)."""
    out = [coords[:1]]
    for a, b in zip(coords[:-1], coords[1:]):
        n = max(1, int(np.ceil(np.hypot(*(b - a)) / step)))
        t = np.arange(1, n + 1)[:, None] / n
        out.append(a + t * (b - a))
    return np.vstack(out)


def wkt_linez(xyz: np.ndarray) -> str:
    return "(" + ",".join(f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in xyz) + ")"
