-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-03 14:50:18 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Sequences *********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create tables ************************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- cimx_building 
-- -------------------------------------------------------------------- 
CREATE TABLE cimx_building
(
    id BIGINT NOT NULL,
    renovationyear INTEGER,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- cimx_pvsystem 
-- -------------------------------------------------------------------- 
CREATE TABLE cimx_pvsystem
(
    id BIGINT NOT NULL,
    building_pvsystem_id BIGINT,
    installationyear INTEGER,
    peakpower NUMERIC,
    peakpower_uom VARCHAR(1000),
    tilt NUMERIC,
    tilt_uom VARCHAR(1000),
    PRIMARY KEY (id)
);

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create foreign keys ******************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- cimx_building 
-- -------------------------------------------------------------------- 
ALTER TABLE cimx_building ADD CONSTRAINT cimx_building_fk FOREIGN KEY (id)
REFERENCES building (id);

-- -------------------------------------------------------------------- 
-- cimx_pvsystem 
-- -------------------------------------------------------------------- 
ALTER TABLE cimx_pvsystem ADD CONSTRAINT cimx_pvsystem_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

ALTER TABLE cimx_pvsystem ADD CONSTRAINT cimx_pvsyst_build_pvsys_fk FOREIGN KEY (building_pvsystem_id)
REFERENCES cimx_building (id)
ON DELETE SET NULL;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Indexes ************************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- cimx_pvsystem 
-- -------------------------------------------------------------------- 
CREATE INDEX cimx_pvsys_build_pvsys_fkx ON cimx_pvsystem
    USING btree
    (
      building_pvsystem_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

