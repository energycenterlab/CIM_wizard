"""
Building Analysis Pipeline Route - Executes building-specific calculators
Focuses on physical building properties without demographic calculations
"""

from fastapi import APIRouter, Depends, HTTPException, Body, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from pathlib import Path
import os
import re
from sqlalchemy.orm import Session
from sqlalchemy import text
from typing import Dict, Any, List
from datetime import datetime, timezone
import json as _json
import threading
import time
import uuid

from app.db.database import get_db
from app.core.data_manager import CimWizardDataManager
from app.core.pipeline_executor import CimWizardPipelineExecutor
from app.core.normalizer import normalize_input, validate
from app.calculators.pv_generator_calculator import (
    DEFAULT_OFFSET_M,
    DEFAULT_PV_SOURCE,
    PV_SOURCES,
)

router = APIRouter()


def get_pipeline_executor(db: Session):
    """Create pipeline executor with database session"""
    data_manager = CimWizardDataManager(db_session=db)
    executor = CimWizardPipelineExecutor(data_manager)
    return executor, data_manager


@router.post("/execute_building_analysis")
def execute_building_analysis(
    request_data: dict = Body(...),
    db: Session = Depends(get_db)
):
    """
    Execute building analysis calculator chain.

    Input:
    - project_boundary: GeoJSON FeatureCollection or Feature with the project boundary
    - project_name: Optional project name (default: "Building_Analysis")
    - scenario_name: Optional scenario name (default: "Current_State")
    - save_to_db: Whether to save results to database (default: true)
    """
    try:
        request_data = normalize_input("project_scenario", request_data)

        validation_errors = validate("project_scenario", request_data, partial=True)
        if validation_errors:
            print(f"Input validation warnings: {validation_errors}")

        executor, data_manager = get_pipeline_executor(db)

        project_boundary = request_data.get('project_boundary')
        if not project_boundary:
            raise HTTPException(status_code=400, detail="Missing project_boundary in request")

        project_name = request_data.get('project_name', 'Building_Analysis')
        scenario_name = request_data.get('scenario_name', None)
        save_to_db = request_data.get('save_to_db', True)

        project_id = str(uuid.uuid4())

        if not scenario_name:
            scenario_name = 'baseline'
            scenario_id = project_id
        else:
            scenario_id = str(uuid.uuid4())

        data_manager.set_context(
            project_id=project_id,
            scenario_id=scenario_id,
            project_name=project_name,
            scenario_name=scenario_name,
            db_session=db
        )

        if project_boundary.get('type') == 'FeatureCollection':
            features = project_boundary.get('features', [])
            if features:
                scenario_geo_input = features[0]
            else:
                raise HTTPException(status_code=400, detail="FeatureCollection has no features")
        else:
            scenario_geo_input = project_boundary

        data_manager.set_feature('scenario_geo', scenario_geo_input)
        data_manager.set_feature('project_boundary', project_boundary)

        calculation_chain = [
            {"feature_name": "scenario_geo", "method_name": "calculate_from_scenario_geo",
             "description": "Initialize scenario geometry from project boundary"},
            {"feature_name": "scenario_census_boundary", "method_name": "calculate_from_census_api",
             "description": "Get census boundary (simplified for building analysis)"},
            {"feature_name": "building_geo", "method_name": "calculate_from_scenario_census_geo",
             "description": "Extract buildings from the area"},
            {"feature_name": "building_props", "method_name": "init",
             "description": "Initialize building properties"},
            {"feature_name": "building_height", "method_name": "calculate_from_raster_tiles",
             "description": "Calculate building heights from DSM-DTM raster tiles"},
            {"feature_name": "building_area", "method_name": "calculate_from_geometry",
             "description": "Calculate building footprint areas"},
            {"feature_name": "filter_res", "method_name": "calculate_filter_res",
             "description": "Filter residential vs non-residential buildings"},
            {"feature_name": "building_volume", "method_name": "calculate_from_height_and_area",
             "description": "Calculate building volumes (residential buildings only)"},
            {"feature_name": "building_n_floors", "method_name": "estimate_by_height",
             "description": "Estimate number of floors from height (residential only)"},
            {"feature_name": "census_population", "method_name": "calculate_from_census_boundary",
             "description": "Get total population from census zones"},
            {"feature_name": "building_type", "method_name": "by_census_osm",
             "description": "Classify building types using census and OSM data"},
            {"feature_name": "building_population", "method_name": "calculate_from_volume_distribution",
             "description": "Distribute census population to buildings by volume ratio"},
            {"feature_name": "building_n_families", "method_name": "calculate_from_population",
             "description": "Calculate number of families per building"},
            {"feature_name": "building_construction_year", "method_name": "by_census_osm",
             "description": "Estimate construction year, census period, and TABULA classification"},
            {"feature_name": "building_tabula_type", "method_name": "from_year_and_type",
             "description": "Derive TABULA typology code from construction year + building type"},
            {"feature_name": "building_demographic", "method_name": "by_census_osm",
             "description": "Orchestrate demographic calculation (population + families)"},
            {"feature_name": "envelope_efficiency", "method_name": "assign_random",
             "description": "Assign random envelope efficiency (low/medium/high) per building"},
            {"feature_name": "fmu_assign", "method_name": "frassinetto",
             "description": "Assign FMU file identifier (frassinetto) to all building-scenarios"},
            {"feature_name": "building_z_value", "method_name": "calculate_from_dtm",
             "description": "Calculate average DTM z-value at building footprint"},
            {"feature_name": "building_name", "method_name": "assign_sequential",
             "description": "Assign sequential building names (BUI-0001, BUI-0002, …)"},
        ]

        results = {}
        successful_calculations = []
        failed_calculations = []
        execution_chain = []
        database_updates = []

        # Feature-name to DB column mapping (used for post-calculation persistence)
        _FEATURE_DB_MAP = {
            "building_height":           ("height",              lambda r: r if isinstance(r, list) else []),
            "building_area":             ("area",                lambda r: r.get('building_areas', []) or [bp.get('area', 0) for bp in r.get('building_properties', [])]),
            "building_volume":           ("volume",              lambda r: r.get('building_volumes', [])),
            "building_n_floors":         ("number_of_floors",    lambda r: r.get('building_floors', [])),
            "filter_res":                ("filter_res",          lambda r: r.get('filter_res', []) if isinstance(r, dict) else []),
            "building_type":             ("type",                lambda r: r.get('building_types', []) if isinstance(r, dict) else (r if isinstance(r, list) else [])),
            "building_population":       ("n_people",            lambda r: r.get('building_populations', []) if isinstance(r, dict) else (r if isinstance(r, list) else [])),
            "building_n_families":       ("n_family",            lambda r: r.get('building_families', []) if isinstance(r, dict) else (r if isinstance(r, list) else [])),
            "building_tabula_type":      ("tabula_type",         lambda r: r.get('tabula_types', []) if isinstance(r, dict) else []),
        }

        for step_num, calc_config in enumerate(calculation_chain, 1):
            feature_name = calc_config["feature_name"]
            method_name = calc_config["method_name"]
            description = calc_config["description"]

            print(f"\n=== Step {step_num}/{len(calculation_chain)}: {feature_name} ===")

            success = executor.execute_feature(feature_name, method_name)
            result = data_manager.get_feature(feature_name)

            execution_info = {
                "step": step_num,
                "feature": feature_name,
                "method": method_name,
                "description": description,
                "status": "success" if success else "failed",
            }

            if not success:
                execution_info["error"] = "Unknown error"
                failed_calculations.append(feature_name)
            else:
                successful_calculations.append(feature_name)
                results[feature_name] = result

                if save_to_db and result:
                    db_update_status = {
                        "feature": feature_name,
                        "updated_records": 0,
                        "status": "pending",
                    }
                    try:
                        if feature_name == "scenario_geo":
                            ok = data_manager.save_scenario(
                                project_id, scenario_id,
                                project_name, scenario_name, result
                            )
                            db_update_status["updated_records"] = 1 if ok else 0
                            db_update_status["status"] = "success" if ok else "failed"

                        elif feature_name == "building_geo":
                            buildings = result.get('buildings', [])
                            saved = data_manager.save_buildings(buildings)
                            db_update_status["updated_records"] = saved
                            db_update_status["status"] = "success"

                        elif feature_name == "building_construction_year":
                            if isinstance(result, dict):
                                building_geo_result = results.get('building_geo', {})
                                bldgs = building_geo_result.get('buildings', [])
                                total = 0
                                for col, key in [("const_year", "const_years"),
                                                 ("const_period_census", "const_periods"),
                                                 ("const_tabula", "const_tabulas")]:
                                    vals = result.get(key, [])
                                    if vals:
                                        total += data_manager.upsert_building_properties_batch(
                                            bldgs, project_id, scenario_id, col, vals
                                        )
                                db_update_status["updated_records"] = total
                                db_update_status["status"] = "success"

                        elif feature_name == "building_tabula_type":
                            if isinstance(result, dict):
                                building_geo_result = results.get('building_geo', {})
                                bldgs = building_geo_result.get('buildings', [])
                                total = 0
                                for col, key in [("tabula_type", "tabula_types"),
                                                 ("const_tabula", "const_tabulas")]:
                                    vals = result.get(key, [])
                                    if vals:
                                        total += data_manager.upsert_building_properties_batch(
                                            bldgs, project_id, scenario_id, col, vals
                                        )
                                db_update_status["updated_records"] = total
                                db_update_status["status"] = "success"

                        elif feature_name in _FEATURE_DB_MAP:
                            col_name, extractor = _FEATURE_DB_MAP[feature_name]
                            values = extractor(result)
                            if values:
                                building_geo_result = results.get('building_geo', {})
                                updated = data_manager.upsert_building_properties_batch(
                                    building_geo_result.get('buildings', []),
                                    project_id, scenario_id, col_name, values,
                                )
                                db_update_status["updated_records"] = updated
                                db_update_status["status"] = "success"
                            else:
                                db_update_status["status"] = "success"
                                db_update_status["note"] = "No values to persist"

                        else:
                            db_update_status["status"] = "success"
                            db_update_status["note"] = "No direct DB column"

                        database_updates.append(db_update_status)
                    except Exception as e:
                        db_update_status["status"] = "failed"
                        db_update_status["error"] = str(e)
                        database_updates.append(db_update_status)
                        import traceback
                        traceback.print_exc()

            execution_chain.append(execution_info)

        building_geo_result = results.get('building_geo', {})
        total_buildings = building_geo_result.get('total_buildings', 0)

        response = {
            "project_id": project_id,
            "scenario_id": scenario_id,
            "project_name": project_name,
            "scenario_name": scenario_name,
            "execution_chain": execution_chain,
            "successful_calculations": successful_calculations,
            "failed_calculations": failed_calculations,
            "results": results,
            "database_updates": database_updates if save_to_db else [],
            "summary": {
                "total_buildings": total_buildings,
                "buildings_with_height": len(results.get('building_height', [])) if isinstance(results.get('building_height'), list) else 0,
                "buildings_with_area": len(results.get('building_area', {}).get('building_properties', [])),
                "buildings_with_volume": len(results.get('building_volume', {}).get('building_volumes', [])),
                "buildings_with_floors": len(results.get('building_n_floors', {}).get('building_floors', [])),
                "buildings_with_filter_res": results.get('filter_res', {}).get('total_buildings', 0) if results.get('filter_res') else 0,
                "residential_buildings": results.get('filter_res', {}).get('residential_count', 0) if results.get('filter_res') else 0,
                "census_population": results.get('census_population') if results.get('census_population') else 0,
                "buildings_with_population": len(results.get('building_population', {}).get('building_populations', [])) if isinstance(results.get('building_population'), dict) else 0,
                "buildings_with_families": len(results.get('building_n_families', {}).get('building_families', [])) if isinstance(results.get('building_n_families'), dict) else 0,
                "buildings_with_construction_year": 1 if results.get('building_construction_year') else 0,
            },
            "metadata": {
                "total_steps": len(calculation_chain),
                "successful_steps": len(successful_calculations),
                "failed_steps": len(failed_calculations),
                "success_rate": f"{(len(successful_calculations) / len(calculation_chain) * 100):.1f}%",
                "database_updates_enabled": save_to_db,
                "pipeline_version": "2.0.0",
            },
        }

        return response

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/lod12_geojson")
def get_lod12_geojson(
    project_id: str,
    scenario_id: str,
    db: Session = Depends(get_db),
):
    """
    Return LoD 1.2 building surfaces as a GeoJSON FeatureCollection.

    Each semantic surface (wall, roof, ground) is emitted as a separate
    Feature with full 3D (Z) coordinates.  The result is directly usable
    by CesiumJS with ``clampToGround: false`` and ``perPositionHeight: true``.

    Query params:
        project_id  – UUID of the project
        scenario_id – UUID of the scenario
    """
    from sqlalchemy import and_
    from app.models.vector import Building, BuildingProperties

    rows = (
        db.query(Building)
        .join(
            BuildingProperties,
            Building.building_id == BuildingProperties.building_id,
        )
        .filter(
            and_(
                BuildingProperties.project_id == project_id,
                BuildingProperties.scenario_id == scenario_id,
            )
        )
        .filter(Building.building_surfaces_lod12.isnot(None))
        .all()
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail="No LoD 1.2 data found for this project/scenario",
        )

    features: List[Dict[str, Any]] = []

    for bldg in rows:
        lod12 = bldg.building_surfaces_lod12
        surfaces = lod12.get("surfaces", {})
        metadata = lod12.get("metadata", {})
        building_height = metadata.get("building_height")

        shared_props = {
            "building_id": bldg.building_id,
            "lod": 1.2,
            "building_height": building_height,
        }

        for wall in surfaces.get("wall_surfaces", []):
            features.append({
                "type": "Feature",
                "geometry": wall.get("geometry"),
                "properties": {
                    **shared_props,
                    "surface_type": "WallSurface",
                    "surface_id": wall.get("surface_id"),
                    "area_m2": wall.get("properties", {}).get("area_m2"),
                    "orientation": wall.get("properties", {}).get("orientation"),
                    "azimuth_degrees": wall.get("properties", {}).get("azimuth_degrees"),
                },
            })

        roof = surfaces.get("roof_surface")
        if roof:
            features.append({
                "type": "Feature",
                "geometry": roof.get("geometry"),
                "properties": {
                    **shared_props,
                    "surface_type": "RoofSurface",
                    "surface_id": roof.get("surface_id"),
                    "area_m2": roof.get("properties", {}).get("area_m2"),
                    "roof_type": roof.get("properties", {}).get("roof_type"),
                },
            })

        ground = surfaces.get("ground_surface")
        if ground:
            features.append({
                "type": "Feature",
                "geometry": ground.get("geometry"),
                "properties": {
                    **shared_props,
                    "surface_type": "GroundSurface",
                    "surface_id": ground.get("surface_id"),
                    "area_m2": ground.get("properties", {}).get("area_m2"),
                },
            })

        for floor_s in surfaces.get("floor_surfaces", []):
            features.append({
                "type": "Feature",
                "geometry": floor_s.get("geometry"),
                "properties": {
                    **shared_props,
                    "surface_type": "FloorSurface",
                    "surface_id": floor_s.get("surface_id"),
                    "area_m2": floor_s.get("properties", {}).get("area_m2"),
                    "z_height": floor_s.get("properties", {}).get("height_m"),
                },
            })

    return {
        "type": "FeatureCollection",
        "features": features,
        "metadata": {
            "project_id": project_id,
            "scenario_id": scenario_id,
            "total_buildings": len(rows),
            "total_surfaces": len(features),
            "lod": 1.2,
            "coordinate_system": "EPSG:4326",
            "height_reference": "relative_to_ground",
        },
    }


