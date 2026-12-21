import math

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon

from ._wall_geometry import vertical_polygon

CRS = "EPSG:32632"
WALL_WINDOW_RATIO = 0.20


def _azimuth(start: np.ndarray, end: np.ndarray, outward_to_the_right: bool) -> float:
    dx = float(end[0] - start[0])
    dy = float(end[1] - start[1])
    east, north = (dy, -dx) if outward_to_the_right else (-dy, dx)
    return math.degrees(math.atan2(east, north)) % 360.0


def _wall(start: np.ndarray, end: np.ndarray, height: float) -> Polygon:
    top_end = end.copy()
    top_start = start.copy()
    top_end[2] = end[2] + height
    top_start[2] = start[2] + height
    return Polygon([start, end, top_end, top_start])


def _raised(polygon: Polygon, height: float) -> Polygon:
    coordinates = shapely.get_coordinates(polygon, include_z=True)
    coordinates[:, 2] += height
    return shapely.set_coordinates(polygon, coordinates)


def _walls(building_id, ring, height, construction_id, u_value, outward_to_the_right):
    coordinates = shapely.get_coordinates(ring, include_z=True)
    rows = []
    index = 0
    for start, end in zip(coordinates[:-1], coordinates[1:]):
        length = math.hypot(float(end[0] - start[0]), float(end[1] - start[1]))
        if length < 1e-6:
            continue
        rows.append({
            "building_id": building_id,
            "surface_id": f"b_{building_id}_wall_{index}",
            "surface_type": "WallSurface",
            "construction_id": construction_id,
            "u_value": u_value,
            "azimuth_deg": _azimuth(start, end, outward_to_the_right),
            "inclination_deg": 90.0,
            "opening_ratio": WALL_WINDOW_RATIO,
            "area_m2": length * float(height),
            "is_adiabatic": False,
            "geometry": _wall(start, end, float(height)),
        })
        index += 1
    return rows


def _unique_surface_ids(surfaces: gpd.GeoDataFrame) -> pd.Series:
    counts: dict[str, int] = {}
    unique = []
    for surface_id in surfaces["surface_id"]:
        seen = counts.get(surface_id, 0)
        counts[surface_id] = seen + 1
        unique.append(surface_id if seen == 0 else f"{surface_id}_hole_{seen}")
    return pd.Series(unique, index=surfaces.index)


def _classified_walls(building, pieces, wall_id, u_wall, window_area) -> list[dict]:
    """Wall surfaces from `classify_wall_exposure` pieces: party walls adiabatic, opening ratio per piece."""
    rows = []
    for piece in pieces.itertuples(index=False):
        area = float(piece.area_m2)
        if piece.surface_id in window_area and area > 0:
            ratio = min(window_area[piece.surface_id] / area, 1.0)
        else:
            ratio = float(piece.opening_ratio)
        rows.append({
            "building_id": building.building_id,
            "surface_id": piece.surface_id,
            "surface_type": "WallSurface",
            "construction_id": wall_id,
            "u_value": u_wall,
            "azimuth_deg": float(piece.azimuth_deg),
            "inclination_deg": 90.0,
            "opening_ratio": ratio,
            "area_m2": area,
            "is_adiabatic": bool(piece.is_adiabatic),
            "geometry": vertical_polygon(piece.geometry, float(piece.z_bottom), float(piece.z_top)),
        })
    return rows


def _roof_faces(building, faces, roof_id, wall_id, u_roof, u_wall) -> list[dict]:
    """Roof surfaces from `build_rectangle_roofs`; gable-end triangles become wall surfaces."""
    rows = []
    for face in faces.itertuples(index=False):
        is_end = face.roof_type == "gable_end"
        rows.append({
            "building_id": building.building_id,
            "surface_id": face.surface_id,
            "surface_type": "WallSurface" if is_end else "RoofSurface",
            "construction_id": wall_id if is_end else roof_id,
            "u_value": u_wall if is_end else u_roof,
            "azimuth_deg": float(face.azimuth_deg),
            "inclination_deg": float(face.inclination_deg),
            "opening_ratio": 0.0,
            "area_m2": float(face.area_m2),
            "is_adiabatic": False,
            "geometry": face.geometry,
        })
    return rows


