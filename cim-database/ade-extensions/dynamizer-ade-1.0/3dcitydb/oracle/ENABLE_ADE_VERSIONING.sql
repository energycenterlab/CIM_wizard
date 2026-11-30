-- This document was automatically created by the ADE-Manager tool of 3DCityDB (https://www.3dcitydb.org) on 2026-11-27 16:55:24 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 
-- *********************************** Enable Versioning ********************************** 
-- ++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++ 

exec DBMS_WM.EnableVersioning('dym_atomictimeseries,dym_cityobject,dym_dynamizer,dym_sensorconnection,dym_timeseries,dym_timeseriescomponent,','VIEW_WO_OVERWRITE');
