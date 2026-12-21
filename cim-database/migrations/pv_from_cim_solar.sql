-- ---------------------------------------------------------------------------
-- Migration: publish a cim_solar run into cim_vector.pv
-- ---------------------------------------------------------------------------
--
-- cim_vector.pv is the PV layer the CIM Wizard backend assigns to buildings
-- (POST /api/v1/building/assign_pv). Until now it held only the 8,338 legacy
-- polygons of 0micro_services/pv/pv_wgs84.geojson.
--
-- This migration:
--   1. adds source / run and solar-attribute columns to cim_vector.pv;
--   2. tags the existing polygons as source = 'legacy_pv_wgs84';
--   3. copies every suitable area of one cim_solar run (default
--      torino_2026_11_pitched, 99,160 polygons) into cim_vector.pv with its
--      tilt, azimuth, roof type, areas, yearly and monthly clear-sky
--      irradiation;
--   4. adds the geography index the offset join in assign_pv needs.
--
-- Prerequisite: the run is loaded in schema cim_solar
-- (0micro_services/rest-grass-gis-solar-api-main/tools/export_solar_to_cim_db.py).
--
-- pv_id is uuid v5 of 'cim_solar/<run_id>/<tile>/<suitable_area_id>', so the
-- migration can be re-run: rows are updated in place and keep their
-- scenario_id assignments.
--
-- Apply (on eclab3):
--   docker exec -i cim-integrateddb psql -U cim_wizard_user \
--       -d cim_wizard_integrated -v ON_ERROR_STOP=1 \
--       [-v run_id=<another run>] < pv_from_cim_solar.sql
--
-- The legacy slope and area_reale columns are also filled for the new rows
-- (slope = roof tilt, area_reale = area along the roof slope) because the
-- web client reads them. num, number, s, index_righ, id_pod and fid stay
-- NULL: the solar run has no such values.
-- ---------------------------------------------------------------------------

\if :{?run_id}
\else
\set run_id torino_2026_11_pitched
\endif

BEGIN;

-- =========================================================================
-- 1) New columns
-- =========================================================================

ALTER TABLE cim_vector.pv
    ADD COLUMN IF NOT EXISTS source                  varchar(40),
    ADD COLUMN IF NOT EXISTS run_id                  text,
    ADD COLUMN IF NOT EXISTS tile                    text,
    ADD COLUMN IF NOT EXISTS suitable_area_id        integer,
    ADD COLUMN IF NOT EXISTS source_building_id      bigint,
    ADD COLUMN IF NOT EXISTS roof_type               varchar(8),
    ADD COLUMN IF NOT EXISTS area_m2                 double precision,
    ADD COLUMN IF NOT EXISTS area_inclined_m2        double precision,
    ADD COLUMN IF NOT EXISTS tilt_deg                double precision,
    ADD COLUMN IF NOT EXISTS azimuth_deg             double precision,
    ADD COLUMN IF NOT EXISTS clearsky_kwh_m2_yr      double precision,
    ADD COLUMN IF NOT EXISTS clearsky_kwh_yr         double precision,
    ADD COLUMN IF NOT EXISTS clearsky_kwh_m2_month   double precision[],
    ADD COLUMN IF NOT EXISTS clearsky_kwh_month      double precision[];

COMMENT ON COLUMN cim_vector.pv.source IS
    'Where the polygon comes from: legacy_pv_wgs84 (0micro_services/pv/pv_wgs84.geojson) '
    'or cim_solar (a GRASS r.sun city run, see run_id).';
COMMENT ON COLUMN cim_vector.pv.run_id IS
    'cim_solar.pv_run.run_id for source = cim_solar; NULL for legacy polygons.';
COMMENT ON COLUMN cim_vector.pv.tile IS
    'cim_solar tile of the area; with run_id and suitable_area_id it is the key of cim_solar.pv_area.';
COMMENT ON COLUMN cim_vector.pv.suitable_area_id IS
    'Area id inside its cim_solar tile.';
COMMENT ON COLUMN cim_vector.pv.source_building_id IS
    'Project building_id (env_info_modeler buildings_with_addresses.csv, CityGML gml:id b_<id>) '
    'whose roof holds the area.';
COMMENT ON COLUMN cim_vector.pv.roof_type IS
    'pitched or flat (flat only for runs made with the flat-roof rule).';
COMMENT ON COLUMN cim_vector.pv.area_m2 IS
    'Horizontal (map) area of the polygon, m2.';
COMMENT ON COLUMN cim_vector.pv.area_inclined_m2 IS
    'Area along the roof slope, m2 = area_m2 / cos(tilt).';
COMMENT ON COLUMN cim_vector.pv.tilt_deg IS
    'Mean roof tilt of the area from the 1 m DSM, degrees from horizontal.';
COMMENT ON COLUMN cim_vector.pv.azimuth_deg IS
    'Mean facing direction, compass degrees (0 = north, 90 = east, 180 = south).';
COMMENT ON COLUMN cim_vector.pv.clearsky_kwh_m2_yr IS
    'Yearly clear-sky irradiation (beam + diffuse, horizon shading) per m2 of sloped roof, kWh/m2/yr. '
    'Sunlight on the roof, not PV electricity.';
COMMENT ON COLUMN cim_vector.pv.clearsky_kwh_yr IS
    'clearsky_kwh_m2_yr x area_inclined_m2, kWh/yr.';