# ── Grid generator endpoint ──────────────────────────────────────────

@router.post("/assign_grid")
def assign_grid(
    request_data: dict = Body(...),
    db: Session = Depends(get_db),
):
    """
    Assign a grid_id to a project scenario.

    Body: { "project_id": "...", "scenario_id": "...", "grid_id": "..." }
    """
    project_id = request_data.get("project_id")
    scenario_id = request_data.get("scenario_id")
    grid_id = request_data.get("grid_id")

    if not all([project_id, scenario_id, grid_id]):
        raise HTTPException(status_code=400, detail="project_id, scenario_id, and grid_id are required")

    executor, data_manager = get_pipeline_executor(db)
    from app.calculators.grid_generator_calculator import GridGeneratorCalculator
    calc = GridGeneratorCalculator(executor)
    result = calc.assign_grid(project_id, scenario_id, grid_id)
    if not result:
        raise HTTPException(status_code=404, detail="grid_id not found or scenario not found")
    return result


@router.get("/grid/{project_id}/{scenario_id}")
def get_grid_for_scenario(
    project_id: str,
    scenario_id: str,
    db: Session = Depends(get_db),
):
    """
    Get grid data (lines + buses) for a project scenario via its grid_id.
    """
    from sqlalchemy import text

    row = db.execute(
        text("""
            SELECT grid_id FROM cim_vector.cim_wizard_project_scenario
            WHERE project_id = :pid AND scenario_id = :sid
        """),
        {"pid": project_id, "sid": scenario_id},
    ).fetchone()

    if not row or not row[0]:
        raise HTTPException(status_code=404, detail="No grid_id assigned to this scenario")

    grid_id = str(row[0])

    lines = db.execute(text("""
        SELECT nl.*, ST_AsGeoJSON(nl.geometry)::text AS geojson
        FROM cim_network.network_lines nl
        JOIN cim_network.scenario_lines sl ON sl.line_id = nl.line_id
        WHERE sl.grid_id = :gid
    """), {"gid": grid_id}).mappings().all()

    buses = db.execute(text("""
        SELECT nb.*, ST_AsGeoJSON(nb.geometry)::text AS geojson
        FROM cim_network.network_buses nb
        JOIN cim_network.scenario_buses sb ON sb.bus_id = nb.bus_id
        WHERE sb.grid_id = :gid
    """), {"gid": grid_id}).mappings().all()

    import json
    from datetime import date, datetime

    def _row_to_dict(r):
        d = dict(r)
        geojson_str = d.pop("geojson", None)
        geom = d.pop("geometry", None)
        if geojson_str:
            try:
                d["geometry"] = json.loads(geojson_str)
            except json.JSONDecodeError:
                d["geometry"] = None
        for k, v in list(d.items()):
            if isinstance(v, (datetime, date)):
                d[k] = v.isoformat()
        return d

    return {
        "project_id": project_id,
        "scenario_id": scenario_id,
        "grid_id": grid_id,
        "lines": [_row_to_dict(r) for r in lines],
        "buses": [_row_to_dict(r) for r in buses],
    }