def build_lod2_surfaces(
    buildings: pd.DataFrame,
    wall_classes: gpd.GeoDataFrame | None = None,
    roofs: gpd.GeoDataFrame | None = None,
    openings: gpd.GeoDataFrame | None = None,
) -> gpd.GeoDataFrame:
    """Ground, wall and roof 3D polygons in EPSG:32632, one row per surface.

    By default every footprint edge is one wall (opening ratio 0.20, not adiabatic) and the roof
    is the footprint raised to the building height. Optional inputs refine that per building:
    - `wall_classes` (`classify_wall_exposure`): one wall surface per classified piece, with
      `is_adiabatic` for party walls and the class opening ratio;
    - `roofs` (`build_rectangle_roofs`): gable or flat roof faces (gable ends as walls);
    - `openings` (`generate_facade_openings`): the opening ratio of each wall surface becomes its
      real window area / wall area.
    """
    arch_col = "building_architype" if "building_architype" in buildings.columns else "tabula_archetype"
    pieces_of = dict(tuple(wall_classes.groupby("building_id"))) if wall_classes is not None else {}
    roofs_of = dict(tuple(roofs.groupby("building_id"))) if roofs is not None else {}
    window_area: dict[str, float] = {}
    if openings is not None and len(openings):
        windows = openings.loc[openings["wall_class"].eq("exposed_opening")]
        window_area = windows.groupby("surface_id")["area_m2"].sum().to_dict()
    records = []
    heights = pd.to_numeric(buildings["building_height_m"], errors="coerce").to_numpy()
    for building, height in zip(buildings.itertuples(index=False), heights):
        footprint = building.lod0_3d_footprint_32632
        if footprint is None or footprint.is_empty:
            continue
        archetype = getattr(building, arch_col, None)
        ground_id = None if pd.isna(archetype) else f"{archetype}_floor"
        wall_id = None if pd.isna(archetype) else f"{archetype}_wall"
        roof_id = None if pd.isna(archetype) else f"{archetype}_roof"
        u_wall = getattr(building, "u_wall", np.nan)
        u_roof = getattr(building, "u_roof", np.nan)
        records.append({
            "building_id": building.building_id,
            "surface_id": f"b_{building.building_id}_ground",
            "surface_type": "GroundSurface",
            "construction_id": ground_id,
            "u_value": getattr(building, "u_floor", np.nan),
            "azimuth_deg": -1.0,
            "inclination_deg": 180.0,
            "opening_ratio": 0.0,
            "area_m2": float(shapely.force_2d(footprint).area),
            "is_adiabatic": False,
            "geometry": footprint,
        })
        if not np.isfinite(height) or height <= 0:
            continue
        pieces = pieces_of.get(building.building_id)
        if pieces is not None and len(pieces):
            records.extend(_classified_walls(building, pieces, wall_id, u_wall, window_area))
        else:
            shell = shapely.get_exterior_ring(footprint)
            records.extend(_walls(building.building_id, shell, height, wall_id, u_wall, True))
            for hole in footprint.interiors:
                records.extend(_walls(building.building_id, hole, height, wall_id, u_wall, False))
        faces = roofs_of.get(building.building_id)
        if faces is not None and len(faces):
            records.extend(_roof_faces(building, faces, roof_id, wall_id, u_roof, u_wall))
            continue
        records.append({
            "building_id": building.building_id,
            "surface_id": f"b_{building.building_id}_roof",
            "surface_type": "RoofSurface",
            "construction_id": roof_id,
            "u_value": u_roof,
            "azimuth_deg": -1.0,
            "inclination_deg": 0.0,
            "opening_ratio": 0.0,
            "area_m2": float(shapely.force_2d(footprint).area),
            "is_adiabatic": False,
            "geometry": _raised(footprint, float(height)),
        })
    surfaces = gpd.GeoDataFrame(records, geometry="geometry", crs=CRS)
    if len(surfaces):
        surfaces["surface_id"] = _unique_surface_ids(surfaces)
    return surfaces
