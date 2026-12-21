import pandas as pd

from .extrude_storey_points import BASEMENT_HEIGHT_M, LEVEL_SPAN
from .parse_floor_count import parse_floor_count


def assign_storey_surfaces(
    buildings: pd.DataFrame,
    basement_height_m: float = BASEMENT_HEIGHT_M,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Thermal zones and storey surfaces referencing snapped 3D `point_ids`."""
    floor_count = parse_floor_count(buildings["floor_count_raw"])
    zones = []
    surfaces = []
    for building, n_floors in zip(buildings.itertuples(index=False), floor_count):
        if pd.isna(n_floors) or int(n_floors) < 1 or pd.isna(building.building_height_m):
            continue
        n_floors = int(n_floors)
        if float(building.building_height_m) <= 0:
            continue
        storey_height = float(building.building_height_m) / n_floors
        ground = float(building.ground_elevation_m) if pd.notna(building.ground_elevation_m) else 0.0
        levels = [-basement_height_m] + [index * storey_height for index in range(n_floors + 1)]

        def point_at(footprint_point_id, level_index):
            return int(footprint_point_id) * int(LEVEL_SPAN) + level_index

        for storey_index in range(n_floors + 1):
            if storey_index == 0:
                usage, label = "non_residential_storage", "B"
            elif storey_index == 1:
                usage, label = "commercial", "G"
            else:
                usage, label = "residential", f"F{storey_index - 1}"
            zone_id = f"{building.building_id}__{label}"
            zones.append({
                "building_id": building.building_id,
                "thermal_zone_id": zone_id,
                "usage": usage,
                "storey_label": label,
                "z_min": ground + levels[storey_index],
                "z_max": ground + levels[storey_index + 1],
            })
            for ring in building.footprint_rings:
                level_ids = [point_at(point_id, storey_index) for point_id in ring]
                above_ids = [point_at(point_id, storey_index + 1) for point_id in ring]
                for edge in range(len(ring)):
                    next_edge = (edge + 1) % len(ring)
                    surfaces.append({
                        "building_id": building.building_id,
                        "thermal_zone_id": zone_id,
                        "component_type": "WallSurface",
                        "storey_label": label,
                        "point_ids": [
                            level_ids[edge], above_ids[edge],
                            above_ids[next_edge], level_ids[next_edge],
                        ],
                    })
                if storey_index == 0:
                    surfaces.append({
                        "building_id": building.building_id,
                        "thermal_zone_id": zone_id,
                        "component_type": "FloorSurface",
                        "storey_label": label,
                        "point_ids": level_ids,
                    })
                if storey_index == 1:
                    surfaces.append({
                        "building_id": building.building_id,
                        "thermal_zone_id": zone_id,
                        "component_type": "GroundSurface",
                        "storey_label": label,
                        "point_ids": level_ids,
                    })
        roof_zone = f"{building.building_id}__F{n_floors - 1}" if n_floors > 1 else f"{building.building_id}__G"
        for ring in building.footprint_rings:
            surfaces.append({
                "building_id": building.building_id,
                "thermal_zone_id": roof_zone,
                "component_type": "RoofSurface",
                "storey_label": "roof",
                "point_ids": [point_at(point_id, n_floors + 1) for point_id in ring],
            })
    return pd.DataFrame(zones), pd.DataFrame(surfaces)
