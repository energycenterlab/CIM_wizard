-- =====================================================================================
-- Everything stored for ONE building in the 3DCityDB v4 (citydb-v4-4.4.0, port 65432)
--   CityGML 2.0 core (citydb.*) + Energy ADE 3.0 (citydb.ng3_*) + Dynamizer ADE 1.0 (citydb.dym_*)
--   + the time-series values store (cim_ts.*)
--
-- Building: b_10050  (cityobject.id 570441). For another building, find/replace 'b_10050'.
-- pgAdmin shows only the LAST result of a script: highlight one query and press F5.
--
-- Why several queries and not one big JOIN: the branches are independent one-to-many
-- lists (13 building surfaces x 2 polygons, 3 zone attributes, 13 zone surfaces, ...).
-- One flat JOIN would multiply them into thousands of duplicate rows.
--
-- What b_10050 holds (measured 2026-12-02):
--   1 cityobject Building + building row + ng3_building + ng3_cityobject
--   1 generic attribute (window_light_class = residential_g1), member of CityModel torino_dt_v2.5
--   13 thematic surfaces (2 roofs, 1 ground, 2 gable ends, 8 wall pieces), each with an
--      ng3_thematic_surface + ng3_cityobject row, 26 surface_geometry rows (13 roots + 13 polygons)
--   1 ThermalZone b_10050_zone_0 (ng3_building_partition), 3 qualified attributes,
--      an LoD2 solid (15 surface_geometry rows), 13 boundary surfaces (*_tz) with their own
--      ng3_thematic_surface/ng3_cityobject rows and 26 surface_geometry rows
--   2 layered constructions (RES_SINGLE_1991-2000_E_PIE_wall / _roof, U-value only, no layers)
--      in the library torino_constructions
--   0 Dynamizers owned by the building or its zone; 1 Dynamizer reached by naming convention
--      (DYN_window_light_residential_g1, inline time-value pairs, no FK to the building)
-- Empty for b_10050 (checked): opening, building_installation, room, address, appearance,
--   textureparam, external_reference, ng3_occupants, ng3_schedule, ng3_layer, ng3_material,
--   ng3_optical_property, ng3_energy_perf_cert, ng3_refurbishment_measure, ng3_device, usage zones.
--
-- Totals over Q1-Q7 (distinct):
--   23 tables = 8 CityGML core  (cityobject, objectclass, building, cityobject_genericattrib,
--                                cityobject_member, citymodel, thematic_surface, surface_geometry)
--             + 8 Energy ADE    (ng3_building, ng3_cityobject, ng3_thematic_surface,
--                                ng3_layered_construction, ng3_library, ng3_building_partition,
--                                ng3_qualified_attribute, ng3_them_surf_to_thermal_zone)
--             + 5 Dynamizer ADE (dym_cityobject, dym_dynamizer, dym_timeseries,
--                                dym_atomictimeseries, dym_sensorconnection)
--             + 2 cim_ts        (series, observation)
--   32 FK constraints = 10 core + 14 Energy ADE + 7 Dynamizer + 1 cim_ts
--   + 2 joins with NO FK: window_light_class -> Dynamizer gml:id, and
--     dym_sensorconnection.sensorid (text) -> cim_ts.series.id
-- =====================================================================================


-- -------------------------------------------------------------------------------------
-- Q1  Building: core + Energy ADE building + city model + generic attributes
--     8 tables, 7 joins, 7 FKs                                   -> 1 row per generic attribute
-- -------------------------------------------------------------------------------------
SELECT oc.classname,
       co.*,                                   -- cityobject: gmlid, envelope, lineage, dates ...
       b.*,                                    -- building: class, function, height, storeys ...
       nb.*,                                   -- Energy ADE AbstractBuilding extension
       nco.*,                                  -- Energy ADE CityObject extension
       cm.gmlid AS citymodel_gmlid,
       ga.attrname, ga.datatype, ga.strval, ga.intval, ga.realval, ga.unit
