-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-21 17:55:42 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop foreign keys ********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_attributeestimate
    DROP CONSTRAINT syn_attributeest_method_fk;

ALTER TABLE syn_attributeestimate
    DROP CONSTRAINT syn_attribute_synthesis_fk;

ALTER TABLE syn_attributeestimate
    DROP CONSTRAINT syn_attrib_cityob_attri_fk;

-- -------------------------------------------------------------------- 
-- syn_cityobject 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_cityobject
    DROP CONSTRAINT syn_cityobject_fk;

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_geometryestimate
    DROP CONSTRAINT syn_geometryesti_method_fk;

ALTER TABLE syn_geometryestimate
    DROP CONSTRAINT syn_geometrye_synthesis_fk;

ALTER TABLE syn_geometryestimate
    DROP CONSTRAINT syn_geomet_cityob_geome_fk;

ALTER TABLE syn_geometryestimate
    DROP CONSTRAINT syn_geometr_geomet_brep_fk;

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_methodparameter
    DROP CONSTRAINT syn_method_synthe_param_fk;

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_objectorigin
    DROP CONSTRAINT syn_object_cityob_origi_fk;

ALTER TABLE syn_objectorigin
    DROP CONSTRAINT syn_objectori_generated_fk;

ALTER TABLE syn_objectorigin
    DROP CONSTRAINT syn_objector_generate_fk_1;

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesis
    DROP CONSTRAINT syn_synthesis_fk;

ALTER TABLE syn_synthesis
    DROP CONSTRAINT syn_synthesis_parentsyn_fk;

-- -------------------------------------------------------------------- 
-- syn_synthesismethod 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesismethod
    DROP CONSTRAINT syn_synthesismethod_fk;

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
ALTER TABLE syn_synthesisstep
    DROP CONSTRAINT syn_synthesisste_method_fk;

ALTER TABLE syn_synthesisstep
    DROP CONSTRAINT syn_synthes_synthe_step_fk;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop tables *************************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- -------------------------------------------------------------------- 
-- syn_attributeestimate 
-- -------------------------------------------------------------------- 
DROP TABLE syn_attributeestimate;

-- -------------------------------------------------------------------- 
-- syn_cityobject 
-- -------------------------------------------------------------------- 
DROP TABLE syn_cityobject;

-- -------------------------------------------------------------------- 
-- syn_geometryestimate 
-- -------------------------------------------------------------------- 
DROP TABLE syn_geometryestimate;

-- -------------------------------------------------------------------- 
-- syn_methodparameter 
-- -------------------------------------------------------------------- 
DROP TABLE syn_methodparameter;

-- -------------------------------------------------------------------- 
-- syn_objectorigin 
-- -------------------------------------------------------------------- 
DROP TABLE syn_objectorigin;

-- -------------------------------------------------------------------- 
-- syn_synthesis 
-- -------------------------------------------------------------------- 
DROP TABLE syn_synthesis;

-- -------------------------------------------------------------------- 
-- syn_synthesismethod 
-- -------------------------------------------------------------------- 
DROP TABLE syn_synthesismethod;

-- -------------------------------------------------------------------- 
-- syn_synthesisstep 
-- -------------------------------------------------------------------- 
DROP TABLE syn_synthesisstep;

-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Drop Sequences ************************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

DROP SEQUENCE syn_objectorigin_seq;

DROP SEQUENCE syn_attributeestimate_seq;

DROP SEQUENCE syn_synthesisstep_seq;

DROP SEQUENCE syn_methodparameter_seq;

DROP SEQUENCE syn_geometryestimate_seq;

PURGE RECYCLEBIN;
