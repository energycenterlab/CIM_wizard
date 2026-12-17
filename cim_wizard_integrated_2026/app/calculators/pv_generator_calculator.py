"""
PV Generator Calculator - offset spatial join of PV polygons to buildings.

``cim_vector.pv`` holds PV-suitable roof polygons from more than one source
(column ``source``):

  * ``cim_solar``        -- GRASS r.sun city runs, one ``run_id`` per run,
                            published by cim-database/migrations/pv_from_cim_solar.sql.
                            Each polygon lies inside one project footprint
                            and carries tilt, azimuth and clear-sky
                            irradiation.
  * ``legacy_pv_wgs84``  -- the older polygons of 0micro_services/pv,
                            digitised from roofprints, so they overhang the
                            footprints.

Sources overlap, so one assignment uses exactly one source (and, for
``cim_solar``, one run); otherwise roof area would be counted twice.

The join prefilters with a metric tolerance (``offset_m``).  A ``cim_solar``
polygon goes to the scenario building that holds at least half of it (the
one holding most, if several); a legacy polygon goes to the building whose
buffered footprint it overlaps most.

Writes, all scoped to one project-scenario:
  - cim_vector.cim_wizard_building_properties.pv      -- pv_id list per building
  - cim_vector.pv.scenario_id                         -- scenarios using each PV
  - cim_vector.cim_wizard_project_scenario.pv_assigned

Idempotent: the scenario's previous assignments are withdrawn before each run.
"""
from typing import Any, Dict, Optional

from app.calculators.base_calculator import BaseCalculator

# Metric CRS for buffering / area ranking (UTM 32N, matches app.core.geo_metric)
METRIC_EPSG = 32632

# Roof overhang allowance in metres.  Roughly one eave width; wide enough to
# catch overhanging roof polygons without reaching the neighbouring building.
DEFAULT_OFFSET_M = 2.0

# PV polygon sources in cim_vector.pv.source
PV_SOURCE_CIM_SOLAR = "cim_solar"
PV_SOURCE_LEGACY = "legacy_pv_wgs84"
PV_SOURCES = (PV_SOURCE_CIM_SOLAR, PV_SOURCE_LEGACY)
DEFAULT_PV_SOURCE = PV_SOURCE_CIM_SOLAR