# ── PV generator endpoint ────────────────────────────────────────────

@router.post("/assign_pv")
def assign_pv(
    request_data: dict = Body(...),
    db: Session = Depends(get_db),
):
    """
    Offset spatial join of PV polygons to the buildings of a scenario.

    Body::

        {
            "project_id": "...",
            "scenario_id": "...",
            "lod": 0,
            "offset_m": 2.0,
            "pv_source": "cim_solar",
            "pv_run_id": null
        }

    ``offset_m`` (optional, default 2.0) is the metric tolerance applied to
    each building footprint before matching.

    ``pv_source`` (optional, default ``cim_solar``) picks the polygon set in
    ``cim_vector.pv``: ``cim_solar`` (a GRASS r.sun city run with tilt,
    azimuth and clear-sky irradiation per polygon) or ``legacy_pv_wgs84``
    (older polygons digitised from roofprints).  The two overlap, so one run
    uses one set.  ``pv_run_id`` picks a cim_solar run; when omitted the
    newest published run is used.  The response names both.

    Writes ``cim_wizard_building_properties.pv``, appends the scenario to
    ``pv.scenario_id`` and sets ``cim_wizard_project_scenario.pv_assigned``.
    Re-running withdraws the scenario's previous assignments first.
    """
    project_id = request_data.get("project_id")
    scenario_id = request_data.get("scenario_id")
    lod = request_data.get("lod", 0)
    offset_m = request_data.get("offset_m", DEFAULT_OFFSET_M)

    if not all([project_id, scenario_id]):
        raise HTTPException(status_code=400, detail="project_id and scenario_id are required")

    try:
        offset_m = float(offset_m)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="offset_m must be a number")
    if offset_m < 0:
        raise HTTPException(status_code=400, detail="offset_m must be >= 0")

    pv_source = request_data.get("pv_source") or DEFAULT_PV_SOURCE
    pv_run_id = request_data.get("pv_run_id") or None
    if pv_source not in PV_SOURCES:
        raise HTTPException(
            status_code=400,
            detail=f"pv_source must be one of {', '.join(PV_SOURCES)}",
        )

    executor, data_manager = get_pipeline_executor(db)
    from app.calculators.pv_generator_calculator import PvGeneratorCalculator
    calc = PvGeneratorCalculator(executor)
    result = calc.assign_pv_to_buildings(
        project_id, scenario_id, lod=int(lod), offset_m=offset_m,
        pv_source=pv_source, pv_run_id=pv_run_id,
    )
    if not result:
        raise HTTPException(status_code=500, detail="PV assignment failed")
    return result


