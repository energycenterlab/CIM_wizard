-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-11-27 16:55:24 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Sequences *********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

CREATE SEQUENCE dym_sensorconnection_seq
INCREMENT BY 1
MINVALUE 0
MAXVALUE 9223372036854775807
START WITH 1
CACHE 1
NO CYCLE
OWNED BY NONE;


-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create tables ************************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- dym_atomictimeseries 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_atomictimeseries
(
    id BIGINT NOT NULL,
    dynamicdatadr TEXT,
    dynamicdatatvp TEXT,
    observationdata TEXT,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- dym_cityobject 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_cityobject
(
    id BIGINT NOT NULL,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- dym_dynamizer 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_dynamizer
(
    id BIGINT NOT NULL,
    attributeref VARCHAR(1000),
    cityobject_dynamizers_id BIGINT,
    dynamicdata_id BIGINT,
    endtime VARCHAR(1000),
    endtime_calendareraname VARCHAR(1000),
    endtime_frame VARCHAR(1000),
    endtime_indeterminatepositio VARCHAR(1000),
    linktosensor_id BIGINT,
    starttime VARCHAR(1000),
    starttime_calendareraname VARCHAR(1000),
    starttime_frame VARCHAR(1000),
    starttime_indeterminateposit VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- dym_sensorconnection 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_sensorconnection
(
    id BIGINT NOT NULL DEFAULT nextval('dym_sensorconnection_seq'::regclass) NOT NULL,
    linktoobservation VARCHAR(1000),
    linktosensorml VARCHAR(1000),
    sensorid VARCHAR(1000),
    sensorlocation TEXT,
    servicetype VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- dym_timeseries 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_timeseries
(
    id BIGINT NOT NULL,
    objectclass_id INTEGER,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- dym_timeseriescomponent 
-- -------------------------------------------------------------------- 
CREATE TABLE dym_timeseriescomponent
(
    id BIGINT NOT NULL,
    additionalgap VARCHAR(1000),
    repetitions INTEGER,
    timeseries_component_id BIGINT,
    timeseries_id BIGINT,
    PRIMARY KEY (id)
);

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create foreign keys ******************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- dym_atomictimeseries 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_atomictimeseries ADD CONSTRAINT dym_atomictimeseries_fk FOREIGN KEY (id)
REFERENCES dym_timeseries (id);

-- -------------------------------------------------------------------- 
-- dym_cityobject 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_cityobject ADD CONSTRAINT dym_cityobject_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

-- -------------------------------------------------------------------- 
-- dym_dynamizer 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_dynamizer ADD CONSTRAINT dym_dynamizer_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

ALTER TABLE dym_dynamizer ADD CONSTRAINT dym_dynamizer_dynamicda_fk FOREIGN KEY (dynamicdata_id)
REFERENCES dym_timeseries (id)
ON DELETE SET NULL;

ALTER TABLE dym_dynamizer ADD CONSTRAINT dym_dynami_cityob_dynam_fk FOREIGN KEY (cityobject_dynamizers_id)
REFERENCES dym_cityobject (id)
ON DELETE SET NULL;

ALTER TABLE dym_dynamizer ADD CONSTRAINT dym_dynamizer_linktosen_fk FOREIGN KEY (linktosensor_id)
REFERENCES dym_sensorconnection (id)
ON DELETE SET NULL;

-- -------------------------------------------------------------------- 
-- dym_timeseries 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_timeseries ADD CONSTRAINT dym_timeserie_objectcla_fk FOREIGN KEY (objectclass_id)
REFERENCES objectclass (id);

ALTER TABLE dym_timeseries ADD CONSTRAINT dym_timeseries_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

-- -------------------------------------------------------------------- 
-- dym_timeseriescomponent 
-- -------------------------------------------------------------------- 
ALTER TABLE dym_timeseriescomponent ADD CONSTRAINT dym_timeseriescomponent_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

ALTER TABLE dym_timeseriescomponent ADD CONSTRAINT dym_timese_timese_compo_fk FOREIGN KEY (timeseries_component_id)
REFERENCES dym_timeseries (id)
ON DELETE SET NULL;

ALTER TABLE dym_timeseriescomponent ADD CONSTRAINT dym_timeserie_timeserie_fk FOREIGN KEY (timeseries_id)
REFERENCES dym_timeseries (id)
ON DELETE SET NULL;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Indexes ************************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- dym_dynamizer 
-- -------------------------------------------------------------------- 
CREATE INDEX dym_dynami_cityo_dynam_fkx ON dym_dynamizer
    USING btree
    (
      cityobject_dynamizers_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX dym_dynamizer_dynamicd_fkx ON dym_dynamizer
    USING btree
    (
      dynamicdata_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX dym_dynamizer_linktose_fkx ON dym_dynamizer
    USING btree
    (
      linktosensor_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- dym_timeseries 
-- -------------------------------------------------------------------- 
CREATE INDEX dym_timeserie_objectcl_fkx ON dym_timeseries
    USING btree
    (
      objectclass_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- dym_timeseriescomponent 
-- -------------------------------------------------------------------- 
CREATE INDEX dym_timese_times_compo_fkx ON dym_timeseriescomponent
    USING btree
    (
      timeseries_component_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX dym_timeserie_timeseri_fkx ON dym_timeseriescomponent
    USING btree
    (
      timeseries_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