FROM citydb.cityobject co
JOIN      citydb.objectclass              oc  ON oc.id  = co.objectclass_id     -- FK cityobject_objectclass_fk
JOIN      citydb.building                 b   ON b.id   = co.id                 -- FK building_cityobject_fk
LEFT JOIN citydb.ng3_building             nb  ON nb.id  = b.id                  -- FK ng3_bdg_fk
LEFT JOIN citydb.ng3_cityobject           nco ON nco.id = co.id                 -- FK ng3_cto_fk
LEFT JOIN citydb.cityobject_member        cmm ON cmm.cityobject_id = co.id      -- FK cityobject_member_fk
LEFT JOIN citydb.citymodel                cm  ON cm.id  = cmm.citymodel_id      -- FK cityobject_member_fk1
LEFT JOIN citydb.cityobject_genericattrib ga  ON ga.cityobject_id = co.id       -- FK genericattrib_cityobj_fk
WHERE co.gmlid = 'b_10050';


-- -------------------------------------------------------------------------------------
-- Q2  Building boundary surfaces (LoD2) + Energy ADE surface data + construction + library
--     11 table references (8 distinct tables), 10 joins, 10 FKs   -> 13 rows
-- -------------------------------------------------------------------------------------
SELECT ts_co.gmlid  AS surface_gmlid,
       oc.classname AS surface_class,
       ts.*,                                   -- thematic_surface: building_id, lod2_multi_surface_id
       nts.*,                                  -- area, azimuth, inclination, is_adiabatic ...
       lc_co.gmlid  AS construction_gmlid,
       lc.u_value, lc.u_value_uom, lc.g_value, lc.glazing_ratio,
       lib_co.gmlid AS library_gmlid
FROM citydb.cityobject co
JOIN      citydb.building                 b      ON b.id      = co.id                       -- FK building_cityobject_fk
JOIN      citydb.thematic_surface         ts     ON ts.building_id = b.id                   -- FK them_surface_building_fk
JOIN      citydb.cityobject               ts_co  ON ts_co.id  = ts.id                       -- FK them_surface_cityobject_fk
JOIN      citydb.objectclass              oc     ON oc.id     = ts.objectclass_id           -- FK them_surface_objclass_fk
LEFT JOIN citydb.ng3_thematic_surface     nts    ON nts.id    = ts.id                       -- FK ng3_them_surf_fk
LEFT JOIN citydb.ng3_cityobject           nco    ON nco.id    = ts_co.id                    -- FK ng3_cto_fk
LEFT JOIN citydb.ng3_layered_construction lc     ON lc.id     = nco.layered_construction_id -- FK ng3_cto_lcns_fk
LEFT JOIN citydb.cityobject               lc_co  ON lc_co.id  = lc.id                       -- FK ng3_lcns_fk
LEFT JOIN citydb.ng3_library              lib    ON lib.id    = lc.library_id               -- FK ng3_lcns_lib_fk
LEFT JOIN citydb.cityobject               lib_co ON lib_co.id = lib.id                      -- FK ng3_lib_fk
WHERE co.gmlid = 'b_10050'
ORDER BY ts_co.gmlid;


-- -------------------------------------------------------------------------------------
-- Q3  Building geometry: every surface_geometry row under each surface's LoD2 MultiSurface
--     (the building row itself has no geometry; Torino keeps it on the thematic surfaces)
--     5 table references (4 distinct tables), 4 joins, 5 FKs      -> 26 rows (13 roots + 13 polygons)
--     pgAdmin: click the eye icon on the "geometry" column to see it on a map.
-- -------------------------------------------------------------------------------------
SELECT ts_co.gmlid AS surface_gmlid,
       sg.id, sg.parent_id, sg.root_id, sg.gmlid AS geometry_gmlid,
       sg.is_solid, sg.is_composite, sg.is_triangulated, sg.is_reverse, sg.is_xlink,
       ST_NPoints(sg.geometry) AS n_points,
       sg.geometry                                                     -- EPSG of the DB, with Z
