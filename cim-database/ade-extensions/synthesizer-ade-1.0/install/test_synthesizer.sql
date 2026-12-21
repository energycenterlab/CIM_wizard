-- Test of the registered Synthesizer ADE 1.1: two syntheses of one city model give the same building two
-- archetypes at once (TABULA and URBEM), each through its own feature calculator method, and two alternative
-- LoD1 solids plus a LoD0 footprint (geometry estimates, 1.1); then the deletes.
-- Everything is created inside one transaction and ROLLED BACK: it leaves only sequence gaps.
-- Needs sql/syn_views.sql and sql/syn_functions.sql applied first. Stops at the first failed ASSERT.
--
--   docker exec -i <container> psql -U cim_wizard_user -d citydb -v ON_ERROR_STOP=1 < install/test_synthesizer.sql
\set QUIET on
BEGIN;

-- a stub city model and a stub building (not the real Torino model)
CREATE TEMP TABLE t_ids (k text PRIMARY KEY, id bigint) ON COMMIT DROP;
INSERT INTO t_ids VALUES ('model', nextval('citydb.citymodel_seq')), ('b1', nextval('citydb.cityobject_seq')),
    ('m_tabula', nextval('citydb.cityobject_seq')), ('m_urbem', nextval('citydb.cityobject_seq')),
    ('s_tabula', nextval('citydb.cityobject_seq')), ('s_urbem', nextval('citydb.cityobject_seq'));
INSERT INTO citydb.citymodel (id, gmlid, name, creation_date)
SELECT id, 'syn_test_model', 'syn test model', now() FROM t_ids WHERE k = 'model';
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, creation_date, lineage)
SELECT id, 26, 'syn_test_b1', now(), 'syn_test' FROM t_ids WHERE k = 'b1';
INSERT INTO citydb.building (id, objectclass_id, building_root_id)
SELECT id, 26, id FROM t_ids WHERE k = 'b1';

-- two feature calculator methods (object class 14002); gml:id = the calculator method's name
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, name, creation_date)
SELECT id, 14002, g, n, now() FROM t_ids JOIN (VALUES
    ('m_tabula', 'archetype.from_tabula_rules', 'TABULA/EPISCOPE period and size-class rules'),
    ('m_urbem',  'archetype.from_urbem_rules',  'URBEM catalogue, period split by years')) v(k, g, n) USING (k);
INSERT INTO citydb.syn_synthesismethod (id, methodtype, methodtype_codespace, softwarename, softwareversion, targetproperty)
SELECT id, 'lookupTable', 'http://www.polito.it/cim/ade/synthesizer/1.0/codelists/MethodType.xml', 'cis', '1', 'cim:archetype'
FROM t_ids WHERE k IN ('m_tabula', 'm_urbem');

-- two syntheses (object class 14003), both members of the same city model, each with its one step
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, creation_date)
SELECT id, 14003, g, now() FROM t_ids JOIN (VALUES ('s_tabula', 'TS_tabula_test'), ('s_urbem', 'TS_urbem_test')) v(k, g) USING (k);
INSERT INTO citydb.syn_synthesis (id, status, purpose, randomseed)
SELECT id, 'active', 'archetype assignment', 42 FROM t_ids WHERE k IN ('s_tabula', 's_urbem');
INSERT INTO citydb.cityobject_member (citymodel_id, cityobject_id)
SELECT (SELECT id FROM t_ids WHERE k = 'model'), id FROM t_ids WHERE k IN ('s_tabula', 's_urbem', 'b1');
INSERT INTO citydb.syn_synthesisstep (synthesis_step_id, method_id, stepnumber)
SELECT s.id, m.id, 1 FROM t_ids s JOIN t_ids m ON (s.k, m.k) IN (('s_tabula', 'm_tabula'), ('s_urbem', 'm_urbem'));

-- the building gets one archetype and one wall U-value per synthesis (same attribute names in both)
INSERT INTO citydb.syn_cityobject (id) SELECT id FROM t_ids WHERE k = 'b1';
INSERT INTO citydb.syn_attributeestimate
    (cityobject_attributeestim_id, synthesis_id, method_id, targetproperty, value, numericvalue, numericvalue_uom, dataorigin)
