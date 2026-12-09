"""5 m raster layers and the road network for one area of Torino, from public services.

Facts measured against the services in December 2026:

- DTM: Regione Piemonte, Ripresa aerea ICE 2009-2011, LiDAR DTM 5 m. WCS 1.0.0, coverage
  ``DTM``, format ``GEOTIFF_16`` (float32 metres, nodata -99). Native cell edges fall on
  multiples of 5 m in EPSG:32632, so a grid snapped to 5 m is read without resampling.
  The ICE 2009-2011 DSM is catalogued but not served, so the DSM here is composed.
- Buildings: Torino DBGT, WFS ``Edificato`` (EPSG:3003). ``qt_gronda`` is the eave
  elevation, ``qt_suolo`` the ground elevation, ``altezza_edificio`` their difference.
- Trees: Torino street-tree inventory, WFS ``AlberatePt`` (EPSG:3003). ``altezza``,
  ``altezza_impalcato`` (crown base), ``diametro_medio_chioma`` and ``descr_specie``.
  Private trees are not in the inventory.
- Water, road areas, road centrelines, gardens, woods and open anthropized areas: BDTRE WFS
  (EPSG:32632). This MapServer returns at most 1000 features per request, so requests are
  tiled and repeats dropped on ``uuid``.

Rasters are EPSG:32632 because the cells are 5 m. Vectors written out are EPSG:4326.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import requests
from rasterio import features
from rasterio.io import MemoryFile
from rasterio.transform import Affine
import shapely
from shapely.geometry import box

DTM_WCS_URL = (
    "https://geomap.reteunitaria.piemonte.it/ws/taims/rp-01/taimsdtmwcs/wcs_ice_2009_2011_dtm"
)
DBGT_WFS_URL = (
    "https://geomap.reteunitaria.piemonte.it/ws/siccms/coto-01/wfsg01/wfs_sicc140_edificato_dbgt"
)
TREES_WFS_URL = (
    "https://geomap.reteunitaria.piemonte.it/ws/siccms/coto-01/wfsg01/wfs_sicc11_alberate"
)
BDTRE_WFS_URL = "https://geoservices.csi.it/ms/wfs/taims/rp-01/taimswfs/"

METRIC_EPSG = 32632
NODATA = -9999.0

# Land-cover codes. 1-7 follow the UMEP/SOLWEIG land-cover classes.
# 8 and 0 are kept apart because no source says what their surface is.
LAND_COVER = {
    0: "no source maps this cell",
    1: "paved: road area (BDTRE ac_vei, ar_vms)",
    2: "building (Torino DBGT Edificato)",
    3: "evergreen tree crown (street-tree inventory)",
    4: "deciduous tree crown (street-tree inventory) or broadleaf wood (BDTRE bosco)",
    5: "grass / garden (BDTRE ar_vrd)",
    6: "bare soil (BDTRE a_pveg)",
    7: "water (BDTRE ab_cda)",
    8: "open anthropized area, surface not recorded (BDTRE aatt)",
}

# Genera that keep their leaves, as they occur in the Torino inventory. Two genera are
# split by species: Magnolia grandiflora and Ligustrum lucidum are evergreen, the rest
# of their genus in the inventory is deciduous.
EVERGREEN_GENERA = {
    "Abies", "Calocedrus", "Cedrus", "Chamaecyparis", "Cryptomeria", "Cupressus",
    "Eriobotrya", "Ilex", "Juniperus", "Laurus", "Osmanthus", "Picea", "Pinus",
    "Taxus", "Thuja", "Trachycarpus",
}
EVERGREEN_SPECIES = {"Magnolia grandiflora", "Ligustrum lucidum"}

# A published tree height above this is treated as not published (two trees in the centre read 85 m and 100 m).
MAX_TREE_HEIGHT_M = 50.0


@dataclass(frozen=True)
class Grid:
    """A north-up raster grid in a metric CRS. (x0, y1) is the top-left corner."""

    x0: float
    y1: float
    nx: int
    ny: int
    cell: float = 5.0
    epsg: int = METRIC_EPSG

    @property
    def transform(self) -> Affine:
        return Affine(self.cell, 0.0, self.x0, 0.0, -self.cell, self.y1)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y1 - self.ny * self.cell, self.x0 + self.nx * self.cell, self.y1)


def grid_around(aoi: gpd.GeoDataFrame, cell: float = 5.0) -> Grid:
    """Smallest grid with edges on multiples of `cell` metres that covers the area."""
    min_x, min_y, max_x, max_y = aoi.to_crs(METRIC_EPSG).total_bounds
    x0 = np.floor(min_x / cell) * cell
    y0 = np.floor(min_y / cell) * cell
    x1 = np.ceil(max_x / cell) * cell
    y1 = np.ceil(max_y / cell) * cell
    return Grid(x0=float(x0), y1=float(y1), nx=int((x1 - x0) / cell), ny=int((y1 - y0) / cell), cell=cell)


def fetch_wfs(
    url: str,
    type_name: str,
    bounds: tuple[float, float, float, float],
    epsg: int,
    send_srs: bool,
    tile_m: float = 600.0,
) -> gpd.GeoDataFrame:
    """GetFeature over `bounds` (in `epsg`), split into tiles so no request hits the cap."""
    min_x, min_y, max_x, max_y = bounds
    frames = []
    for tx in np.arange(min_x, max_x, tile_m):
        for ty in np.arange(min_y, max_y, tile_m):
            tile = (tx, ty, min(tx + tile_m, max_x), min(ty + tile_m, max_y))
            params = {
                "service": "WFS",
                "version": "1.0.0",
                "request": "GetFeature",
                "typeName": type_name,
                "BBOX": ",".join(f"{v:.2f}" for v in tile),
                "outputFormat": "geojson",
            }
            if send_srs:
                params["srsName"] = f"EPSG:{epsg}"
            response = requests.get(url, params=params, timeout=600)
            # MapServer labels the body ISO-8859-1, but the bytes are UTF-8.
            payload = json.loads(response.content.decode("utf-8"))
            frame = gpd.GeoDataFrame.from_features(payload["features"], crs=epsg)
            print(f"  {type_name} tile {len(frame)} features")
            frames.append(frame)
    merged = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=epsg)
    if "uuid" in merged.columns:
        merged = merged.drop_duplicates(subset="uuid")
    else:
        merged = merged[~merged.geometry.to_wkb().duplicated()]
    return merged.to_crs(METRIC_EPSG).reset_index(drop=True)


def fetch_dtm(grid: Grid) -> np.ndarray:
    """ICE 2009-2011 LiDAR DTM on `grid`, NODATA where the service has none."""
    params = {
        "service": "WCS",
        "version": "1.0.0",
        "request": "GetCoverage",
        "coverage": "DTM",
        "crs": f"EPSG:{grid.epsg}",
        "bbox": ",".join(f"{v:.2f}" for v in grid.bounds),
        "resx": str(grid.cell),
        "resy": str(grid.cell),
        "format": "GEOTIFF_16",
        "interpolation": "nearest neighbor",
    }
    response = requests.get(DTM_WCS_URL, params=params, timeout=600)
    with MemoryFile(response.content) as memory, memory.open() as source:
        dtm = source.read(1).astype("float32")
        print(f"  DTM {source.width}x{source.height}, origin {source.transform.c}, {source.transform.f}")
        dtm[dtm == source.nodata] = NODATA
    return dtm


def burn(shapes: gpd.GeoDataFrame, values: np.ndarray, grid: Grid, fill: float, dtype: str) -> np.ndarray:
    """Rasterize by cell centre; a later row overwrites an earlier one."""
    pairs = list(zip(shapes.geometry, values))
    if not pairs:
        return np.full((grid.ny, grid.nx), fill, dtype=dtype)
    return features.rasterize(
        pairs, out_shape=(grid.ny, grid.nx), transform=grid.transform, fill=fill, dtype=dtype
    )


def tree_crowns(trees: gpd.GeoDataFrame, cell: float) -> gpd.GeoDataFrame:
    """One crown polygon per tree, with its heights and leaf type.

    A tree without a published crown diameter gets a square of one cell around its trunk:
    it marks the cell the tree stands in and claims no crown size.
    """
    crowns = trees.copy()
    height = pd.to_numeric(crowns["altezza"], errors="coerce")
    crowns["height_m"] = height.where(height <= MAX_TREE_HEIGHT_M)
    crowns["crown_base_m"] = pd.to_numeric(crowns["altezza_impalcato"], errors="coerce")
    diameter = pd.to_numeric(crowns["diametro_medio_chioma"], errors="coerce")
    crowns["crown_diameter_m"] = diameter

    species = crowns["descr_specie"].fillna("")
    genus = species.str.split().str[0]
    binomial = species.str.split().str[:2].str.join(" ")
    evergreen = genus.isin(EVERGREEN_GENERA) | binomial.isin(EVERGREEN_SPECIES)
    crowns["leaf_type"] = np.where(evergreen, "evergreen", "deciduous")

    has_crown = diameter.notna()
    circles = crowns.geometry[has_crown].buffer(diameter[has_crown] / 2.0, quad_segs=4)
    trunk_cells = crowns.geometry[~has_crown].buffer(cell / 2.0, cap_style="square")
    crowns["geometry"] = pd.concat([circles, trunk_cells]).sort_index()
    return crowns


def canopy_layers(crowns: gpd.GeoDataFrame, woods: gpd.GeoDataFrame, grid: Grid) -> tuple[np.ndarray, np.ndarray]:
    """Canopy height and crown-base height above ground (m), 0 where no tree.

    Overlapping crowns keep the tallest published value. Cells covered only by a tree or a
    wood without a published height are NODATA, not 0.
    """
    canopy = np.zeros((grid.ny, grid.nx), dtype="float32")
    trunk = np.zeros((grid.ny, grid.nx), dtype="float32")

    unknown = burn(woods, np.ones(len(woods)), grid, 0, "uint8")
    no_height = crowns[crowns["height_m"].isna()]
    unknown = np.maximum(unknown, burn(no_height, np.ones(len(no_height)), grid, 0, "uint8"))

    known = crowns[crowns["height_m"].notna()].sort_values("height_m")
    canopy_known = burn(known, known["height_m"].to_numpy(), grid, 0, "float32")
    base = known["crown_base_m"].fillna(NODATA).to_numpy()
    trunk_known = burn(known, base, grid, 0, "float32")

    canopy = np.where(canopy_known > 0, canopy_known, np.where(unknown == 1, NODATA, 0)).astype("float32")
    trunk = np.where(canopy_known > 0, trunk_known, np.where(unknown == 1, NODATA, 0)).astype("float32")
    return canopy, trunk


def land_cover(layers: dict[str, gpd.GeoDataFrame], crowns: gpd.GeoDataFrame, grid: Grid) -> np.ndarray:
    """One code per cell from LAND_COVER. Burn order sets priority: the last burn wins."""
    cover = np.zeros((grid.ny, grid.nx), dtype="uint8")
    roads = layers["road_areas"]
    on_bridge = roads["ac_vei_sed"].fillna("").str.contains("ponte")
    ordered = [
        (layers["open_areas"], 8),
        (roads[~on_bridge], 1),
        (layers["track_areas"], 1),
        (layers["bare_soil"], 6),
        (layers["gardens"], 5),
        (layers["water"], 7),
        (roads[on_bridge], 1),
        (layers["woods"], 4),
        (crowns[crowns["leaf_type"] == "deciduous"], 4),
        (crowns[crowns["leaf_type"] == "evergreen"], 3),
        (layers["buildings"], 2),
    ]
    for shapes, code in ordered:
        mask = burn(shapes, np.ones(len(shapes)), grid, 0, "uint8")
        cover[mask == 1] = code
    return cover


def surface_model(dtm: np.ndarray, buildings: gpd.GeoDataFrame, canopy: np.ndarray, grid: Grid) -> np.ndarray:
    """Composed DSM: DTM, raised to the DBGT eave elevation on buildings and by the
    published canopy height on trees. NODATA where a tree height is not published.

    Pitched roofs stand at their eave, so ridges are under-represented.
    """
    roofs = buildings[pd.to_numeric(buildings["qt_gronda"], errors="coerce").notna()]
    roofs = roofs.assign(eave=pd.to_numeric(roofs["qt_gronda"])).sort_values("eave")
    eave = burn(roofs, roofs["eave"].to_numpy(), grid, NODATA, "float32")
    footprint = burn(buildings, np.ones(len(buildings)), grid, 0, "uint8")

    dsm = dtm.copy()
    on_tree = canopy > 0
    dsm[on_tree] = dtm[on_tree] + canopy[on_tree]
    dsm[canopy == NODATA] = NODATA
    dsm[eave != NODATA] = np.maximum(eave[eave != NODATA], dtm[eave != NODATA])
    no_eave = (footprint == 1) & (eave == NODATA)
    dsm[no_eave] = NODATA
    dsm[dtm == NODATA] = NODATA
    return dsm


def road_network(elements: gpd.GeoDataFrame, aoi: gpd.GeoDataFrame) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """BDTRE road elements clipped to the area, and their end nodes.

    Edges are cut at the area boundary; a node created by that cut has degree 1 and
    `on_boundary` True. Coordinates are matched at 1 cm in EPSG:32632.
    """
    area = aoi.to_crs(METRIC_EPSG)
    edges = gpd.clip(elements, area).explode(index_parts=False).reset_index(drop=True)
    edges = edges[edges.geom_type == "LineString"].copy()
    edges["length_m"] = edges.length.round(2)

    lines = edges.geometry.to_numpy()
    starts = shapely.get_coordinates(shapely.get_point(lines, 0))
    ends = shapely.get_coordinates(shapely.get_point(lines, -1))
    both = np.round(np.vstack([starts, ends]), 2)
    unique_xy, node_of = np.unique(both, axis=0, return_inverse=True)
    node_of = node_of.ravel()
    edges["from_node"] = node_of[: len(edges)]
    edges["to_node"] = node_of[len(edges):]

    nodes = gpd.GeoDataFrame(
        {"node_id": np.arange(len(unique_xy))},
        geometry=shapely.points(unique_xy),
        crs=METRIC_EPSG,
    )
    nodes["degree"] = np.bincount(node_of, minlength=len(unique_xy))
    boundary = area.geometry.iloc[0].boundary
    nodes["on_boundary"] = nodes.distance(boundary) < 0.05
    return edges.to_crs(4326), nodes.to_crs(4326)


def write_raster(path: Path, array: np.ndarray, grid: Grid, nodata: float | None) -> None:
    """GeoTIFF, deflate-compressed, one band."""
    profile = {
        "driver": "GTiff",
        "height": grid.ny,
        "width": grid.nx,
        "count": 1,
        "dtype": array.dtype.name,
        "crs": f"EPSG:{grid.epsg}",
        "transform": grid.transform,
        "compress": "deflate",
        "nodata": nodata,
    }
    with rasterio.open(path, "w", **profile) as target:
        target.write(array, 1)


def build_area(aoi_path: Path, out_dir: Path) -> None:
    """Fetch every source for the area, build the 5 m layers and the road network."""
    out_dir.mkdir(parents=True, exist_ok=True)
    aoi = gpd.read_file(aoi_path).to_crs(4326)
    area = aoi.to_crs(METRIC_EPSG)
    grid = grid_around(aoi)
    print(f"grid {grid.nx} x {grid.ny} cells of {grid.cell} m, bounds {grid.bounds}")

    pad = 60.0  # crowns and footprints that start outside the grid still reach into it
    metric_bounds = box(*grid.bounds).buffer(pad, join_style="mitre").bounds
    bounds_3003 = gpd.GeoSeries([box(*metric_bounds)], crs=METRIC_EPSG).to_crs(3003).total_bounds

    print("fetching")
    buildings = fetch_wfs(DBGT_WFS_URL, "Edificato", tuple(bounds_3003), 3003, send_srs=False)
    trees = fetch_wfs(TREES_WFS_URL, "AlberatePt", tuple(bounds_3003), 3003, send_srs=False)
    layers = {
        "buildings": buildings,
        "water": fetch_wfs(BDTRE_WFS_URL + "bdtre_idro", "ms:ab_cda", metric_bounds, METRIC_EPSG, True),
        "road_areas": fetch_wfs(BDTRE_WFS_URL + "bdtre_viab", "ms:ac_vei", metric_bounds, METRIC_EPSG, True),
        "track_areas": fetch_wfs(BDTRE_WFS_URL + "bdtre_viab", "ms:ar_vms", metric_bounds, METRIC_EPSG, True),
        "gardens": fetch_wfs(BDTRE_WFS_URL + "bdtre_veg", "ms:ar_vrd", metric_bounds, METRIC_EPSG, True),
        "woods": fetch_wfs(BDTRE_WFS_URL + "bdtre_veg", "ms:bosco", metric_bounds, METRIC_EPSG, True),
        "bare_soil": fetch_wfs(BDTRE_WFS_URL + "bdtre_veg", "ms:a_pveg", metric_bounds, METRIC_EPSG, True),
        "open_areas": fetch_wfs(BDTRE_WFS_URL + "bdtre_imm", "ms:aatt", metric_bounds, METRIC_EPSG, True),
    }
    road_elements = fetch_wfs(BDTRE_WFS_URL + "bdtre_viab", "ms:el_str", metric_bounds, METRIC_EPSG, True)

    print("building layers")
    inside = burn(area, np.ones(1), grid, 0, "uint8")
    dtm = fetch_dtm(grid)
    crowns = tree_crowns(trees, grid.cell)
    crowns = crowns[crowns.intersects(box(*grid.bounds))]
    canopy, trunk = canopy_layers(crowns, layers["woods"], grid)
    cover = land_cover(layers, crowns, grid)
    dsm = surface_model(dtm, buildings, canopy, grid)
    edges, nodes = road_network(road_elements, aoi)

    write_raster(out_dir / "aoi_mask_5m.tif", inside, grid, None)
    write_raster(out_dir / "dtm_5m.tif", dtm, grid, NODATA)
    write_raster(out_dir / "dsm_5m.tif", dsm, grid, NODATA)
    write_raster(out_dir / "vegetation_canopy_height_5m.tif", canopy, grid, NODATA)
    write_raster(out_dir / "vegetation_crown_base_5m.tif", trunk, grid, NODATA)
    write_raster(out_dir / "landcover_5m.tif", cover, grid, None)
    aoi.to_file(out_dir / "aoi.geojson", driver="GeoJSON")
    (out_dir / "road_network.gpkg").unlink(missing_ok=True)
    (out_dir / "tree_crowns.gpkg").unlink(missing_ok=True)
    edges.to_file(out_dir / "road_network.gpkg", layer="edges", driver="GPKG")
    nodes.to_file(out_dir / "road_network.gpkg", layer="nodes", driver="GPKG")
    crowns.to_crs(4326).to_file(out_dir / "tree_crowns.gpkg", driver="GPKG")

    # Summary inside the area only.
    cells = inside == 1
    cell_m2 = grid.cell * grid.cell
    print(f"area {area.area.iloc[0] / 1e4:.1f} ha, {cells.sum()} cells inside")
    for code, label in LAND_COVER.items():
        share = (cover[cells] == code).mean() * 100
        print(f"  {code} {label}: {(cover[cells] == code).sum() * cell_m2 / 1e4:.1f} ha ({share:.1f}%)")
    print(f"  DTM range {dtm[cells & (dtm != NODATA)].min():.2f} to {dtm[cells & (dtm != NODATA)].max():.2f} m")
    print(f"  DSM NODATA cells inside: {(cells & (dsm == NODATA)).sum()}")
    print(f"  canopy cells with height: {(cells & (canopy > 0)).sum()}, without: {(cells & (canopy == NODATA)).sum()}")
    print(f"  road edges {len(edges)}, {edges['length_m'].sum() / 1000:.2f} km, nodes {len(nodes)}")


if __name__ == "__main__":
    here = Path(__file__).parent
    build_area(here / "torino_express_area" / "aoi.geojson", here / "torino_express_area")