@router.get("/pv_buildings/{project_id}/{scenario_id}")
def get_pv_with_building_info(
    project_id: str,
    scenario_id: str,
    lod: int = Query(0),
    db: Session = Depends(get_db),
):
    """
    Return all PV polygons assigned to buildings in the given project/scenario,
    enriched with building height (from building_properties) and z_value.

    Joins via ``cim_wizard_building_properties.pv``, so the result is scoped to
    this scenario.  Returns an empty FeatureCollection until
    ``POST /assign_pv`` has run -- check ``pv_assigned`` in the response.
    """
    result = db.execute(text("""
        SELECT
            pv.pv_id,
            b.building_id,
            pv.slope,
            pv.num,
            pv.area_reale,
            pv.number,
            pv.s,
            pv.index_righ,
            pv.id_pod,
            pv.source,
            pv.run_id,
            pv.source_building_id,
            pv.roof_type,
            pv.area_m2,
            pv.area_inclined_m2,
            pv.tilt_deg,
            pv.azimuth_deg,
            pv.clearsky_kwh_m2_yr,
            pv.clearsky_kwh_yr,
            pv.clearsky_kwh_m2_month,
            pv.clearsky_kwh_month,
            ST_AsGeoJSON(pv.pv_geometry)::text AS pv_geojson,
            b.z_value,
            bp.height                          AS building_height
        FROM cim_vector.cim_wizard_building_properties bp
        JOIN cim_vector.cim_wizard_building b
          ON b.building_id = bp.building_id
         AND b.lod         = bp.lod
        JOIN cim_vector.pv pv
          ON pv.pv_id = ANY(bp.pv)
        WHERE bp.project_id  = :pid
          AND bp.scenario_id = CAST(:sid AS uuid)
          AND bp.lod         = :lod
        ORDER BY bp.building_id, pv.pv_id
    """), {"pid": project_id, "sid": scenario_id, "lod": lod}).mappings().all()

    pv_assigned = db.execute(text("""
        SELECT COALESCE(bool_or(pv_assigned), FALSE)
        FROM cim_vector.cim_wizard_project_scenario
        WHERE project_id = :pid AND scenario_id = CAST(:sid AS uuid)
    """), {"pid": project_id, "sid": scenario_id}).scalar()

    features = []
    for r in result:
        try:
            geom = _json.loads(r["pv_geojson"])
        except Exception:
            geom = None
        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "pv_id":            str(r["pv_id"]),
                "building_id":      str(r["building_id"]),
                "slope":            r["slope"],
                "num":              r["num"],
                "area_reale":       r["area_reale"],
                "number":           r["number"],
                "s":                r["s"],
                "index_righ":       r["index_righ"],
                "id_pod":           r["id_pod"],
                "source":           r["source"],
                "run_id":           r["run_id"],
                "source_building_id": r["source_building_id"],
                "roof_type":        r["roof_type"],
                "area_m2":          r["area_m2"],
                "area_inclined_m2": r["area_inclined_m2"],
                "tilt_deg":         r["tilt_deg"],
                "azimuth_deg":      r["azimuth_deg"],
                "clearsky_kwh_m2_yr": r["clearsky_kwh_m2_yr"],
                "clearsky_kwh_yr":  r["clearsky_kwh_yr"],
                "clearsky_kwh_m2_month": list(r["clearsky_kwh_m2_month"] or []) or None,
                "clearsky_kwh_month": list(r["clearsky_kwh_month"] or []) or None,
                "building_height":  r["building_height"],
                "z_value":          r["z_value"],
            },
        })

    return {
        "type": "FeatureCollection",
        "project_id":  project_id,
        "scenario_id": scenario_id,
        "pv_assigned": bool(pv_assigned),
        "total_pv":    len(features),
        "features":    features,
    }