COMMENT ON COLUMN cim_vector.pv.clearsky_kwh_m2_month IS
    'Clear-sky irradiation per month, kWh/m2, January..December (12 values, from one representative day per month).';
COMMENT ON COLUMN cim_vector.pv.clearsky_kwh_month IS
    'clearsky_kwh_m2_month x area_inclined_m2, kWh, January..December.';

-- =========================================================================
-- 2) Tag the legacy polygons
-- =========================================================================

UPDATE cim_vector.pv
SET source = 'legacy_pv_wgs84'
WHERE source IS NULL;

-- =========================================================================
-- 3) Copy the run
-- =========================================================================

SELECT count(*) = 1 AS run_found
FROM cim_solar.pv_run WHERE run_id = :'run_id' \gset
\if :run_found
\else
\echo 'cim_solar.pv_run has no run ' :'run_id' '; load it with export_solar_to_cim_db.py first'
ROLLBACK;
\quit
\endif

WITH months AS (
    SELECT run_id, tile, suitable_area_id,
           array_agg(clearsky_kwh_m2_month ORDER BY month) AS kwh_m2_month,
           array_agg(clearsky_kwh_month    ORDER BY month) AS kwh_month
    FROM cim_solar.pv_area_month
    WHERE run_id = :'run_id'
    GROUP BY run_id, tile, suitable_area_id
)
INSERT INTO cim_vector.pv AS pv (
    pv_id, pv_geometry, source, run_id, tile, suitable_area_id,
    source_building_id, roof_type, area_m2, area_inclined_m2,
    tilt_deg, azimuth_deg, clearsky_kwh_m2_yr, clearsky_kwh_yr,
    clearsky_kwh_m2_month, clearsky_kwh_month, slope, area_reale
)
SELECT uuid_generate_v5(uuid_ns_url(),
                        'cim_solar/' || a.run_id || '/' || a.tile || '/' || a.suitable_area_id),
       a.geom, 'cim_solar', a.run_id, a.tile, a.suitable_area_id,
       a.building_id, a.roof_type, a.effective_area_m2, a.area_inclined_m2,
       a.slope_deg, a.azimuth_deg, a.clearsky_kwh_m2_yr, a.clearsky_kwh_yr,
       m.kwh_m2_month, m.kwh_month, a.slope_deg, a.area_inclined_m2
FROM cim_solar.pv_area a
LEFT JOIN months m USING (run_id, tile, suitable_area_id)
WHERE a.run_id = :'run_id'
ON CONFLICT (pv_id) DO UPDATE SET
    pv_geometry           = EXCLUDED.pv_geometry,
    source                = EXCLUDED.source,
    run_id                = EXCLUDED.run_id,
    tile                  = EXCLUDED.tile,
    suitable_area_id      = EXCLUDED.suitable_area_id,
    source_building_id    = EXCLUDED.source_building_id,
    roof_type             = EXCLUDED.roof_type,
    area_m2               = EXCLUDED.area_m2,
    area_inclined_m2      = EXCLUDED.area_inclined_m2,
    tilt_deg              = EXCLUDED.tilt_deg,
    azimuth_deg           = EXCLUDED.azimuth_deg,
    clearsky_kwh_m2_yr    = EXCLUDED.clearsky_kwh_m2_yr,
    clearsky_kwh_yr       = EXCLUDED.clearsky_kwh_yr,
    clearsky_kwh_m2_month = EXCLUDED.clearsky_kwh_m2_month,
    clearsky_kwh_month    = EXCLUDED.clearsky_kwh_month,
    slope                 = EXCLUDED.slope,
    area_reale            = EXCLUDED.area_reale,
    updated_at            = now();

-- Areas the run no longer has (a reload with fewer areas) leave the layer,
-- unless a scenario still uses them.
DELETE FROM cim_vector.pv pv
WHERE pv.source = 'cim_solar'
  AND pv.run_id = :'run_id'
  AND pv.scenario_id IS NULL
  AND NOT EXISTS (
      SELECT 1 FROM cim_solar.pv_area a
      WHERE a.run_id = pv.run_id AND a.tile = pv.tile
        AND a.suitable_area_id = pv.suitable_area_id
  );

-- =========================================================================
-- 4) Indexes
-- =========================================================================

CREATE INDEX IF NOT EXISTS pv_source_run_idx
    ON cim_vector.pv (source, run_id);

CREATE INDEX IF NOT EXISTS pv_source_building_idx
    ON cim_vector.pv (run_id, source_building_id);

CREATE INDEX IF NOT EXISTS pv_scenario_id_gin_idx
    ON cim_vector.pv USING GIN (scenario_id);

-- assign_pv prefilters with ST_DWithin on the geography cast; without this
-- index it compares every building with every polygon.
CREATE INDEX IF NOT EXISTS pv_geom_geog_gix
    ON cim_vector.pv USING GIST ((pv_geometry::geography));

COMMIT;

ANALYZE cim_vector.pv;

SELECT source, run_id, count(*) AS polygons,
       round(sum(area_m2)::numeric)          AS area_m2,
       round(sum(clearsky_kwh_yr)::numeric)  AS clearsky_kwh_yr
FROM cim_vector.pv
GROUP BY source, run_id
ORDER BY source, run_id;