FROM citydb.cityobject co
JOIN citydb.building         b     ON b.id     = co.id                       -- FK building_cityobject_fk
JOIN citydb.thematic_surface ts    ON ts.building_id = b.id                  -- FK them_surface_building_fk
JOIN citydb.cityobject       ts_co ON ts_co.id = ts.id                       -- FK them_surface_cityobject_fk
JOIN citydb.surface_geometry sg    ON sg.root_id = ts.lod2_multi_surface_id  -- FK them_surface_lod2msrf_fk
                                                                             --  + FK surface_geom_root_fk
WHERE co.gmlid = 'b_10050'
ORDER BY ts_co.gmlid, sg.id;


-- -------------------------------------------------------------------------------------
-- Q4  Energy ADE ThermalZone (ng3_building_partition) + qualified attributes + LoD2 solid
--     8 table references (7 distinct tables), 7 joins, 7 FKs      -> 3 rows (one per attribute)
-- -------------------------------------------------------------------------------------
SELECT tz_co.gmlid  AS thermal_zone_gmlid,
       oc.classname AS zone_class,
       tz.*,                                   -- is_heated, is_cooled, infiltration, schedules ...
       qa.type AS attribute, qa.value, qa.value_uom, qa.description,
       sg.solid_geometry AS zone_solid
FROM citydb.cityobject co
JOIN      citydb.building                b     ON b.id     = co.id                    -- FK building_cityobject_fk
JOIN      citydb.ng3_building            nb    ON nb.id    = b.id                     -- FK ng3_bdg_fk
JOIN      citydb.ng3_building_partition  tz    ON tz.building_id = nb.id              -- FK ng3_bdgp_bdg_fk
JOIN      citydb.cityobject              tz_co ON tz_co.id = tz.id                    -- FK ng3_bdgp_fk
JOIN      citydb.objectclass             oc    ON oc.id    = tz.objectclass_id        -- FK ng3_bdgp_oc_fk
LEFT JOIN citydb.surface_geometry        sg    ON sg.id    = tz.lod2_solid_id         -- FK ng3_bdgp_lod2_fk
LEFT JOIN citydb.ng3_qualified_attribute qa    ON qa.building_partition_id = tz.id    -- FK ng3_qatt_bdg_part_fk
WHERE co.gmlid = 'b_10050'
ORDER BY qa.type;


-- -------------------------------------------------------------------------------------
-- Q5  ThermalZone boundaries: zone -> link table -> thematic surface (*_tz) -> Energy ADE
--     surface data, construction, polygons
--     14 table references (11 distinct tables), 13 joins, 14 FKs   -> 13 rows (one polygon each)
-- -------------------------------------------------------------------------------------
SELECT tz_co.gmlid  AS thermal_zone_gmlid,
       bs_co.gmlid  AS boundary_gmlid,
       oc.classname AS boundary_class,
       nts.total_surf_area, nts.total_surf_area_uom, nts.azimuth, nts.inclination, nts.is_adiabatic,
       lc_co.gmlid  AS construction_gmlid, lc.u_value, lc.u_value_uom,
       sg.id AS polygon_id, sg.geometry
