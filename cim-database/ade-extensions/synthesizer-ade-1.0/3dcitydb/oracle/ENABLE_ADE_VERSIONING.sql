-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-12-15 12:12:05 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Enable Versioning ********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

exec DBMS_WM.EnableVersioning('syn_attributeestimate,syn_cityobject,syn_methodparameter,syn_objectorigin,syn_synthesis,syn_synthesismethod,syn_synthesisstep','VIEW_WO_OVERWRITE');
