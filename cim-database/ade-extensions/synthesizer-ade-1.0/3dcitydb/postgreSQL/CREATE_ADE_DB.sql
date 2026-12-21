-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-21 17:55:42 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Create Sequences *********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

CREATE SEQUENCE syn_objectorigin_seq
INCREMENT BY 1
MINVALUE 0
MAXVALUE 9223372036854775807
START WITH 1
CACHE 1
NO CYCLE
OWNED BY NONE;


CREATE SEQUENCE syn_attributeestimate_seq
INCREMENT BY 1
MINVALUE 0
MAXVALUE 9223372036854775807
START WITH 1
CACHE 1
NO CYCLE
OWNED BY NONE;


CREATE SEQUENCE syn_synthesisstep_seq
INCREMENT BY 1
MINVALUE 0
MAXVALUE 9223372036854775807
START WITH 1
CACHE 1
NO CYCLE
OWNED BY NONE;


CREATE SEQUENCE syn_methodparameter_seq
INCREMENT BY 1
MINVALUE 0
MAXVALUE 9223372036854775807
START WITH 1
CACHE 1
NO CYCLE
OWNED BY NONE;


CREATE SEQUENCE syn_geometryestimate_seq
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
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_attributeestimate
(
    id BIGINT NOT NULL DEFAULT nextval('syn_attributeestimate_seq'::regclass) NOT NULL,
    cityobject_attributeestim_id BIGINT,
    confidence NUMERIC,
    dataorigin VARCHAR(1000),
    dataorigin_codespace VARCHAR(1000),
    estimationdate TIMESTAMP WITH TIME ZONE,
    input VARCHAR(1000),
    method_id BIGINT,
    numericvalue NUMERIC,
    numericvalue_uom VARCHAR(1000),
    synthesis_id BIGINT,
    targetproperty VARCHAR(1000),
    uncertainty NUMERIC,
    uncertainty_uom VARCHAR(1000),
    value VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_cityobject 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_cityobject
(
    id BIGINT NOT NULL,
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_geometryestimate
(
    id BIGINT NOT NULL DEFAULT nextval('syn_geometryestimate_seq'::regclass) NOT NULL,
    cityobject_geometryestima_id BIGINT,
    confidence NUMERIC,
    dataorigin VARCHAR(1000),
    dataorigin_codespace VARCHAR(1000),
    estimationdate TIMESTAMP WITH TIME ZONE,
    geometry_brep_id BIGINT,
    geometry_other_geom geometry(GEOMETRYZ),
    input VARCHAR(1000),
    lod INTEGER,
    method_id BIGINT,
    synthesis_id BIGINT,
    targetproperty VARCHAR(1000),
    uncertainty NUMERIC,
    uncertainty_uom VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_methodparameter
(
    id BIGINT NOT NULL DEFAULT nextval('syn_methodparameter_seq'::regclass) NOT NULL,
    name VARCHAR(1000),
    synthesismethod_parameter_id BIGINT,
    uom VARCHAR(1000),
    value VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_objectorigin
(
    id BIGINT NOT NULL DEFAULT nextval('syn_objectorigin_seq'::regclass) NOT NULL,
    cityobject_origin_id BIGINT,
    confidence NUMERIC,
    dataorigin VARCHAR(1000),
    dataorigin_codespace VARCHAR(1000),
    generatedby_id BIGINT,
    generatedin_id BIGINT,
    source VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesis
(
    id BIGINT NOT NULL,
    basemodel VARCHAR(1000),
    creator VARCHAR(1000),
    parentsynthesis_id BIGINT,
    purpose VARCHAR(1000),
    randomseed INTEGER,
    status VARCHAR(1000),
    status_codespace VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesismethod 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesismethod
(
    id BIGINT NOT NULL,
    assumption VARCHAR(1000),
    formula VARCHAR(1000),
    inputdataset VARCHAR(1000),
    methodtype VARCHAR(1000),
    methodtype_codespace VARCHAR(1000),
    reference VARCHAR(1000),
    softwarename VARCHAR(1000),
    softwareversion VARCHAR(1000),
    targetproperty VARCHAR(1000),
    PRIMARY KEY (id)
);

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
CREATE TABLE syn_synthesisstep
(
    id BIGINT NOT NULL DEFAULT nextval('syn_synthesisstep_seq'::regclass) NOT NULL,
    method_id BIGINT,
    note VARCHAR(1000),
    stepnumber INTEGER,
    synthesis_step_id BIGINT,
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
-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_attrib_cityo_attri_fkx ON syn_attributeestimate
    USING btree
    (
      cityobject_attributeestim_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_attributees_method_fkx ON syn_attributeestimate
    USING btree
    (
      method_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_attribute_synthesi_fkx ON syn_attributeestimate
    USING btree
    (
      synthesis_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_geomet_cityo_geome_fkx ON syn_geometryestimate
    USING btree
    (
      cityobject_geometryestima_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_geomet_geomet_brep_fkx ON syn_geometryestimate
    USING btree
    (
      geometry_brep_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_geom_geom_othe_geo_spx ON syn_geometryestimate
    USING gist
    (
      geometry_other_geom
    );

CREATE INDEX syn_geometryest_method_fkx ON syn_geometryestimate
    USING btree
    (
      method_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_geometrye_synthesi_fkx ON syn_geometryestimate
    USING btree
    (
      synthesis_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_method_synth_param_fkx ON syn_methodparameter
    USING btree
    (
      synthesismethod_parameter_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_object_cityo_origi_fkx ON syn_objectorigin
    USING btree
    (
      cityobject_origin_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_objectori_generate_fkx ON syn_objectorigin
    USING btree
    (
      generatedby_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_objector_generat_fkx_1 ON syn_objectorigin
    USING btree
    (
      generatedin_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_synthesis_parentsy_fkx ON syn_synthesis
    USING btree
    (
      parentsynthesis_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
CREATE INDEX syn_synthesisst_method_fkx ON syn_synthesisstep
    USING btree
    (
      method_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

CREATE INDEX syn_synthe_synthe_step_fkx ON syn_synthesisstep
    USING btree
    (
      synthesis_step_id ASC NULLS LAST
    )   WITH (FILLFACTOR = 90);