FROM citydb.cityobject co
JOIN      citydb.building                      b     ON b.id     = co.id                   -- FK building_cityobject_fk
JOIN      citydb.ng3_building                  nb    ON nb.id    = b.id                    -- FK ng3_bdg_fk
JOIN      citydb.ng3_building_partition        tz    ON tz.building_id = nb.id             -- FK ng3_bdgp_bdg_fk
JOIN      citydb.cityobject                    tz_co ON tz_co.id = tz.id                   -- FK ng3_bdgp_fk
JOIN      citydb.ng3_them_surf_to_thermal_zone l     ON l.thermal_zone_id = tz.id          -- FK ng3_thm_surf_to_tz_fk2
JOIN      citydb.thematic_surface              bs    ON bs.id    = l.thematic_surface_id   -- FK ng3_thm_surf_to_tz_fk1
JOIN      citydb.cityobject                    bs_co ON bs_co.id = bs.id                   -- FK them_surface_cityobject_fk
JOIN      citydb.objectclass                   oc    ON oc.id    = bs.objectclass_id       -- FK them_surface_objclass_fk
LEFT JOIN citydb.ng3_thematic_surface          nts   ON nts.id   = bs.id                   -- FK ng3_them_surf_fk
LEFT JOIN citydb.ng3_cityobject                nco   ON nco.id   = bs_co.id                -- FK ng3_cto_fk
LEFT JOIN citydb.ng3_layered_construction      lc    ON lc.id    = nco.layered_construction_id -- FK ng3_cto_lcns_fk
LEFT JOIN citydb.cityobject                    lc_co ON lc_co.id = lc.id                   -- FK ng3_lcns_fk
LEFT JOIN citydb.surface_geometry              sg    ON sg.root_id = bs.lod2_multi_surface_id   -- FK them_surface_lod2msrf_fk
                                                    AND sg.geometry IS NOT NULL                --  + FK surface_geom_root_fk
WHERE co.gmlid = 'b_10050'
ORDER BY bs_co.gmlid;


-- -------------------------------------------------------------------------------------
-- Q6  Dynamizers OWNED by the building or by its thermal zones (real FKs)
--     owner -> dym_cityobject -> dym_dynamizer -> time series (inline) or sensor -> cim_ts
--     9 distinct tables (cim_ts.observation only in the count), 8 FKs + 1 join without FK
--     -> 0 rows for b_10050 (only the Energy Center zones own Dynamizers).
--        To see it return rows, use 'bldg_a7cc5b1b-d29d-465e-a472-d679d9f963d6'
--        (41 zones, 255 Dynamizers, values in cim_ts).
-- -------------------------------------------------------------------------------------
WITH owner AS (                                    -- the building + its thermal zones
    SELECT co.id
    FROM citydb.cityobject co
    WHERE co.gmlid = 'b_10050'
    UNION
    SELECT tz.id
    FROM citydb.cityobject co
    JOIN citydb.ng3_building_partition tz ON tz.building_id = co.id          -- FK ng3_bdgp_bdg_fk
                                                                             --  (ng3_building.id = cityobject.id)
    WHERE co.gmlid = 'b_10050'
)
SELECT own_co.gmlid AS owner_gmlid,
       d_co.gmlid   AS dynamizer_gmlid,
       d.attributeref, d.starttime, d.endtime,
       t.objectclass_id AS timeseries_class,                  -- 12003 Atomic / 12004 Composite
       ats.dynamicdatatvp IS NOT NULL AS has_inline_values,
       sc.servicetype, sc.linktoobservation, sc.sensorlocation, sc.sensorid,
       s.property, s.uom, s.run, s.step,
       (SELECT count(*) FROM cim_ts.observation o WHERE o.series_id = s.id) AS n_values  -- FK observation_series_id_fkey
FROM owner
JOIN      citydb.cityobject           own_co ON own_co.id = owner.id
JOIN      citydb.dym_cityobject       dco    ON dco.id    = owner.id              -- FK dym_cityobject_fk
JOIN      citydb.dym_dynamizer        d      ON d.cityobject_dynamizers_id = dco.id  -- FK dym_dynami_cityob_dynam_fk
JOIN      citydb.cityobject           d_co   ON d_co.id   = d.id                  -- FK dym_dynamizer_fk
LEFT JOIN citydb.dym_timeseries       t      ON t.id      = d.dynamicdata_id      -- FK dym_dynamizer_dynamicda_fk
LEFT JOIN citydb.dym_atomictimeseries ats    ON ats.id    = t.id                  -- FK dym_atomictimeseries_fk
LEFT JOIN citydb.dym_sensorconnection sc     ON sc.id     = d.linktosensor_id     -- FK dym_dynamizer_linktosen_fk
LEFT JOIN cim_ts.series               s      ON s.id::text = sc.sensorid          -- NO FK (sensorid is text)
ORDER BY own_co.gmlid, d_co.gmlid;
-- the values of one series (cim_ts.observation -> cim_ts.series, FK observation_series_id_fkey):
-- SELECT o.ts, o.value FROM cim_ts.observation o WHERE o.series_id = <sensorid> ORDER BY o.ts;


