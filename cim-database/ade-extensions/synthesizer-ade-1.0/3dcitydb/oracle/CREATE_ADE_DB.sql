-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-21 17:55:42 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Sequences *********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

CREATE SEQUENCE syn_objectorigin_seq INCREMENT BY 1 START WITH 1 MINVALUE 1 CACHE 10000;

CREATE SEQUENCE syn_attributeestimate_seq INCREMENT BY 1 START WITH 1 MINVALUE 1 CACHE 10000;

CREATE SEQUENCE syn_synthesisstep_seq INCREMENT BY 1 START WITH 1 MINVALUE 1 CACHE 10000;

CREATE SEQUENCE syn_methodparameter_seq INCREMENT BY 1 START WITH 1 MINVALUE 1 CACHE 10000;

CREATE SEQUENCE syn_geometryestimate_seq INCREMENT BY 1 START WITH 1 MINVALUE 1 CACHE 10000;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create tables ************************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_attributeestimate
(
    id NUMBER(38) NOT NULL,
    cityobject_attributeestim_id NUMBER(38),
    confidence NUMBER,
    dataorigin VARCHAR2(1000),
    dataorigin_codespace VARCHAR2(1000),
    estimationdate TIMESTAMP,
    input VARCHAR2(1000),
    method_id NUMBER(38),
    numericvalue NUMBER,
    numericvalue_uom VARCHAR2(1000),
    synthesis_id NUMBER(38),
    targetproperty VARCHAR2(1000),
    uncertainty NUMBER,
    uncertainty_uom VARCHAR2(1000),
    value VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_cityobject 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_cityobject
(
    id NUMBER(38) NOT NULL,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_geometryestimate
(
    id NUMBER(38) NOT NULL,
    cityobject_geometryestima_id NUMBER(38),
    confidence NUMBER,
    dataorigin VARCHAR2(1000),
    dataorigin_codespace VARCHAR2(1000),
    estimationdate TIMESTAMP,
    geometry_brep_id NUMBER(38),
    geometry_other_geom MDSYS.SDO_GEOMETRY,
    input VARCHAR2(1000),
    lod INTEGER,
    method_id NUMBER(38),
    synthesis_id NUMBER(38),
    targetproperty VARCHAR2(1000),
    uncertainty NUMBER,
    uncertainty_uom VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_methodparameter
(
    id NUMBER(38) NOT NULL,
    name VARCHAR2(1000),
    synthesismethod_parameter_id NUMBER(38),
    uom VARCHAR2(1000),
    value VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_objectorigin
(
    id NUMBER(38) NOT NULL,
    cityobject_origin_id NUMBER(38),
    confidence NUMBER,
    dataorigin VARCHAR2(1000),
    dataorigin_codespace VARCHAR2(1000),
    generatedby_id NUMBER(38),
    generatedin_id NUMBER(38),
    source VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesis
(
    id NUMBER(38) NOT NULL,
    basemodel VARCHAR2(1000),
    creator VARCHAR2(1000),
    parentsynthesis_id NUMBER(38),
    purpose VARCHAR2(1000),
    randomseed INTEGER,
    status VARCHAR2(1000),
    status_codespace VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesismethod 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesismethod
(
    id NUMBER(38) NOT NULL,
    assumption VARCHAR2(1000),
    formula VARCHAR2(1000),
    inputdataset VARCHAR2(1000),
    methodtype VARCHAR2(1000),
    methodtype_codespace VARCHAR2(1000),
    reference VARCHAR2(1000),
    softwarename VARCHAR2(1000),
    softwareversion VARCHAR2(1000),
    targetproperty VARCHAR2(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesisstep
(
    id NUMBER(38) NOT NULL,
    method_id NUMBER(38),
    note VARCHAR2(1000),
    stepnumber INTEGER,
    synthesis_step_id NUMBER(38),
    PRIMARY KEY (id)
);

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create foreign keys ******************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_attributeestimate ADD CONSTRAINT syn_attributeest_method_fk FOREIGN KEY (method_id)
REFERENCES syn_synthesismethod (id)
ON DELETE SET NULL;

ALTER TABLE syn_attributeestimate ADD CONSTRAINT syn_attribute_synthesis_fk FOREIGN KEY (synthesis_id)
REFERENCES syn_synthesis (id)
ON DELETE SET NULL;

ALTER TABLE syn_attributeestimate ADD CONSTRAINT syn_attrib_cityob_attri_fk FOREIGN KEY (cityobject_attributeestim_id)
REFERENCES syn_cityobject (id);

-- -------------------------------------------------------------------- 
-- syn_cityobject 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_cityobject ADD CONSTRAINT syn_cityobject_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_geometryestimate ADD CONSTRAINT syn_geometryesti_method_fk FOREIGN KEY (method_id)
REFERENCES syn_synthesismethod (id)
ON DELETE SET NULL;

ALTER TABLE syn_geometryestimate ADD CONSTRAINT syn_geometrye_synthesis_fk FOREIGN KEY (synthesis_id)
REFERENCES syn_synthesis (id)
ON DELETE SET NULL;

ALTER TABLE syn_geometryestimate ADD CONSTRAINT syn_geomet_cityob_geome_fk FOREIGN KEY (cityobject_geometryestima_id)
REFERENCES syn_cityobject (id);

ALTER TABLE syn_geometryestimate ADD CONSTRAINT syn_geometr_geomet_brep_fk FOREIGN KEY (geometry_brep_id)
REFERENCES surface_geometry (id);

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_methodparameter ADD CONSTRAINT syn_method_synthe_param_fk FOREIGN KEY (synthesismethod_parameter_id)
REFERENCES syn_synthesismethod (id);

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_objectorigin ADD CONSTRAINT syn_object_cityob_origi_fk FOREIGN KEY (cityobject_origin_id)
REFERENCES syn_cityobject (id);

ALTER TABLE syn_objectorigin ADD CONSTRAINT syn_objectori_generated_fk FOREIGN KEY (generatedby_id)
REFERENCES syn_synthesismethod (id)
ON DELETE SET NULL;

ALTER TABLE syn_objectorigin ADD CONSTRAINT syn_objector_generate_fk_1 FOREIGN KEY (generatedin_id)
REFERENCES syn_synthesis (id)
ON DELETE SET NULL;

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesis ADD CONSTRAINT syn_synthesis_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

ALTER TABLE syn_synthesis ADD CONSTRAINT syn_synthesis_parentsyn_fk FOREIGN KEY (parentsynthesis_id)
REFERENCES syn_synthesis (id)
ON DELETE SET NULL;

-- -------------------------------------------------------------------- 
-- syn_synthesismethod 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesismethod ADD CONSTRAINT syn_synthesismethod_fk FOREIGN KEY (id)
REFERENCES cityobject (id);

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesisstep ADD CONSTRAINT syn_synthesisste_method_fk FOREIGN KEY (method_id)
REFERENCES syn_synthesismethod (id)
ON DELETE SET NULL;

ALTER TABLE syn_synthesisstep ADD CONSTRAINT syn_synthes_synthe_step_fk FOREIGN KEY (synthesis_step_id)
REFERENCES syn_synthesis (id);

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Indexes ************************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

SET SERVEROUTPUT ON
SET FEEDBACK ON
SET VER OFF
VARIABLE SRID NUMBER;
BEGIN
  SELECT SRID INTO :SRID FROM DATABASE_SRS;
END;
/

column mc new_value SRSNO print
select :SRID mc from dual;

prompt Used SRID for spatial indexes: &SRSNO; 

-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_attrib_cityo_attri_fkx ON syn_attributeestimate (cityobject_attributeestim_id);

CREATE INDEX syn_attributees_method_fkx ON syn_attributeestimate (method_id);

CREATE INDEX syn_attribute_synthesi_fkx ON syn_attributeestimate (synthesis_id);

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_geomet_cityo_geome_fkx ON syn_geometryestimate (cityobject_geometryestima_id);

CREATE INDEX syn_geomet_geomet_brep_fkx ON syn_geometryestimate (geometry_brep_id);

DELETE FROM USER_SDO_GEOM_METADATA WHERE TABLE_NAME='SYN_GEOMETRYESTIMATE' AND COLUMN_NAME='GEOMETRY_OTHER_GEOM';
INSERT INTO USER_SDO_GEOM_METADATA (TABLE_NAME, COLUMN_NAME, DIMINFO, SRID)
VALUES ('SYN_GEOMETRYESTIMATE','GEOMETRY_OTHER_GEOM',
MDSYS.SDO_DIM_ARRAY(MDSYS.SDO_DIM_ELEMENT('X', 0.000, 10000000.000, 0.0005), MDSYS.SDO_DIM_ELEMENT('Y', 0.000, 10000000.000, 0.0005),MDSYS.SDO_DIM_ELEMENT('Z', -1000, 10000, 0.0005)), &SRSNO);
CREATE INDEX syn_geom_geom_othe_geo_spx ON syn_geometryestimate (geometry_other_geom) INDEXTYPE IS MDSYS.SPATIAL_INDEX;

CREATE INDEX syn_geometryest_method_fkx ON syn_geometryestimate (method_id);

CREATE INDEX syn_geometrye_synthesi_fkx ON syn_geometryestimate (synthesis_id);

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_method_synth_param_fkx ON syn_methodparameter (synthesismethod_parameter_id);

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_object_cityo_origi_fkx ON syn_objectorigin (cityobject_origin_id);

CREATE INDEX syn_objectori_generate_fkx ON syn_objectorigin (generatedby_id);

CREATE INDEX syn_objector_generat_fkx_1 ON syn_objectorigin (generatedin_id);

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_synthesis_parentsy_fkx ON syn_synthesis (parentsynthesis_id);

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_synthesisst_method_fkx ON syn_synthesisstep (method_id);

CREATE INDEX syn_synthe_synthe_step_fkx ON syn_synthesisstep (synthesis_step_id);

