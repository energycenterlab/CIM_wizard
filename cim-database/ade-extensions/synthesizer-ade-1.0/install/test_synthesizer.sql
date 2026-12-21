-- Test of the registered Synthesizer ADE: two syntheses of one city model give the same building two
-- archetypes at once (TABULA and URBEM), each through its own feature calculator method; then the deletes.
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

DO $$ BEGIN
    ASSERT (SELECT count(*) FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1') = 4, 'expected 4 estimates';
    ASSERT (SELECT count(DISTINCT synthesis) FROM citydb.syn_attribute_value WHERE cityobject = 'syn_test_b1') = 2, 'expected 2 syntheses';
END $$;

\echo '== drop TS_urbem_test with syn_drop_synthesis()'
\set QUIET off
SELECT * FROM citydb.syn_drop_synthesis('TS_urbem_test');
\set QUIET on
DO $$ BEGIN
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'TS_urbem_test'), 'synthesis object still there';
    ASSERT (SELECT count(*) FROM citydb.syn_attributeestimate e JOIN citydb.cityobject b ON b.id = e.cityobject_attributeestim_id
            WHERE b.gmlid = 'syn_test_b1') = 2, 'TABULA estimates should remain, URBEM ones should be gone';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_attributeestimate WHERE synthesis_id IS NULL), 'orphan estimates left';
    ASSERT NOT EXISTS (SELECT 1 FROM citydb.syn_synthesisstep st LEFT JOIN citydb.syn_synthesis s ON s.id = st.synthesis_step_id
            WHERE s.id IS NULL), 'orphan steps left';
    ASSERT EXISTS (SELECT 1 FROM citydb.cityobject WHERE gmlid = 'archetype.from_urbem_rules'), 'shared method was deleted';
    ASSERT (SELECT count(*) FROM citydb.cityobject_member m JOIN citydb.cityobject c ON c.id = m.cityobject_id
            WHERE c.gmlid LIKE 'TS\_%\_test') = 1, 'model membership of the dropped synthesis left behind';
END $$;
\echo '   ok: URBEM estimates, step and membership gone; TABULA estimates and both methods kept'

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
END $$;
\echo '   ok: the building took its estimates with it; the synthesis and the methods stay'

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
