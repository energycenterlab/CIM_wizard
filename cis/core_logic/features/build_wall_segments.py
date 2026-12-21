import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from ._wall_geometry import building_levels


def build_wall_segments(buildings: pd.DataFrame, min_edge_m: float = 0.5) -> gpd.GeoDataFrame:
    """One row per footprint edge: an EPSG:32632 line with its outward azimuth and ground/eave z.

    Footprints are normalised (clockwise exterior, counter-clockwise courtyards), so the outside
    of every wall is on the left of its line. Edges shorter than `min_edge_m` are dropped.
    Columns: building_id, wall_id, z_ground, z_eave, is_courtyard, length_m, azimuth_deg, geometry.
    """
    z_ground, z_eave = building_levels(buildings)
    parts = gpd.GeoDataFrame(
        {"building_id": buildings["building_id"].to_numpy(), "z_ground": z_ground, "z_eave": z_eave},
        geometry=gpd.GeoSeries(buildings["lod0_footprint_32632"].to_numpy(), crs="EPSG:32632"),
    )
    parts = parts.explode(index_parts=False).reset_index(drop=True)
    parts = parts[
        parts.geometry.geom_type.eq("Polygon")
        & parts["z_ground"].notna()
        & parts["z_eave"].notna()
        & (parts["z_eave"] > parts["z_ground"])
    ].reset_index(drop=True)

    polygons = shapely.normalize(parts.geometry.to_numpy())
    rings, ring_part = shapely.get_rings(polygons, return_index=True)
    ring_is_hole = pd.Series(ring_part).groupby(ring_part).cumcount().to_numpy() > 0

    coords, coord_ring = shapely.get_coordinates(rings, return_index=True)
    same_ring = coord_ring[:-1] == coord_ring[1:]
    start = coords[:-1][same_ring]
    end = coords[1:][same_ring]
    ring_index = coord_ring[:-1][same_ring]
    part_index = ring_part[ring_index]

    dx = end[:, 0] - start[:, 0]
    dy = end[:, 1] - start[:, 1]
    length = np.hypot(dx, dy)
    keep = length >= min_edge_m

    walls = gpd.GeoDataFrame(
        {
            "building_id": parts["building_id"].to_numpy()[part_index[keep]],
            "z_ground": parts["z_ground"].to_numpy()[part_index[keep]],
            "z_eave": parts["z_eave"].to_numpy()[part_index[keep]],
            "is_courtyard": ring_is_hole[ring_index[keep]],
            "length_m": length[keep],
            # outward normal is the left of the edge: (-dy, dx); azimuth clockwise from north
            "azimuth_deg": np.degrees(np.arctan2(-dy[keep], dx[keep])) % 360,
        },
        geometry=shapely.linestrings(np.stack([start[keep], end[keep]], axis=1)),
        crs="EPSG:32632",
    )
    walls.insert(1, "wall_id", walls.groupby("building_id").cumcount().to_numpy())
    return walls
