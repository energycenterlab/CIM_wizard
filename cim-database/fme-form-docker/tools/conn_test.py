"""Read-only check of an FME named PostGIS connection: read citydb.database_srs and citydb.ade through it."""
import sys
import fmeobjects
name = sys.argv[1]
fmeobjects.FMELogFile().setFileName("/work/logs/conn_test.log", False)
for fmt in ("POSTGRES", "POSTGIS"):
    r = fmeobjects.FMEUniversalReader(fmt, False, [])
    try:
        r.open(name, ["NAMED_CONNECTION", name, "TABLELIST", "citydb.database_srs citydb.ade", "READ_CACHE_SIZE", "10"])
        n = 0
        while True:
            f = r.read()
            if f is None:
                break
            n += 1
            print(fmt, f.getFeatureType(), {a: f.getAttribute(a) for a in f.getAllAttributeNames() if not a.startswith("fme_") and a in ("srid", "gml_srs_name", "name", "version", "db_prefix")})
        print(fmt, "features read:", n)
        r.close()
    except Exception as e:
        print(fmt, "failed:", type(e).__name__, e)
