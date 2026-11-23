"""Torino ground, roads and water -> CityGML 2.0 (EPSG:32632, absolute z).

Inputs
  * cim_raster.dtm (PostGIS, ~5 m, EPSG:4326)      -> terrain heights
  * BDTRE 2026 GeoPackage, comune di Torino (Regione Piemonte, CC BY 4.0)
      v_ac_vei / v_ac_ped                            -> roads
      v_ab_cda_vert / v_sp_acq_vert / v_invaso_vert  -> water
      v_bosco / v_ar_vrd / v_cl_agr                  -> ground colour classes
      v_limi_comuni_piem                             -> extent (municipality)

Outputs (one file each, so they can be imported / deleted separately)
  torino_v2_relief.gml  dem:ReliefFeature per 240 m tile, one TINRelief per
                        ground class (ground / green / forest / agriculture)
  torino_v2_roads.gml   tran:Road + TrafficArea per (BDTRE polygon, tile)
  torino_v2_water.gml   wtr:WaterBody + WaterSurface per (BDTRE polygon, tile)

Method: the terrain is a regular GRID m mesh, two triangles per cell. Road and
water polygons are cut by those same triangles, so every piece is planar and
exactly parallel to the terrain triangle under it, lifted by a small offset
(no poking through, no cutting holes in the terrain).

Run (webgis env):
    python ground_to_citygml.py [--bbox xmin ymin xmax ymax] [--out DIR]
"""
from __future__ import annotations

import argparse
import os
import struct
import warnings
from collections import defaultdict
from xml.sax.saxutils import escape

import geopandas as gpd
import numpy as np
import psycopg2
import shapely
from pyproj import Transformer
from scipy import ndimage

warnings.filterwarnings("ignore")

HERE = os.path.dirname(os.path.abspath(__file__))
DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://cim_wizard_user:cim_wizard_password@130.192.238.11:15432/cim_wizard_integrated",
)
GPKG = os.path.join(HERE, "bdtre", "bdtre_torino_2026.gpkg")
DTM_CACHE = os.path.join(HERE, "bdtre", "dtm_mosaic.npz")
SRS = "EPSG:32632"
GRID = 20.0           # terrain mesh spacing (m)
TILE = 240.0          # object tile size (m), a multiple of GRID
LOD = 2               # written as lod2 so one vis export (--lod=2) covers all layers
ROAD_LIFT = 0.30      # m above the terrain
WATER_LIFT = 0.15
MIN_PIECE = 0.05      # m2, drop slivers

GROUND_RGB = {
    "ground": (0.72, 0.70, 0.66),
    "green": (0.47, 0.63, 0.31),
    "forest": (0.25, 0.44, 0.22),
    "agriculture": (0.67, 0.68, 0.42),
}
ROAD_RGB = (0.27, 0.27, 0.29)
PEDESTRIAN_RGB = (0.60, 0.58, 0.55)
WATER_RGB = (0.20, 0.42, 0.62)
SOURCE = "BDTRE 2026 - Regione Piemonte (CC BY 4.0)"


# ---------------------------------------------------------------------------
# DTM
# ---------------------------------------------------------------------------
def load_dtm():
    """Mosaic of cim_raster.dtm as (array[row, col], x0, y0, sx, sy) in EPSG:4326."""
    if os.path.exists(DTM_CACHE):
        d = np.load(DTM_CACHE)
        return d["z"], float(d["x0"]), float(d["y0"]), float(d["sx"]), float(d["sy"])
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute("SELECT ST_AsBinary(rast) FROM cim_raster.dtm")
        tiles = [bytes(r[0]) for r in cur.fetchall()]
    heads = [struct.unpack("<6d", t[5:53]) + struct.unpack("<HH", t[57:61]) for t in tiles]
    sx, sy = heads[0][0], heads[0][1]
    x0 = min(h[2] for h in heads)
    y0 = max(h[3] for h in heads)
    ncol = int(round((max(h[2] + h[6] * sx for h in heads) - x0) / sx))
    nrow = int(round((min(h[3] + h[7] * sy for h in heads) - y0) / sy))
    z = np.full((nrow, ncol), np.nan, dtype=np.float32)
    for t, h in zip(tiles, heads):
        w, hgt = h[6], h[7]
        nodata = struct.unpack("<f", t[62:66])[0]
        a = np.frombuffer(t, dtype="<f4", count=w * hgt, offset=66).reshape(hgt, w).copy()
        a[a == nodata] = np.nan
        c = int(round((h[2] - x0) / sx))
        r = int(round((h[3] - y0) / sy))
        z[r:r + hgt, c:c + w] = a
    np.savez_compressed(DTM_CACHE, z=z, x0=x0, y0=y0, sx=sx, sy=sy)
    return z, x0, y0, sx, sy