-- -------------------------------------------------------------------------------------
-- Q7  Dynamizer reached by NAMING CONVENTION (no FK to the building)
--     building generic attribute window_light_class = <class>
--       -> Dynamizer gml:id DYN_window_light_<class>, which animates the X3DMaterial
--          mat_window_<class> (see attributeref) on the window polygons of that class.
--     7 table references (5 distinct tables), 6 joins, 5 FKs + 1 join without FK -> 1 row
-- -------------------------------------------------------------------------------------
SELECT co.gmlid     AS building_gmlid,
       ga.strval    AS window_light_class,
       d_co.gmlid   AS dynamizer_gmlid,
       d.attributeref, d.starttime, d.endtime,
       t_co.gmlid   AS timeseries_gmlid,
       ats.dynamicdatatvp                                     -- TimeseriesTVP XML (time, colour)
FROM citydb.cityobject co
JOIN      citydb.cityobject_genericattrib ga   ON ga.cityobject_id = co.id         -- FK genericattrib_cityobj_fk
                                              AND ga.attrname = 'window_light_class'
JOIN      citydb.cityobject               d_co ON d_co.gmlid = 'DYN_window_light_' || ga.strval  -- NO FK
JOIN      citydb.dym_dynamizer            d    ON d.id    = d_co.id                -- FK dym_dynamizer_fk
LEFT JOIN citydb.dym_timeseries           t    ON t.id    = d.dynamicdata_id       -- FK dym_dynamizer_dynamicda_fk
LEFT JOIN citydb.cityobject               t_co ON t_co.id = t.id                   -- FK dym_timeseries_fk
LEFT JOIN citydb.dym_atomictimeseries     ats  ON ats.id  = t.id                   -- FK dym_atomictimeseries_fk
WHERE co.gmlid = 'b_10050';


-- -------------------------------------------------------------------------------------
-- Q7b The same Dynamizer, with its inline time-value pairs expanded into rows
--     (XML parsing only, no extra tables)                          -> 1 row per change of colour
-- -------------------------------------------------------------------------------------
SELECT d_co.gmlid AS dynamizer_gmlid,
       (xpath('/tsml:TimeValuePair/tsml:time/text()',    p, ns))[1]::text::timestamptz AS ts,
       (xpath('/tsml:TimeValuePair/tsml:value/text()',   p, ns))[1]::text              AS rgb,
       (xpath('/tsml:TimeValuePair/tsml:comment/text()', p, ns))[1]::text              AS state
FROM citydb.cityobject co
JOIN citydb.cityobject_genericattrib ga   ON ga.cityobject_id = co.id AND ga.attrname = 'window_light_class'
JOIN citydb.cityobject               d_co ON d_co.gmlid = 'DYN_window_light_' || ga.strval
JOIN citydb.dym_dynamizer            d    ON d.id   = d_co.id
JOIN citydb.dym_atomictimeseries     ats  ON ats.id = d.dynamicdata_id
CROSS JOIN LATERAL (SELECT ARRAY[ARRAY['tsml', 'http://www.opengis.net/tsml/1.0']] AS ns) n
CROSS JOIN LATERAL unnest(xpath('//tsml:TimeValuePair', ats.dynamicdatatvp::xml, n.ns)) AS p
WHERE co.gmlid = 'b_10050'
ORDER BY ts;