# ── CityDB / CityJSON endpoints ─────────────────────────────────────

# One map_to_citydb per scenario at a time: two parallel runs cannot see each other's
# uncommitted rows and would both insert every building. In-process state, which is
# enough while uvicorn runs a single worker. scenario_id -> start time (epoch seconds)
_citydb_jobs: Dict[str, float] = {}
_citydb_jobs_lock = threading.Lock()


@router.get("/map_to_citydb/status/{scenario_id}")
def map_to_citydb_status(scenario_id: str):
    """Whether a map_to_citydb run is in progress for this scenario (this process)."""
    with _citydb_jobs_lock:
        started = _citydb_jobs.get(scenario_id)
    return {
        "scenario_id": scenario_id,
        "running": started is not None,
        "started_at": datetime.fromtimestamp(started, timezone.utc).isoformat() if started else None,
        "elapsed_s": round(time.time() - started, 1) if started else None,
    }


@router.post("/map_to_citydb")
def map_to_citydb(
    request_data: dict = Body(...),
    db: Session = Depends(get_db),
):
    """
    Generate LOD 1.2 geometry and map all buildings in a project-scenario
    to the 3DCityDB ``citydb`` schema.

    Body::

        {
            "project_id": "...",
            "scenario_id": "...",
            "lod12_method": "by_footprint_height"
        }

    ``lod12_method`` (optional, default ``"by_footprint_height"``):

    * ``"by_footprint_height"`` – basic single-zone LOD 1.2
    * ``"by_footprint_height_floors"`` – per-storey walls/floors, one thermal zone per floor
    * ``"by_mixed_use"`` – basement + commercial ground floor + residential
      apartments with per-apartment thermal zones

    ``force_lod12`` (optional, default ``false``): when ``true``,
    regenerate LOD 1.2 even for buildings that already have it.

    ``force_remap`` (optional, default ``false``): when ``true``, delete the
    existing citydb rows for each building and write them again.  Needed to
    refresh buildings that are already mapped, since they are otherwise
    skipped.
    """
    project_id = request_data.get("project_id")
    scenario_id = request_data.get("scenario_id")
    lod12_method = request_data.get("lod12_method", "by_footprint_height")
    force_lod12 = request_data.get("force_lod12", False)
    force_remap = request_data.get("force_remap", False)

    if not all([project_id, scenario_id]):
        raise HTTPException(
            status_code=400,
            detail="project_id and scenario_id are required",
        )

    valid_methods = ("by_footprint_height", "by_footprint_height_floors", "by_mixed_use")
    if lod12_method not in valid_methods:
        raise HTTPException(
            status_code=400,
            detail=f"lod12_method must be one of {valid_methods}",
        )

    with _citydb_jobs_lock:
        started = _citydb_jobs.get(scenario_id)
        if started is not None:
            raise HTTPException(
                status_code=409,
                detail=f"map_to_citydb is already running for this scenario "
                       f"(started {round(time.time() - started)} s ago)",
            )
        _citydb_jobs[scenario_id] = time.time()
    _invalidate_cityjson_cache(scenario_id)

    try:
        executor, _ = get_pipeline_executor(db)
        from app.calculators.citydb_mapper_calculator import CitydbMapperCalculator

        calc = CitydbMapperCalculator(executor)
        try:
            result = calc.map_scenario_to_citydb(
                project_id, scenario_id, lod12_method,
                force_lod12=force_lod12, force_remap=force_remap,
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"CityDB mapping failed: {e}")
    finally:
        with _citydb_jobs_lock:
            _citydb_jobs.pop(scenario_id, None)
        _invalidate_cityjson_cache(scenario_id)

    # The mapping is committed: build the CityJSON now, in the background, so the first
    # person to open the LoD1.2 view does not wait for it (minutes for a whole city).
    _start_cityjson_prewarm(scenario_id)
    return result