SELECT b.id, s.id, m.id, v.prop, v.txt, v.num, v.uom, 'estimated'
FROM (VALUES
    ('s_tabula', 'm_tabula', 'cim:archetype', 'IT.MidClim.MFH.02.Gen', NULL::numeric, NULL),
    ('s_tabula', 'm_tabula', 'cim:uWall',     NULL, 1.15, 'W/(m2K)'),
    ('s_urbem',  'm_urbem',  'cim:archetype', 'RES_APPBLOCK_1931-1940_E_PIE', NULL, NULL),
    ('s_urbem',  'm_urbem',  'cim:uWall',     NULL, 1.30, 'W/(m2K)')) v(sk, mk, prop, txt, num, uom)
JOIN t_ids s ON s.k = v.sk JOIN t_ids m ON m.k = v.mk JOIN t_ids b ON b.k = 'b1';

-- 1.1: alternative geometries of the same building. A 10 m x 10 m box as a surface_geometry tree
-- (root + 6 polygons), as 3DCityDB stores a solid; and an inline LoD0 footprint (geometry_other_geom).
CREATE FUNCTION pg_temp.syn_test_box(owner bigint, h double precision) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    root bigint := nextval('citydb.surface_geometry_seq');
    f text;
BEGIN
    INSERT INTO citydb.surface_geometry (id, parent_id, root_id, is_solid, is_composite, is_triangulated, is_xlink, is_reverse, cityobject_id)
    VALUES (root, NULL, root, 1, 0, 0, 0, 0, owner);
    FOREACH f IN ARRAY ARRAY[
        'POLYGON Z ((0 0 0, 0 10 0, 10 10 0, 10 0 0, 0 0 0))',
        format('POLYGON Z ((0 0 %s, 10 0 %s, 10 10 %s, 0 10 %s, 0 0 %s))', h, h, h, h, h),
        format('POLYGON Z ((0 0 0, 10 0 0, 10 0 %s, 0 0 %s, 0 0 0))', h, h),
        format('POLYGON Z ((10 0 0, 10 10 0, 10 10 %s, 10 0 %s, 10 0 0))', h, h),
        format('POLYGON Z ((10 10 0, 0 10 0, 0 10 %s, 10 10 %s, 10 10 0))', h, h),
        format('POLYGON Z ((0 10 0, 0 0 0, 0 0 %s, 0 10 %s, 0 10 0))', h, h)] LOOP
        INSERT INTO citydb.surface_geometry (id, parent_id, root_id, is_solid, is_composite, is_triangulated, is_xlink, is_reverse, geometry, cityobject_id)
        VALUES (nextval('citydb.surface_geometry_seq'), root, root, 0, 0, 0, 0, 0,
                ST_Translate(ST_SetSRID(ST_GeomFromText(f), 32632), 395000, 4990000, 240), owner);
    END LOOP;
    RETURN root;
END $$;
INSERT INTO t_ids VALUES ('m_box', nextval('citydb.cityobject_seq'));
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, name, creation_date)
SELECT id, 14002, 'add_building_boxes', 'LoD1 box: footprint extruded by the height', now() FROM t_ids WHERE k = 'm_box';
INSERT INTO citydb.syn_synthesismethod (id, methodtype, softwarename, targetproperty)
SELECT id, 'rule', 'cis', 'bldg:lod1Solid' FROM t_ids WHERE k = 'm_box';
INSERT INTO citydb.syn_geometryestimate
    (cityobject_geometryestima_id, synthesis_id, method_id, targetproperty, lod, geometry_brep_id, dataorigin, input)
