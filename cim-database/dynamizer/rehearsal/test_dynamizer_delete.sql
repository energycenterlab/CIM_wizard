-- Rehearsal test for the Dynamizer ADE (prefix dym) next to the Energy ADE (ng3).
-- Builds Building -> energy:ThermalZone -> dym:Dynamizer (+ SensorConnection, AtomicTimeseries,
-- generic attributes), deletes in four ways and prints what is left. Ends with ROLLBACK, so
-- only sequence values move.
--
--   ssh eclabuser@130.192.238.11 'docker exec -i citydb-v4-dynclone psql -U cim_wizard_user -d citydb -v ON_ERROR_STOP=1' < test_dynamizer_delete.sql
--
-- "state" counts rows: building, zone (cityobject + ng3_building_partition), zone generic
-- attribute, dym_cityobject hook row, dynamizer (cityobject + dym_dynamizer), dynamizer generic
-- attribute, timeseries (cityobject + dym_timeseries + dym_atomictimeseries), sensor connection.
-- Everything present = 1 2 1 1 2 1 3 1.

\pset footer off
BEGIN;

CREATE FUNCTION pg_temp.mk(tag text)
RETURNS TABLE (bldg bigint, zone bigint, dyn bigint, ts bigint, sc bigint)
LANGUAGE plpgsql AS $$
DECLARE b bigint; z bigint; d bigint; t bigint; s bigint;
BEGIN
  INSERT INTO citydb.cityobject (objectclass_id, gmlid, lineage)
    VALUES (26, 'REH_B_' || tag, 'dyn_rehearsal') RETURNING id INTO b;
  INSERT INTO citydb.building (id, objectclass_id, building_root_id) VALUES (b, 26, b);
  INSERT INTO citydb.ng3_building (id) VALUES (b);  -- Energy ADE hook row the zone points to

  INSERT INTO citydb.cityobject (objectclass_id, gmlid, lineage)
    VALUES (11081, 'REH_TZ_' || tag, 'dyn_rehearsal') RETURNING id INTO z;
  INSERT INTO citydb.ng3_building_partition (id, objectclass_id, building_id, is_heated, is_cooled)
    VALUES (z, 11081, b, 1, 1);
  INSERT INTO citydb.cityobject_genericattrib (attrname, datatype, realval, unit, cityobject_id)
    VALUES ('airTemperature', 6, 21.4, 'Cel', z);
  INSERT INTO citydb.dym_cityobject (id) VALUES (z);

  INSERT INTO citydb.dym_sensorconnection (sensorid, servicetype, linktoobservation, sensorlocation)
    VALUES ('17', 'CIM-TS', 'http://130.192.238.11:8012/timeseries/17', '#REH_TZ_' || tag)
    RETURNING id INTO s;

  INSERT INTO citydb.cityobject (objectclass_id, gmlid, lineage)
    VALUES (12003, 'REH_TS_' || tag, 'dyn_rehearsal') RETURNING id INTO t;
  INSERT INTO citydb.dym_timeseries (id, objectclass_id) VALUES (t, 12003);
  INSERT INTO citydb.dym_atomictimeseries (id, dynamicdatatvp) VALUES (t, '<test/>');

  INSERT INTO citydb.cityobject (objectclass_id, gmlid, lineage)
    VALUES (12000, 'REH_DYN_' || tag, 'dyn_rehearsal') RETURNING id INTO d;
  INSERT INTO citydb.dym_dynamizer (id, attributeref, starttime, endtime,
                                    cityobject_dynamizers_id, linktosensor_id, dynamicdata_id)
    VALUES (d, '//energy:ThermalZone[@gml:id=''REH_TZ_' || tag
               || ''']/gen:measureAttribute[@name=''airTemperature'']/gen:value',
            '2025-01-01T00:00:00+01:00', '2026-01-01T00:00:00+01:00', z, s, t);
  INSERT INTO citydb.cityobject_genericattrib (attrname, datatype, strval, cityobject_id)
    VALUES ('observationProperty', 1, 'air_temperature', d);

  RETURN QUERY SELECT b, z, d, t, s;
END $$;

CREATE FUNCTION pg_temp.state(b bigint, z bigint, d bigint, t bigint, s bigint)
RETURNS text LANGUAGE sql AS $$
  SELECT concat_ws(' ',
    (SELECT count(*) FROM citydb.cityobject WHERE id = b),
    (SELECT count(*) FROM citydb.cityobject WHERE id = z)
      + (SELECT count(*) FROM citydb.ng3_building_partition WHERE id = z),
    (SELECT count(*) FROM citydb.cityobject_genericattrib WHERE cityobject_id = z),
    (SELECT count(*) FROM citydb.dym_cityobject WHERE id = z),
    (SELECT count(*) FROM citydb.cityobject WHERE id = d)
      + (SELECT count(*) FROM citydb.dym_dynamizer WHERE id = d),
    (SELECT count(*) FROM citydb.cityobject_genericattrib WHERE cityobject_id = d),
    (SELECT count(*) FROM citydb.cityobject WHERE id = t)
      + (SELECT count(*) FROM citydb.dym_timeseries WHERE id = t)
      + (SELECT count(*) FROM citydb.dym_atomictimeseries WHERE id = t),
    (SELECT count(*) FROM citydb.dym_sensorconnection WHERE id = s))
$$;

CREATE TEMP TABLE ids AS
  SELECT 't1' AS tag, * FROM pg_temp.mk('t1') UNION ALL
  SELECT 't2', * FROM pg_temp.mk('t2') UNION ALL
  SELECT 't3', * FROM pg_temp.mk('t3') UNION ALL
  SELECT 't4', * FROM pg_temp.mk('t4');

SELECT tag, pg_temp.state(bldg, zone, dyn, ts, sc) AS "before (expect 1 2 1 1 2 1 3 1)" FROM ids ORDER BY tag;

-- envelope functions must run without error on zone and Dynamizer (no geometry -> NULL)
SELECT 'env zone' AS "check", citydb.env_cityobject(zone, 0, 0) IS NULL AS null_bbox FROM ids WHERE tag = 't1'
UNION ALL
SELECT 'env dynamizer', citydb.env_cityobject(dyn, 0, 0) IS NULL FROM ids WHERE tag = 't1';

-- T1 delete the zone           -> expect 1 0 0 0 0 0 0 0 (building stays)
SELECT count(*) AS t1_deleted FROM ids, LATERAL citydb.del_cityobject(ARRAY[zone], 0) WHERE tag = 't1';
-- T2 delete the building       -> expect 0 0 0 0 0 0 0 0 (Energy ADE cascades to its zone)
SELECT count(*) AS t2_deleted FROM ids, LATERAL citydb.del_cityobject(ARRAY[bldg], 0) WHERE tag = 't2';
-- T3 delete only the Dynamizer -> expect 1 2 1 1 0 0 0 0 (zone and its attribute stay)
SELECT count(*) AS t3_deleted FROM ids, LATERAL citydb.del_cityobject(ARRAY[dyn], 0) WHERE tag = 't3';
-- T4 delete one run by lineage, Dynamizers only (objectclass 12000)
--    -> t4 expect 1 2 1 1 0 0 0 0; this also removes the Dynamizers still left in t1..t3
SELECT count(*) AS t4_deleted FROM citydb.del_cityobjects_by_lineage('dyn_rehearsal', 12000);

SELECT tag, pg_temp.state(bldg, zone, dyn, ts, sc) AS "after" FROM ids ORDER BY tag;

SELECT 'orphan dym rows (expect 0)' AS "check",
  (SELECT count(*) FROM citydb.dym_dynamizer d LEFT JOIN citydb.cityobject c ON c.id = d.id WHERE c.id IS NULL)
  + (SELECT count(*) FROM citydb.dym_sensorconnection s WHERE NOT EXISTS
       (SELECT 1 FROM citydb.dym_dynamizer d WHERE d.linktosensor_id = s.id))
  + (SELECT count(*) FROM citydb.dym_timeseries t LEFT JOIN citydb.cityobject c ON c.id = t.id WHERE c.id IS NULL)
  AS n;

ROLLBACK;