class PvGeneratorCalculator(BaseCalculator):

    def __init__(self, pipeline_executor):
        super().__init__(pipeline_executor)

    def assign_pv_to_buildings(
        self,
        project_id: str,
        scenario_id: str,
        lod: int = 0,
        offset_m: float = DEFAULT_OFFSET_M,
        pv_source: str = DEFAULT_PV_SOURCE,
        pv_run_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Match PV polygons to the buildings of one project-scenario.

        A building may collect several PV polygons.  A PV polygon is given to
        at most one building per scenario -- the one whose buffered footprint
        it overlaps most -- so PV area is never counted twice.

        ``pv_source`` picks the polygon set; for ``cim_solar`` a missing
        ``pv_run_id`` means the most recently published run.
        """
        if pv_source not in PV_SOURCES:
            raise ValueError(f"pv_source must be one of {', '.join(PV_SOURCES)}")

        session = self.data_manager._require_session()
        from sqlalchemy import text

        if pv_source == PV_SOURCE_CIM_SOLAR and not pv_run_id:
            pv_run_id = session.execute(text("""
                SELECT run_id
                FROM cim_vector.pv
                WHERE source = :src
                GROUP BY run_id
                ORDER BY max(created_at) DESC, run_id DESC
                LIMIT 1
            """), {"src": pv_source}).scalar()
        if pv_source == PV_SOURCE_LEGACY:
            pv_run_id = None

        self.log_info(
            f"PV spatial join for project={project_id}, scenario={scenario_id}, "
            f"lod={lod}, offset={offset_m} m, source={pv_source}, run={pv_run_id}"
        )

        params = {
            "pid": project_id,
            "sid": scenario_id,
            "lod": lod,
            "offset": float(offset_m),
            "mcrs": METRIC_EPSG,
            "src": pv_source,
            "run": pv_run_id,
        }

        base_result = {
            "project_id": project_id,
            "scenario_id": scenario_id,
            "lod": lod,
            "offset_m": float(offset_m),
            "pv_source": pv_source,
            "pv_run_id": pv_run_id,
        }

        available = session.execute(text("""
            SELECT count(*)
            FROM cim_vector.pv
            WHERE source = :src
              AND (CAST(:run AS text) IS NULL OR run_id = CAST(:run AS text))
        """), params).scalar() or 0
        if not available:
            self.log_warning(f"No PV polygons for source={pv_source} run={pv_run_id}")
            return {
                **base_result,
                "total_buildings": 0,
                "buildings_with_pv": 0,
                "pv_assigned": 0,
                "status": "no_pv_polygons",
            }

        total_buildings = session.execute(text("""
            SELECT count(*)
            FROM cim_vector.cim_wizard_building_properties
            WHERE project_id = :pid
              AND scenario_id = CAST(:sid AS uuid)
              AND lod = :lod
        """), params).scalar() or 0

        if not total_buildings:
            self.log_warning("No buildings found for this scenario")
            return {
                **base_result,
                "total_buildings": 0,
                "buildings_with_pv": 0,
                "pv_assigned": 0,
                "status": "no_buildings",
            }

        # ── Withdraw this scenario's previous assignments ────────────────
        session.execute(text("""
            UPDATE cim_vector.pv
            SET scenario_id = NULLIF(
                    array_remove(scenario_id, CAST(:sid AS uuid)), '{}'
                ),
                updated_at = now()
            WHERE scenario_id @> ARRAY[CAST(:sid AS uuid)]
        """), params)

        session.execute(text("""
            UPDATE cim_vector.cim_wizard_building_properties
            SET pv = NULL, updated_at = now()
            WHERE project_id = :pid
              AND scenario_id = CAST(:sid AS uuid)
              AND lod = :lod
              AND pv IS NOT NULL
        """), params)

        # ── Offset spatial join, best building per PV ────────────────────
        # ST_DWithin on the geography cast prefilters using the geography
        # GIST indexes; the metric overlap is then used only for ranking.
        session.execute(text("""
            CREATE TEMP TABLE IF NOT EXISTS _pv_match (
                building_id uuid, pv_id uuid
            ) ON COMMIT DROP
        """))
        session.execute(text("TRUNCATE _pv_match"))
        session.execute(text("""
            WITH scenario_buildings AS (
                SELECT b.building_id, b.building_geometry
                FROM cim_vector.cim_wizard_building b
                JOIN cim_vector.cim_wizard_building_properties bp
                  ON bp.building_id = b.building_id
                 AND bp.lod = b.lod
                WHERE bp.project_id = :pid
                  AND bp.scenario_id = CAST(:sid AS uuid)
                  AND bp.lod = :lod
            ),
            pairs AS (
                SELECT pv.pv_id,
                       sb.building_id,
                       ST_Transform(sb.building_geometry, :mcrs) AS fp_m,
                       ST_Transform(pv.pv_geometry, :mcrs) AS pv_m
                FROM scenario_buildings sb
                JOIN cim_vector.pv pv
                  ON ST_DWithin(
                         sb.building_geometry::geography,
                         pv.pv_geometry::geography,
                         :offset
                     )
                 AND pv.source = :src
                 AND (CAST(:run AS text) IS NULL OR pv.run_id = CAST(:run AS text))
            ),
            candidates AS (
                SELECT pv_id,
                       building_id,
                       ST_Area(ST_Intersection(ST_Buffer(fp_m, :offset), pv_m)) AS overlap_m2,
                       ST_Area(ST_Intersection(fp_m, pv_m)) AS inside_m2,
                       ST_Area(pv_m) AS pv_m2,
                       ST_Distance(fp_m, pv_m) AS dist_m
                FROM pairs
            ),
            -- cim_solar polygons lie inside one footprint: the building must
            -- hold at least half of the polygon, and the one holding most
            -- wins (with a buffer alone, a polygon along a shared wall ties
            -- with the neighbour).  Legacy roofprint polygons overhang, so
            -- they keep the buffered rule.
            best AS (
                SELECT DISTINCT ON (pv_id)
                       pv_id, building_id, overlap_m2
                FROM candidates
                WHERE CASE WHEN :src = 'cim_solar'
                           THEN inside_m2 >= 0.5 * pv_m2
                           ELSE overlap_m2 > 0 OR dist_m <= :offset
                      END
                ORDER BY pv_id,
                         CASE WHEN :src = 'cim_solar' THEN inside_m2 ELSE overlap_m2 END DESC,
                         overlap_m2 DESC, dist_m ASC, building_id
            )
            INSERT INTO _pv_match (building_id, pv_id)
            SELECT building_id, pv_id FROM best
        """), params)

        # Set-based writes: one statement each, not one per building.
        buildings_with_pv = session.execute(text("""
            WITH per_building AS (
                SELECT building_id, ARRAY_AGG(pv_id ORDER BY pv_id) AS pv_ids
                FROM _pv_match
                GROUP BY building_id
            )
            UPDATE cim_vector.cim_wizard_building_properties bp
            SET pv = pb.pv_ids, updated_at = now()
            FROM per_building pb
            WHERE bp.project_id = :pid
              AND bp.scenario_id = CAST(:sid AS uuid)
              AND bp.lod = :lod
              AND bp.building_id = pb.building_id
        """), params).rowcount

        pv_assigned = session.execute(text("""
            UPDATE cim_vector.pv pv
            SET scenario_id = COALESCE(pv.scenario_id, '{}')
                              || CAST(:sid AS uuid),
                updated_at = now()
            FROM _pv_match m
            WHERE pv.pv_id = m.pv_id
              AND NOT COALESCE(pv.scenario_id, '{}')
                      @> ARRAY[CAST(:sid AS uuid)]
        """), params).rowcount

        totals = session.execute(text("""
            SELECT COALESCE(sum(pv.area_m2), 0),
                   COALESCE(sum(pv.area_inclined_m2), 0),
                   COALESCE(sum(pv.clearsky_kwh_yr), 0)
            FROM _pv_match m
            JOIN cim_vector.pv pv ON pv.pv_id = m.pv_id
        """)).fetchone()

        session.execute(text("""
            UPDATE cim_vector.cim_wizard_project_scenario
            SET pv_assigned = TRUE, updated_at = now()
            WHERE project_id = :pid AND scenario_id = CAST(:sid AS uuid)
        """), params)

        session.commit()

        result = {
            **base_result,
            "total_buildings": total_buildings,
            "buildings_with_pv": buildings_with_pv,
            "pv_assigned": pv_assigned,
            "pv_area_m2": round(float(totals[0]), 1),
            "pv_area_inclined_m2": round(float(totals[1]), 1),
            "clearsky_kwh_yr": round(float(totals[2]), 1),
            "pv_assigned_flag": True,
            "status": "completed",
        }
        self.data_manager.set_feature("pv_generator", result)
        self.log_success(
            "assign_pv_to_buildings",
            f"{buildings_with_pv}/{total_buildings} buildings matched "
            f"{pv_assigned} PV polygons (offset {offset_m} m, "
            f"source {pv_source}, run {pv_run_id})",
        )
        return result