# Generated CityJSON, saved on the first export and served from disk until the scenario
# is mapped again: map_to_citydb is the only writer of the citydb tables, and it
# invalidates the copy when it starts and when it ends. cache/ (/app/cache) is the
# persistent host volume. The version counter keeps an export that overlapped a
# mapping run from saving a stale copy.
_CITYJSON_CACHE_DIR = Path("cache") / "cityjson"
_cityjson_versions: Dict[str, int] = {}


def _cityjson_cache_path(citymodel_id: str) -> Path:
    return _CITYJSON_CACHE_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", citymodel_id) + ".json")


def _invalidate_cityjson_cache(citymodel_id: str) -> None:
    with _citydb_jobs_lock:
        _cityjson_versions[citymodel_id] = _cityjson_versions.get(citymodel_id, 0) + 1
        _cityjson_cache_path(citymodel_id).unlink(missing_ok=True)


def _save_cityjson_cache(citymodel_id: str, version: int, body: bytes) -> None:
    try:
        _CITYJSON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _cityjson_cache_path(citymodel_id)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(body)
        with _citydb_jobs_lock:
            current = (_cityjson_versions.get(citymodel_id, 0) == version
                       and citymodel_id not in _citydb_jobs)
            if current:
                tmp.replace(path)
        if not current:
            tmp.unlink(missing_ok=True)
    except OSError as e:
        print(f"CityJSON cache not written for {citymodel_id}: {e}")
    _enforce_cityjson_cache_limits(force=True)