-- -------------------------------------------------------------------------------------
-- Q8  Row count per table for the building (what Q1-Q7 return, in one list)
-- -------------------------------------------------------------------------------------
WITH bld AS (SELECT id FROM citydb.cityobject WHERE gmlid = 'b_10050'),
     tz  AS (SELECT id FROM citydb.ng3_building_partition WHERE building_id IN (SELECT id FROM bld)),
     ts  AS (SELECT id, lod2_multi_surface_id FROM citydb.thematic_surface WHERE building_id IN (SELECT id FROM bld)),
     zs  AS (SELECT t.id, t.lod2_multi_surface_id
             FROM citydb.ng3_them_surf_to_thermal_zone l
             JOIN citydb.thematic_surface t ON t.id = l.thematic_surface_id
             WHERE l.thermal_zone_id IN (SELECT id FROM tz)),
     allco AS (SELECT id FROM bld UNION SELECT id FROM tz UNION SELECT id FROM ts UNION SELECT id FROM zs)
SELECT 'cityobject (building, zone, 26 surfaces)' AS tbl, count(*) FROM citydb.cityobject WHERE id IN (SELECT id FROM allco)
UNION ALL SELECT 'building',                      count(*) FROM citydb.building WHERE id IN (SELECT id FROM bld)
UNION ALL SELECT 'cityobject_genericattrib',      count(*) FROM citydb.cityobject_genericattrib WHERE cityobject_id IN (SELECT id FROM allco)
UNION ALL SELECT 'cityobject_member',             count(*) FROM citydb.cityobject_member WHERE cityobject_id IN (SELECT id FROM bld)
UNION ALL SELECT 'thematic_surface (building)',   count(*) FROM ts
UNION ALL SELECT 'thematic_surface (zone *_tz)',  count(*) FROM zs
UNION ALL SELECT 'surface_geometry (building)',   count(*) FROM citydb.surface_geometry WHERE root_id IN (SELECT lod2_multi_surface_id FROM ts)
UNION ALL SELECT 'surface_geometry (zone solid)', count(*) FROM citydb.surface_geometry WHERE root_id IN (SELECT lod2_solid_id FROM citydb.ng3_building_partition WHERE id IN (SELECT id FROM tz))
UNION ALL SELECT 'surface_geometry (zone surfaces)', count(*) FROM citydb.surface_geometry WHERE root_id IN (SELECT lod2_multi_surface_id FROM zs)
UNION ALL SELECT 'ng3_building',                  count(*) FROM citydb.ng3_building WHERE id IN (SELECT id FROM bld)
UNION ALL SELECT 'ng3_cityobject',                count(*) FROM citydb.ng3_cityobject WHERE id IN (SELECT id FROM allco)
UNION ALL SELECT 'ng3_thematic_surface',          count(*) FROM citydb.ng3_thematic_surface WHERE id IN (SELECT id FROM ts UNION SELECT id FROM zs)
UNION ALL SELECT 'ng3_building_partition',        count(*) FROM tz
UNION ALL SELECT 'ng3_qualified_attribute',       count(*) FROM citydb.ng3_qualified_attribute WHERE building_partition_id IN (SELECT id FROM tz) OR building_id IN (SELECT id FROM bld)
UNION ALL SELECT 'ng3_them_surf_to_thermal_zone', count(*) FROM citydb.ng3_them_surf_to_thermal_zone WHERE thermal_zone_id IN (SELECT id FROM tz)
UNION ALL SELECT 'ng3_layered_construction',      count(DISTINCT layered_construction_id) FROM citydb.ng3_cityobject WHERE id IN (SELECT id FROM allco)
UNION ALL SELECT 'dym_dynamizer (owned)',         count(*) FROM citydb.dym_dynamizer WHERE cityobject_dynamizers_id IN (SELECT id FROM allco)
UNION ALL SELECT 'dym_dynamizer (window class)',  count(*) FROM citydb.cityobject_genericattrib ga
                                                  JOIN citydb.cityobject d ON d.gmlid = 'DYN_window_light_' || ga.strval
                                                  WHERE ga.cityobject_id IN (SELECT id FROM bld) AND ga.attrname = 'window_light_class';
