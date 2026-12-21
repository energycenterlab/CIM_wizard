"""Feature calculators for the Torino City Information Model, one function per module.

Consolidated from env_info_modeler/core_logic:
- env_gdf.ipynb
- address.ipynb
- archetype.ipynb
- relief_roads_water_citygml.ipynb
- wall.ipynb (wall types, minimum-rectangle roofs, windows)
- trees_to_citygml.py + cim-database/dynamizer/trees/phenology.py (street trees, seasonal colours)
- cim-database/public_lighting (street lamps along lit roads)
- cim-database/dynamizer/windows/lights.py (window colours by day and night)
- cim-database/dynamizer/* loaders (Dynamizers, as CityGML Dynamizer ADE files)
- gbxml_to_glb.py placement + landmarks/dani/EC_IdealLoads.idf (Energy Center IDF -> CityGML)
- cim-database/transit + citydb_gateway/app/transit (GTT buses, trams and metro: GTFS, GTFS-RT, CityGML)
"""

from .add_building_boxes import add_building_boxes
from .add_dsm_roof_meshes import add_dsm_roof_meshes
from .add_ground_to_footprint import add_ground_to_footprint
from .add_lamp_ground_height import add_lamp_ground_height
from .add_minimum_rotated_rectangles import add_minimum_rotated_rectangles
from .add_n_corners import add_n_corners
from .add_roofprints import add_roofprints
from .add_schematic_roofs import add_schematic_roofs
from .add_tree_ground_height import add_tree_ground_height
from .assign_addresses_to_buildings import assign_addresses_to_buildings
from .assign_archetype_period_and_class import assign_archetype_period_and_class
from .assign_buildings_to_addresses import assign_buildings_to_addresses
from .assign_envelope_u_values import assign_envelope_u_values
from .assign_footprint_rings import assign_footprint_rings
from .assign_heating_devices import assign_heating_devices
from .assign_performance_cluster import assign_performance_cluster
from .assign_points_to_zones import assign_points_to_zones
from .assign_project_building_ids import assign_project_building_ids
from .assign_polygons_to_zones import assign_polygons_to_zones
from .assign_refurbishment_distribution import assign_refurbishment_distribution
from .assign_storey_surfaces import assign_storey_surfaces
from .assign_system_distribution import assign_system_distribution
from .assign_tabula_size_class import assign_tabula_size_class
from .assign_tree_colour_classes import assign_tree_colour_classes
from .assign_urbem_archetypes import assign_urbem_archetypes
from .assign_window_light_classes import assign_window_light_classes
from .build_lod2_surfaces import build_lod2_surfaces
from .build_point_table import build_point_table
from .build_rectangle_roofs import build_rectangle_roofs
from .build_terrain_mesh import TerrainMesh, build_terrain_mesh, read_bdtre_polygons
from .build_archetype_syntheses import build_archetype_syntheses, compare_syntheses
from .build_urbem_catalogue import build_urbem_catalogue
from .build_wall_segments import build_wall_segments
from .classify_tree_shapes import classify_tree_shapes
from .classify_wall_exposure import classify_wall_exposure
from .compare_with_census_zones import compare_with_census_zones
from .confidence_from_building_distance import confidence_from_building_distance
from .crop_dsm_by_footprints import crop_dsm_by_footprints
from .distribute_urbem_catalogue import distribute_urbem_catalogue
from .drape_polygons import drape_polygons
from .drape_transit_network import drape_transit_network, surface_z
from .estimate_tree_dimensions import estimate_tree_dimensions
from .evaluate_urbem_distribution import evaluate_urbem_distribution
from .extrude_storey_points import extrude_storey_points
from .fetch_live_vehicle_positions import fetch_live_vehicle_positions
from .generate_facade_openings import generate_facade_openings
from .get_dbgt_buildings import get_dbgt_buildings
from .get_torino_trees import get_torino_trees
from .load_building_footprints import load_building_footprints
from .load_dsm_mosaic import load_dsm_mosaic
from .load_dtm import load_dtm, sample_dtm
from .load_epw_weather import load_epw_weather
from .load_eureca_lighting import load_eureca_lighting
from .load_gtfs_feed import load_gtfs_feed
from .load_lit_roads import load_lit_roads
from .load_osm_street_lamps import load_osm_street_lamps
from .load_osm_transit import load_osm_transit
from .load_reference_tables import load_reference_tables
from .load_torino_trees import load_torino_trees, normalise_tree_fields
from .load_urbem_schedules import load_urbem_schedules
from .parse_floor_count import parse_floor_count
from .place_idf_model import place_idf_model
from .place_street_lamps import place_street_lamps
from .plot_block_3d import plot_block_3d
from .plot_idf_zones_3d import plot_idf_zones_3d
from .plot_transit_map import plot_transit_map
from .plot_transit_service import plot_transit_service
from .plot_tree_palettes import plot_tree_palettes
from .plot_window_light_calendar import plot_window_light_calendar
from .read_geojson_bbox import read_geojson_bbox
from .read_idf_model import read_idf_model
from .reproject_footprints import reproject_footprints
from .retrieve_torino_addresses import retrieve_torino_addresses
from .scheduled_vehicle_positions import scheduled_vehicle_positions
from .select_transit_network import reference_weekday, select_transit_network, service_trips
from .street_lamp_dynamizers import street_lamp_dynamizers
from .street_lamp_light_calendar import street_lamp_light_calendar
from .summarize_building_addresses import summarize_building_addresses
from .summarize_citygml import summarize_citygml
from .to_express_schema import to_express_schema
from .transit_line_dynamizers import transit_line_dynamizers
from .tree_crown_colours_on import tree_crown_colours_on
from .tree_phenology_calendar import tree_phenology_calendar
from .tree_phenology_dynamizers import tree_phenology_dynamizers
from .window_light_calendar import window_light_calendar
from .window_light_dynamizers import window_light_dynamizers
from .window_states_at import window_states_at
from .write_buildings_citygml import write_buildings_citygml
from .write_dynamizers_citygml import write_dynamizers_citygml
from .write_idf_building_citygml import write_idf_building_citygml
from .write_relief_citygml import write_relief_citygml
from .write_roads_citygml import load_bdtre_roads, write_roads_citygml
from .write_street_lamps_citygml import write_street_lamps_citygml
from .write_transit_citygml import write_transit_citygml
from .write_trees_citygml import write_trees_citygml
from .write_water_citygml import load_bdtre_water, write_water_citygml
from .validate_citygml_xsd import validate_citygml_xsd