# Storage limits for the saved copies: a copy not opened for CITYJSON_CACHE_MAX_AGE_DAYS
# is deleted, and while all copies together exceed CITYJSON_CACHE_MAX_GB the least
# recently used are deleted. A deleted copy is rebuilt on its next request.
_CITYJSON_CACHE_MAX_AGE_S = float(os.getenv("CITYJSON_CACHE_MAX_AGE_DAYS", "7")) * 86400
_CITYJSON_CACHE_MAX_BYTES = float(os.getenv("CITYJSON_CACHE_MAX_GB", "5")) * 1e9
_cityjson_last_cleanup = 0.0


def _enforce_cityjson_cache_limits(force: bool = False) -> None:
    """Apply the limits; without force at most once an hour. mtime = last saved or served."""
    global _cityjson_last_cleanup
    now = time.time()
    if not force and now - _cityjson_last_cleanup < 3600:
        return
    _cityjson_last_cleanup = now
    files = []
    for path in _CITYJSON_CACHE_DIR.glob("*.json"):
        try:
            st = path.stat()
            files.append((st.st_mtime, st.st_size, path))
        except FileNotFoundError:
            continue
    files.sort()  # least recently used first
    total = sum(size for _, size, _ in files)
    for i, (mtime, size, path) in enumerate(files):
        newest = i == len(files) - 1  # the size limit never removes the copy just saved/used
        if now - mtime > _CITYJSON_CACHE_MAX_AGE_S or (total > _CITYJSON_CACHE_MAX_BYTES and not newest):
            path.unlink(missing_ok=True)
            total -= size
            print(f"CityJSON cache: removed {path.name} ({size / 1e6:.1f} MB, unused {(now - mtime) / 86400:.1f} days)")