def sample_dtm(dtm, x, y):
    """Bilinear DTM height at EPSG:32632 points; NaN where there is no data."""
    z, x0, y0, sx, sy = dtm
    lon, lat = Transformer.from_crs(32632, 4326, always_xy=True).transform(x, y)
    col = (np.asarray(lon) - x0) / sx - 0.5
    row = (np.asarray(lat) - y0) / sy - 0.5
    return ndimage.map_coordinates(z, [row, col], order=1, mode="constant", cval=np.nan)


# ---------------------------------------------------------------------------
# Terrain mesh
# ---------------------------------------------------------------------------
class Mesh:
    """Regular grid mesh over the municipality; two triangles per cell."""

    def __init__(self, dtm, boundary, bbox=None):
        bx0, by0, bx1, by1 = boundary.bounds if bbox is None else bbox
        self.x0 = np.floor(bx0 / TILE) * TILE
        self.y0 = np.floor(by0 / TILE) * TILE
        nx = int(np.ceil((bx1 - self.x0) / GRID))
        ny = int(np.ceil((by1 - self.y0) / GRID))
        xs = self.x0 + np.arange(nx + 1) * GRID
        ys = self.y0 + np.arange(ny + 1) * GRID
        X, Y = np.meshgrid(xs, ys)
        Z = sample_dtm(dtm, X, Y)
        if np.isnan(Z).any():  # fill small gaps from the nearest valid node
            idx = ndimage.distance_transform_edt(np.isnan(Z), return_distances=False, return_indices=True)
            Z = Z[tuple(idx)]
        self.Z = Z

        ci, cj = np.meshgrid(np.arange(nx), np.arange(ny))          # cell col, row
        cx, cy = self.x0 + (ci + 0.5) * GRID, self.y0 + (cj + 0.5) * GRID
        inside = shapely.contains_xy(boundary, cx, cy)
        if bbox is not None:
            inside &= (cx > bbox[0]) & (cx < bbox[2]) & (cy > bbox[1]) & (cy < bbox[3])
        ci, cj = ci[inside], cj[inside]

        def node(i, j):
            return np.stack([X[j, i], Y[j, i], Z[j, i]], axis=-1)

        sw, se, ne, nw = node(ci, cj), node(ci + 1, cj), node(ci + 1, cj + 1), node(ci, cj + 1)
        # counter-clockwise from above -> normals point up
        self.tri = np.concatenate([np.stack([sw, se, ne], 1), np.stack([sw, ne, nw], 1)])  # (n, 3, 3)
        per = int(TILE / GRID)
        self.tile = np.concatenate([np.stack([ci // per, cj // per], 1)] * 2)             # (n, 2)
        self.poly = shapely.polygons(self.tri[:, :, :2])
        # plane z = a*x + b*y + c for each triangle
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


# ---------------------------------------------------------------------------
# Draping: cut polygons by the terrain triangles
# ---------------------------------------------------------------------------
def tile_boxes(mesh: Mesh):
    keys = np.unique(mesh.tile, axis=0)
    boxes = shapely.box(mesh.x0 + keys[:, 0] * TILE, mesh.y0 + keys[:, 1] * TILE,
                        mesh.x0 + (keys[:, 0] + 1) * TILE, mesh.y0 + (keys[:, 1] + 1) * TILE)
    return keys, boxes


def drape(mesh: Mesh, geoms: np.ndarray, lift: float):
    """Yield (source index, tile key, [rings]) where rings = list of (n,3) arrays
    (exterior first), each planar on one terrain triangle."""
    keys, boxes = tile_boxes(mesh)
    gi, bi = shapely.STRtree(boxes).query(geoms, predicate="intersects")
    clipped = shapely.intersection(geoms[gi], boxes[bi])          # big polygons -> per-tile parts
    keep = ~shapely.is_empty(clipped)
    gi, bi, clipped = gi[keep], bi[keep], clipped[keep]

    pi, ti = mesh.tree.query(clipped, predicate="intersects")
    same = (mesh.tile[ti] == keys[bi[pi]]).all(axis=1)             # only this tile's triangles
    pi, ti = pi[same], ti[same]
    shapely.prepare(clipped)
    whole = shapely.covers(clipped[pi], mesh.poly[ti])
    pieces = np.where(whole, mesh.poly[ti], None)
    pieces[~whole] = shapely.intersection(clipped[pi[~whole]], mesh.poly[ti[~whole]])

    out = defaultdict(list)
    for src, tk, t, geom in zip(gi[pi], bi[pi], ti, pieces):
        for part in shapely.get_parts(geom):
            if shapely.get_type_id(part) != 3 or part.area < MIN_PIECE:
                continue
            part = shapely.geometry.polygon.orient(part, 1.0)      # exterior CCW -> faces up
            rings = []
            for ring in [part.exterior, *part.interiors]:
                xy = np.asarray(ring.coords)[:, :2]
                z = mesh.a[t] * xy[:, 0] + mesh.b[t] * xy[:, 1] + mesh.c[t] + lift
                rings.append(np.column_stack([xy, z]))
            out[(int(src), int(tk))].append(rings)
    for (src, tk), polys in out.items():
        yield src, tuple(keys[tk]), polys


# ---------------------------------------------------------------------------
# CityGML writing
# ---------------------------------------------------------------------------
NS = ('xmlns:core="http://www.opengis.net/citygml/2.0" '
      'xmlns:dem="http://www.opengis.net/citygml/relief/2.0" '
      'xmlns:tran="http://www.opengis.net/citygml/transportation/2.0" '
      'xmlns:wtr="http://www.opengis.net/citygml/waterbody/2.0" '
      'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
      'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
      'xmlns:gml="http://www.opengis.net/gml" xmlns:xlink="http://www.w3.org/1999/xlink"')


def _pos(a: np.ndarray) -> str:
    return " ".join(f"{x:.2f} {y:.2f} {z:.2f}" for x, y, z in a)


def _attr(name, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _material(mid: str, rgb, targets: list[str]) -> str:
    tg = "".join(f"<app:target>#{t}</app:target>" for t in targets)
    return (f'<app:appearance><app:Appearance><app:surfaceDataMember><app:X3DMaterial gml:id="{mid}">'
            f"<app:ambientIntensity>0.4</app:ambientIntensity>"
            f"<app:diffuseColor>{rgb[0]} {rgb[1]} {rgb[2]}</app:diffuseColor>"
            f"<app:specularColor>0 0 0</app:specularColor>{tg}"
            f"</app:X3DMaterial></app:surfaceDataMember></app:Appearance></app:appearance>")


def _polygons(prefix: str, polys: list) -> tuple[str, list[str]]:
    ids, parts = [], []
    for k, rings in enumerate(polys):
        pid = f"{prefix}_p{k}"
        ids.append(pid)
        inner = "".join(f"<gml:interior><gml:LinearRing><gml:posList srsDimension=\"3\">{_pos(r)}</gml:posList>"
                        f"</gml:LinearRing></gml:interior>" for r in rings[1:])
        parts.append(f'<gml:surfaceMember><gml:Polygon gml:id="{pid}"><gml:exterior><gml:LinearRing>'
                     f'<gml:posList srsDimension="3">{_pos(rings[0])}</gml:posList></gml:LinearRing>'
                     f"</gml:exterior>{inner}</gml:Polygon></gml:surfaceMember>")
    return "".join(parts), ids


class Writer:
    def __init__(self, path: str, name: str):
        self.path, self.n = path, 0
        self.f = open(path, "w", encoding="utf-8")
        self.f.write(f'<?xml version="1.0" encoding="utf-8"?>\n<core:CityModel {NS}><gml:name>{name}</gml:name>\n')

    def member(self, xml: str):
        self.f.write(f"<core:cityObjectMember>{xml}</core:cityObjectMember>\n")
        self.n += 1

    def close(self):
        self.f.write("</core:CityModel>\n")
        self.f.close()
        print(f"  {os.path.basename(self.path)}: {self.n} objects, {os.path.getsize(self.path) / 1e6:.1f} MB")


def write_relief(mesh: Mesh, cls: np.ndarray, path: str) -> int:
    w = Writer(path, "torino_v2_relief")
    order = np.lexsort((cls.astype(str), mesh.tile[:, 1], mesh.tile[:, 0]))
    tiles = mesh.tile[order]
    starts = np.flatnonzero(np.r_[True, (tiles[1:] != tiles[:-1]).any(axis=1)])
    for s, e in zip(starts, np.r_[starts[1:], len(order)]):
        idx = order[s:e]
        tx, ty = mesh.tile[idx[0]]
        rid = f"relief_{tx}_{ty}"
        comps, mats = [], []
        for c in sorted(set(cls[idx])):
            tri = mesh.tri[idx[cls[idx] == c]]
            sid = f"{rid}_{c}_tin"
            patches = "".join(f'<gml:Triangle><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">'
                              f"{_pos(np.vstack([t, t[:1]]))}</gml:posList></gml:LinearRing></gml:exterior></gml:Triangle>"
                              for t in tri)
            comps.append(f'<dem:reliefComponent><dem:TINRelief gml:id="{rid}_{c}"><gml:name>{c}</gml:name>'
                         f"{_attr('ground_class', c)}<dem:lod>{LOD}</dem:lod><dem:tin>"
                         f'<gml:TriangulatedSurface gml:id="{sid}" srsName="{SRS}" srsDimension="3">'
                         f"<gml:trianglePatches>{patches}</gml:trianglePatches></gml:TriangulatedSurface>"
                         f"</dem:tin></dem:TINRelief></dem:reliefComponent>")
            mats.append((f"{rid}_{c}_mat", GROUND_RGB[c], sid))
        app = "".join(_material(m, rgb, [t]) for m, rgb, t in mats)
        w.member(f'<dem:ReliefFeature gml:id="{rid}"><gml:name>terrain tile {tx} {ty}</gml:name>'
                 f"{_attr('source', 'DTM cim_raster.dtm, %g m mesh' % GRID)}{app}"
                 f"<dem:lod>{LOD}</dem:lod>{''.join(comps)}</dem:ReliefFeature>")
    w.close()
    return w.n


def write_roads(mesh: Mesh, gdf: gpd.GeoDataFrame, path: str) -> int:
    w = Writer(path, "torino_v2_roads")
    for src, (tx, ty), polys in drape(mesh, gdf.geometry.values, ROAD_LIFT):
        r = gdf.iloc[src]
        rid = f"road_{r.kind}_{src}_{tx}_{ty}"
        members, ids = _polygons(rid, polys)
        ped = r.kind == "ped"
        fn = "pedestrian area" if ped else str(r.zone)
        w.member(f'<tran:Road gml:id="{rid}"><gml:name>{escape(fn)}</gml:name>'
                 f"{_attr('bdtre_oid', r.oid)}{_attr('bdtre_uuid', r.uuid)}{_attr('bdtre_class', 'AC_PED' if ped else 'AC_VEI')}"
                 f"{_attr('position', r.seat)}{_attr('source', SOURCE)}"
                 f"{_material(rid + '_mat', PEDESTRIAN_RGB if ped else ROAD_RGB, ids)}"
                 f"<tran:function>{escape(fn)}</tran:function>"
                 f'<tran:trafficArea><tran:TrafficArea gml:id="{rid}_ta"><tran:function>{escape(fn)}</tran:function>'
                 f"<tran:surfaceMaterial>{escape(str(r.surface))}</tran:surfaceMaterial>"
                 f'<tran:lod{LOD}MultiSurface><gml:MultiSurface gml:id="{rid}_ms" srsName="{SRS}" srsDimension="3">'
                 f"{members}</gml:MultiSurface></tran:lod{LOD}MultiSurface></tran:TrafficArea></tran:trafficArea>"
                 f"</tran:Road>")
    w.close()
    return w.n


def write_water(mesh: Mesh, gdf: gpd.GeoDataFrame, path: str) -> int:
    w = Writer(path, "torino_v2_water")
    for src, (tx, ty), polys in drape(mesh, gdf.geometry.values, WATER_LIFT):
        r = gdf.iloc[src]
        wid = f"water_{r.kind}_{src}_{tx}_{ty}"
        members, ids = _polygons(wid, polys)
        name = r["name"] if isinstance(r["name"], str) and r["name"] not in ("S.N.", "") else r.cls
        w.member(f'<wtr:WaterBody gml:id="{wid}"><gml:name>{escape(name)}</gml:name>'
                 f"{_attr('bdtre_oid', r.oid)}{_attr('bdtre_uuid', r.uuid)}{_attr('source', SOURCE)}"
                 f"{_material(wid + '_mat', WATER_RGB, ids)}"
                 f"<wtr:class>{r.cls}</wtr:class>"
                 f'<wtr:boundedBy><wtr:WaterSurface gml:id="{wid}_ws"><wtr:lod{LOD}Surface>'
                 f'<gml:CompositeSurface gml:id="{wid}_cs" srsName="{SRS}" srsDimension="3">{members}'
                 f"</gml:CompositeSurface></wtr:lod{LOD}Surface></wtr:WaterSurface></wtr:boundedBy></wtr:WaterBody>")
    w.close()
    return w.n


# ---------------------------------------------------------------------------
# BDTRE layers
# ---------------------------------------------------------------------------
def read(layer: str, bbox=None) -> gpd.GeoDataFrame:
    g = gpd.read_file(GPKG, layer=layer, bbox=bbox)
    g = g[g.geometry.notna() & ~g.geometry.is_empty].copy()
    g["geometry"] = shapely.make_valid(g.geometry.values)
    return g.explode(index_parts=False).loc[lambda d: d.geom_type == "Polygon"].reset_index(drop=True)


def load_roads(bbox) -> gpd.GeoDataFrame:
    v = read("v_ac_vei", bbox)
    v = v[v.ac_vei_sed != "in galleria"]            # tunnels are underground
    v = v.assign(kind="vei", zone=v.ac_vei_zon, surface=v.ac_vei_fon, seat=v.ac_vei_sed)
    p = read("v_ac_ped", bbox)
    p = p.assign(kind="ped", zone=p.ac_ped_zon, surface=p.ac_ped_fon, seat=p.ac_ped_sed)
    cols = ["oid", "uuid", "kind", "zone", "surface", "seat", "geometry"]
    return gpd.GeoDataFrame(np.vstack([v[cols].values, p[cols].values]), columns=cols, geometry="geometry", crs=v.crs)


def load_water(bbox) -> gpd.GeoDataFrame:
    parts = []
    for layer, kind, cls, name_col in (("v_ab_cda_vert", "river", "watercourse", "nome"),
                                       ("v_sp_acq_vert", "lake", "standing water", "sp_acq_nom"),
                                       ("v_invaso_vert", "basin", "reservoir", "invaso_nom")):
        g = read(layer, bbox)
        parts.append(g.assign(kind=kind, cls=cls, name=g[name_col])[["oid", "uuid", "kind", "cls", "name", "geometry"]])
    cols = parts[0].columns
    return gpd.GeoDataFrame(np.vstack([p.values for p in parts]), columns=cols, geometry="geometry", crs=parts[0].crs)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("XMIN", "YMIN", "XMAX", "YMAX"),
                    help="only build this EPSG:32632 window (for tests)")
    ap.add_argument("--out", default=HERE)
    a = ap.parse_args()
    bbox = tuple(a.bbox) if a.bbox else None
    os.makedirs(a.out, exist_ok=True)

    muni = gpd.read_file(GPKG, layer="v_limi_comuni_piem")
    boundary = muni.geometry.iloc[muni.area.argmax()]              # the municipality polygon
    print("loading DTM ...")
    mesh = Mesh(load_dtm(), boundary, bbox)
    print(f"terrain: {len(mesh.tri):,} triangles, {len(np.unique(mesh.tile, axis=0)):,} tiles, "
          f"z {mesh.tri[:, :, 2].min():.1f}..{mesh.tri[:, :, 2].max():.1f} m")

    cls = mesh.classify({k: read(v, bbox).geometry.values for k, v in
                         (("forest", "v_bosco"), ("green", "v_ar_vrd"), ("agriculture", "v_cl_agr"))})
    print("ground classes:", {c: int((cls == c).sum()) for c in GROUND_RGB})
    write_relief(mesh, cls, os.path.join(a.out, "torino_v2_relief.gml"))
    write_roads(mesh, load_roads(bbox), os.path.join(a.out, "torino_v2_roads.gml"))
    write_water(mesh, load_water(bbox), os.path.join(a.out, "torino_v2_water.gml"))


if __name__ == "__main__":
    main()