SELECT b.id, s.id, m.id, 'bldg:lod1Solid', 1, pg_temp.syn_test_box(b.id, v.h), 'derived', 'cim:height'
FROM (VALUES ('s_tabula', 15.0), ('s_urbem', 18.0)) v(sk, h)
JOIN t_ids s ON s.k = v.sk JOIN t_ids m ON m.k = 'm_box' JOIN t_ids b ON b.k = 'b1';
INSERT INTO citydb.syn_geometryestimate
    (cityobject_geometryestima_id, synthesis_id, method_id, targetproperty, lod, geometry_other_geom, dataorigin)
SELECT b.id, s.id, m.id, 'bldg:lod0FootPrint', 0,
       ST_SetSRID(ST_GeomFromText('POLYGON Z ((395000 4990000 240, 395010 4990000 240, 395010 4990010 240, 395000 4990010 240, 395000 4990000 240))'), 32632),
       'derived'
FROM t_ids s JOIN t_ids m ON m.k = 'm_box' JOIN t_ids b ON b.k = 'b1' WHERE s.k = 's_urbem';

\echo '== one building, two syntheses at once (view syn_attribute_value)'
\set QUIET off
SELECT synthesis, citymodel, cityobject, attribute, coalesce(value, numericvalue || ' ' || uom) AS value, method
FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1' ORDER BY attribute, synthesis;

\echo '== side by side'
SELECT cityobject,
       max(value) FILTER (WHERE synthesis = 'TS_tabula_test' AND attribute = 'cim:archetype') AS tabula_archetype,
       max(value) FILTER (WHERE synthesis = 'TS_urbem_test'  AND attribute = 'cim:archetype') AS urbem_archetype,
       max(numericvalue) FILTER (WHERE synthesis = 'TS_tabula_test' AND attribute = 'cim:uWall') AS tabula_u_wall,
       max(numericvalue) FILTER (WHERE synthesis = 'TS_urbem_test'  AND attribute = 'cim:uWall') AS urbem_u_wall
FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1' GROUP BY cityobject;
\set QUIET on

\echo '== the same building, two alternative geometries (view syn_geometry_value)'
\set QUIET off
SELECT synthesis, cityobject, target_property, lod, GeometryType(geom) AS geom_type, ST_NumGeometries(geom) AS parts,
       round(ST_ZMax(geom)::numeric - 240, 1) AS height_m, method
FROM citydb.syn_geometry_value WHERE cityobject = 'syn_test_b1' ORDER BY lod DESC, synthesis;
\set QUIET on

DO $$ BEGIN
    ASSERT (SELECT count(*) FROM citydb.syn_geometry_value WHERE cityobject = 'syn_test_b1') = 3, 'expected 3 geometry estimates';
    ASSERT (SELECT round(ST_ZMax(geom)::numeric - 240, 1) FROM citydb.syn_geometry_value
            WHERE cityobject = 'syn_test_b1' AND synthesis = 'TS_urbem_test' AND lod = 1) = 18.0, 'URBEM box should be 18 m';
    ASSERT (SELECT ST_NumGeometries(geom) FROM citydb.syn_geometry_value
            WHERE cityobject = 'syn_test_b1' AND synthesis = 'TS_tabula_test') = 6, 'TABULA box should have 6 faces';
    ASSERT (SELECT count(*) FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1') = 4, 'expected 4 estimates';
    ASSERT (SELECT count(DISTINCT synthesis) FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1') = 2, 'expected 2 syntheses';
END $$;

\echo '== drop TS_urbem_test with syn_drop_synthesis()'
\set QUIET off
SELECT * FROM citydb.syn_drop_synthesis('TS_urbem_test');
\set QUIET on
DO $$ BEGIN
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'TS_urbem_test'), 'synthesis object still there';
    ASSERT (SELECT count(*) FROM citydb.syn_geometryestimate g JOIN citydb.cityobject b ON b.id = g.cityobject_geometryestima_id
            WHERE b.gmlid = 'syn_test_b1') = 1, 'only the TABULA box should remain';
    ASSERT (SELECT count(*) FROM citydb.surface_geometry sg JOIN citydb.cityobject b ON b.id = sg.cityobject_id
            WHERE b.gmlid = 'syn_test_b1') = 7, 'the URBEM box surfaces should be gone, the TABULA ones kept (7 rows)';
    ASSERT (SELECT count(*) FROM citydb.syn_attributeestimate e JOIN citydb.cityobject b ON b.id = e.cityobject_attributeestim_id
            WHERE b.gmlid = 'syn_test_b1') = 2, 'TABULA estimates should remain, URBEM ones should be gone';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_attributeestimate WHERE synthesis_id IS NULL), 'orphan estimates left';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_synthesisstep st LEFT JOIN citydb.syn_synthesis s ON s.id = st.synthesis_step_id
            WHERE s.id IS NULL), 'orphan steps left';
    ASSERT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'archetype.from_urbem_rules'), 'shared method was deleted';
    ASSERT (SELECT count(*) FROM citydb.cityobject_member m JOIN citydb.cityobject c ON c.id = m.cityobject_id
            WHERE c.gmlid LIKE 'TS\_%\_test') = 1, 'model membership of the dropped synthesis left behind';