# Background preparation after map_to_citydb. One at a time: building a whole-city
# document needs ~6 GB of memory. A request for a document being prepared waits for it
# instead of building it a second time.
_CITYJSON_PREWARM_WAIT_S = 1700
_cityjson_prewarm_lock = threading.Lock()
_cityjson_prewarming: Dict[str, threading.Event] = {}


def _start_cityjson_prewarm(citymodel_id: str) -> None:
    with _citydb_jobs_lock:
        if citymodel_id in _cityjson_prewarming:
            return
        _cityjson_prewarming[citymodel_id] = threading.Event()
    threading.Thread(target=_prewarm_cityjson, args=(citymodel_id,), daemon=True).start()


def _prewarm_cityjson(citymodel_id: str) -> None:
    from app.db.database import SessionLocal
    from app.calculators.citydb_mapper_calculator import CitydbMapperCalculator
    try:
        with _cityjson_prewarm_lock:
            with _citydb_jobs_lock:
                version = _cityjson_versions.get(citymodel_id, 0)
                if citymodel_id in _citydb_jobs:
                    return
            if _cityjson_cache_path(citymodel_id).exists():
                return
            started = time.time()
            db = SessionLocal()
            try:
                executor, _ = get_pipeline_executor(db)
                cityjson = CitydbMapperCalculator(executor).generate_cityjson_from_citydb(citymodel_id)
                if cityjson and cityjson.get("CityObjects"):
                    body = JSONResponse(content=jsonable_encoder(cityjson)).body
                    _save_cityjson_cache(citymodel_id, version, body)
                    print(f"CityJSON prepared for {citymodel_id}: {len(body) / 1e6:.1f} MB in {time.time() - started:.0f} s")
            finally:
                db.close()
    except Exception as e:
        print(f"CityJSON preparation failed for {citymodel_id}: {e}")
    finally:
        with _citydb_jobs_lock:
            event = _cityjson_prewarming.pop(citymodel_id, None)
        if event:
            event.set()


@router.get("/cityjson/{citymodel_id}")
def get_cityjson(
    citymodel_id: str,
    db: Session = Depends(get_db),
):
    """
    Return a CityJSON v1.1 document for a city model.

    ``citymodel_id`` equals the ``scenario_id`` used during
    ``POST /map_to_citydb``.  Reads directly from the 3DCityDB
    ``citydb`` schema including multi-zone thermal zones.

    Requires ``/map_to_citydb`` to have been called first.
    """
    with _citydb_jobs_lock:
        preparing = _cityjson_prewarming.get(citymodel_id)
    if preparing:
        preparing.wait(timeout=_CITYJSON_PREWARM_WAIT_S)
    _enforce_cityjson_cache_limits()

    path = _cityjson_cache_path(citymodel_id)
    with _citydb_jobs_lock:
        version = _cityjson_versions.get(citymodel_id, 0)
        mapping_running = citymodel_id in _citydb_jobs
    if not mapping_running:
        try:
            body = path.read_bytes()
            try:
                os.utime(path)  # mark as recently used for the storage limits
            except OSError:
                pass
            return Response(content=body, media_type="application/json")
        except FileNotFoundError:
            pass

    executor, _ = get_pipeline_executor(db)
    from app.calculators.citydb_mapper_calculator import CitydbMapperCalculator

    calc = CitydbMapperCalculator(executor)
    cityjson = calc.generate_cityjson_from_citydb(citymodel_id)

    if cityjson is None:
        raise HTTPException(
            status_code=404,
            detail=f"CityModel '{citymodel_id}' not found",
        )
    if not cityjson.get("CityObjects"):
        raise HTTPException(
            status_code=404,
            detail="CityModel exists but has no mapped buildings",
        )

    # Same bytes FastAPI would send for a returned dict
    body = JSONResponse(content=jsonable_encoder(cityjson)).body
    if not mapping_running:
        _save_cityjson_cache(citymodel_id, version, body)
    return Response(content=body, media_type="application/json")
