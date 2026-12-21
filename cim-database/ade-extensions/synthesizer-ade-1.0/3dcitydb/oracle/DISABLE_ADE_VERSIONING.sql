-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-21 17:55:42 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Disable Versioning ********************************* 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

exec DBMS_WM.DisableVersioning('syn_attributeestimate,syn_cityobject,syn_geometryestimate,syn_methodparameter,syn_objectorigin,syn_synthesis,syn_synthesismethod,syn_synthesisstep',true, true);