END $$;
\echo '   ok: URBEM estimates, geometries, step and membership gone; TABULA ones and the methods kept'

\echo '== a parent synthesis cannot be dropped'
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, creation_date)
VALUES (nextval('citydb.cityobject_seq'), 14003, 'TS_child_test', now());
INSERT INTO citydb.syn_synthesis (id, parentsynthesis_id)
SELECT c.id, p.id FROM citydb.cityobject c, citydb.cityobject p WHERE c.gmlid = 'TS_child_test' AND p.gmlid = 'TS_tabula_test';
DO $$ BEGIN
    BEGIN
        PERFORM citydb.syn_drop_synthesis('TS_tabula_test');
        RAISE EXCEPTION 'drop of a parent synthesis was not refused';
    EXCEPTION WHEN raise_exception THEN
        ASSERT SQLERRM LIKE '%is the parent of TS_child_test%', 'unexpected error: ' || SQLERRM;
    END;
END $$;
\echo '   ok: refused'

\echo '== delete the building with del_cityobject()'
SELECT citydb.del_cityobject(ARRAY(SELECT id FROM citydb.cityobject WHERE gmlid = 'syn_test_b1')) IS NOT NULL AS deleted;
DO $$ BEGIN
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'syn_test_b1'), 'building still there';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_cityobject s LEFT JOIN citydb.cityobject c ON c.id = s.id WHERE c.id IS NULL),
        'syn_cityobject row left behind';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_attributeestimate e LEFT JOIN citydb.syn_cityobject s
            ON s.id = e.cityobject_attributeestim_id WHERE s.id IS NULL), 'estimates of the deleted building left behind';
    ASSERT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'TS_tabula_test'), 'synthesis deleted with the building';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_geometryestimate g LEFT JOIN citydb.syn_cityobject s
            ON s.id = g.cityobject_geometryestima_id WHERE s.id IS NULL), 'geometry estimates of the deleted building left behind';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.surface_geometry sg JOIN t_ids t ON t.id = sg.cityobject_id WHERE t.k = 'b1'),
        'surface_geometry of the deleted building left behind';
END $$;
\echo '   ok: the building took its estimates and geometry estimates with it; the synthesis and the methods stay'

\echo '== delete a method with del_cityobject()'
SELECT citydb.del_cityobject(ARRAY(SELECT id FROM citydb.cityobject WHERE gmlid = 'archetype.from_tabula_rules')) IS NOT NULL AS deleted;
DO $$ BEGIN
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_synthesismethod m JOIN citydb.cityobject c ON c.id = m.id
            WHERE c.gmlid = 'archetype.from_tabula_rules'), 'method still there';
    ASSERT EXISTS (SELECT 1 FROM citydb.syn_synthesisstep st JOIN citydb.cityobject s ON s.id = st.synthesis_step_id
            WHERE s.gmlid = 'TS_tabula_test' AND st.method_id IS NULL), 'the step should remain, without its method';
END $$;
\echo '   ok: the step stays with method_id NULL'

ROLLBACK;
\echo '== all checks passed; rolled back'
