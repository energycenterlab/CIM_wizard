-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-11-27 16:55:24 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop foreign keys ********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- dym_atomictimeseries 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_atomictimeseries
    DROP CONSTRAINT dym_atomictimeseries_fk;

-- -------------------------------------------------------------------- 
-- dym_cityobject 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_cityobject
    DROP CONSTRAINT dym_cityobject_fk;

-- -------------------------------------------------------------------- 
-- dym_dynamizer 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_dynamizer
    DROP CONSTRAINT dym_dynamizer_fk;

ALTER TABLE dym_dynamizer
    DROP CONSTRAINT dym_dynamizer_dynamicda_fk;

ALTER TABLE dym_dynamizer
    DROP CONSTRAINT dym_dynami_cityob_dynam_fk;

ALTER TABLE dym_dynamizer
    DROP CONSTRAINT dym_dynamizer_linktosen_fk;

-- -------------------------------------------------------------------- 
-- dym_timeseries 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_timeseries
    DROP CONSTRAINT dym_timeserie_objectcla_fk;

ALTER TABLE dym_timeseries
    DROP CONSTRAINT dym_timeseries_fk;

-- -------------------------------------------------------------------- 
-- dym_timeseriescomponent 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_timeseriescomponent
    DROP CONSTRAINT dym_timeseriescomponent_fk;

ALTER TABLE dym_timeseriescomponent
    DROP CONSTRAINT dym_timese_timese_compo_fk;

ALTER TABLE dym_timeseriescomponent
    DROP CONSTRAINT dym_timeserie_timeserie_fk;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop tables *************************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- dym_atomictimeseries 
-- -------------------------------------------------------------------- 
DROP TABLE dym_atomictimeseries;

-- -------------------------------------------------------------------- 
-- dym_cityobject 
-- -------------------------------------------------------------------- 
DROP TABLE dym_cityobject;

-- -------------------------------------------------------------------- 
-- dym_dynamizer 
-- -------------------------------------------------------------------- 
DROP TABLE dym_dynamizer;

-- -------------------------------------------------------------------- 
-- dym_sensorconnection 
-- -------------------------------------------------------------------- 
DROP TABLE dym_sensorconnection;

-- -------------------------------------------------------------------- 
-- dym_timeseries 
-- -------------------------------------------------------------------- 
DROP TABLE dym_timeseries;

-- -------------------------------------------------------------------- 
-- dym_timeseriescomponent 
-- -------------------------------------------------------------------- 
DROP TABLE dym_timeseriescomponent;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop Sequences ************************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

DROP SEQUENCE dym_sensorconnection_seq;

PURGE RECYCLEBIN;