__all__ = [
    "add_building_boxes",
    "add_dsm_roof_meshes",
    "add_ground_to_footprint",
    "add_lamp_ground_height",
    "add_minimum_rotated_rectangles",
    "add_n_corners",
    "add_roofprints",
    "add_schematic_roofs",
    "add_tree_ground_height",
    "assign_addresses_to_buildings",
    "assign_archetype_period_and_class",
    "assign_buildings_to_addresses",
    "assign_envelope_u_values",
    "assign_footprint_rings",
    "assign_heating_devices",
    "assign_performance_cluster",
    "assign_points_to_zones",
    "assign_project_building_ids",
    "assign_polygons_to_zones",
    "assign_refurbishment_distribution",
    "assign_storey_surfaces",
    "assign_system_distribution",
    "assign_tabula_size_class",
    "assign_tree_colour_classes",
    "assign_urbem_archetypes",
    "assign_window_light_classes",
    "build_lod2_surfaces",
    "build_point_table",
    "build_rectangle_roofs",
    "build_terrain_mesh",
    "build_archetype_syntheses",
    "build_urbem_catalogue",
    "compare_syntheses",
    "build_wall_segments",
    "classify_tree_shapes",
    "classify_wall_exposure",
    "compare_with_census_zones",
    "confidence_from_building_distance",
    "crop_dsm_by_footprints",
    "distribute_urbem_catalogue",
    "drape_polygons",
    "drape_transit_network",
    "estimate_tree_dimensions",
    "evaluate_urbem_distribution",
    "extrude_storey_points",
    "fetch_live_vehicle_positions",
    "generate_facade_openings",
    "get_dbgt_buildings",
    "get_torino_trees",
    "load_bdtre_roads",
    "load_bdtre_water",
    "load_building_footprints",
    "load_dsm_mosaic",
    "load_dtm",
    "load_epw_weather",
    "load_eureca_lighting",
    "load_gtfs_feed",
    "load_lit_roads",
    "load_osm_street_lamps",
    "load_osm_transit",
    "load_reference_tables",
    "load_torino_trees",
    "load_urbem_schedules",
    "normalise_tree_fields",
    "parse_floor_count",
    "place_idf_model",
    "place_street_lamps",
    "plot_block_3d",
    "plot_idf_zones_3d",
    "plot_transit_map",
    "plot_transit_service",
    "plot_tree_palettes",
    "plot_window_light_calendar",
    "read_bdtre_polygons",
    "read_geojson_bbox",
    "read_idf_model",
    "reference_weekday",
    "reproject_footprints",
    "retrieve_torino_addresses",
    "sample_dtm",
    "scheduled_vehicle_positions",
    "select_transit_network",
    "service_trips",
    "street_lamp_dynamizers",
    "street_lamp_light_calendar",
    "summarize_building_addresses",
    "summarize_citygml",
    "surface_z",
    "to_express_schema",
    "transit_line_dynamizers",
    "tree_crown_colours_on",
    "tree_phenology_calendar",
    "tree_phenology_dynamizers",
    "window_light_calendar",
    "window_light_dynamizers",
    "window_states_at",
    "write_buildings_citygml",
    "write_dynamizers_citygml",
    "write_idf_building_citygml",
    "write_relief_citygml",
    "write_roads_citygml",
    "write_street_lamps_citygml",
    "write_transit_citygml",
    "write_trees_citygml",
    "write_water_citygml",
    "TerrainMesh",
    "validate_citygml_xsd",
]
