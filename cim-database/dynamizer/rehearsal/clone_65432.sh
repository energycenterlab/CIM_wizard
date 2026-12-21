#!/usr/bin/env bash
# Throwaway clone of the live Torino 3DCityDB (65432, citydb-v4-4.4.0) for the
# Dynamizer ADE rehearsal. Runs ON eclab3:
#
#   ssh eclabuser@130.192.238.11 'bash -s' < clone_65432.sh
#
# What the clone holds:
#   - the full schema of the live database (pg_dump --schema-only: tables,
#     functions, triggers, constraints, extensions);
#   - the data of the 3DCityDB/ADE registry tables (ade, schema, objectclass, ...).
#   No city objects. The live database is only read (pg_dump).
#
# The clone listens on 127.0.0.1:65433 only. Reach it from the laptop with
#   ssh -N -L 65433:127.0.0.1:65433 eclabuser@130.192.238.11
#
# Remove it with:  docker rm -f -v citydb-v4-dynclone
# Reuse for another ADE: CLONE, PORT, PURPOSE and WORK can be set in the environment.
set -euo pipefail

LIVE=citydb-v4-4.4.0
CLONE=${CLONE:-citydb-v4-dynclone}
PORT=${PORT:-65433}
IMAGE=3dcitydb/3dcitydb-pg:13-3.2-4.4.0   # the image the live container runs
DBUSER=cim_wizard_user
DB=citydb
WORK=${WORK:-$HOME/cim/cim-database/dynamizer-rehearsal}

REGISTRY_TABLES=(ade schema schema_to_objectclass schema_referencing objectclass
                 aggregation_info database_srs index_table)

mkdir -p "$WORK"
cd "$WORK"

if docker ps -a --format '{{.Names}}' | grep -qx "$CLONE"; then
  echo "Container $CLONE already exists. Remove it first: docker rm -f -v $CLONE" >&2
  exit 1
fi

# Same credentials as live, read from the live container (never printed).
PW=$(docker exec "$LIVE" printenv POSTGRES_PASSWORD)

echo "== 1. dump the live schema and registry data"
docker exec "$LIVE" pg_dump -U "$DBUSER" -d "$DB" --schema-only > live_schema.sql
t_args=()
for t in "${REGISTRY_TABLES[@]}"; do t_args+=(-t "citydb.$t"); done
docker exec "$LIVE" pg_dump -U "$DBUSER" -d "$DB" --data-only --disable-triggers \
  "${t_args[@]}" > live_registry_data.sql
# Sequence values are data, not schema. Without them ade_seq/schema_seq restart at 1
# and ADE Manager's Register fails on the clone with "duplicate key ... ade_pk (id)=(1)".
docker exec "$LIVE" pg_dump -U "$DBUSER" -d "$DB" --data-only -t 'citydb.*_seq' > live_sequences.sql
ls -la live_schema.sql live_registry_data.sql live_sequences.sql

echo "== 2. start $CLONE (no SRID: the image creates no 3DCityDB by itself)"
docker run -d --name "$CLONE" \
  -p 127.0.0.1:${PORT}:5432 \
  -e POSTGRES_DB="$DB" -e POSTGRES_USER="$DBUSER" -e POSTGRES_PASSWORD="$PW" \
  --label purpose=${PURPOSE:-dynamizer-ade-rehearsal} \
  "$IMAGE" > /dev/null

for i in $(seq 1 60); do
  if docker logs "$CLONE" 2>&1 | grep -q "PostgreSQL init process complete" &&
     docker exec "$CLONE" pg_isready -U "$DBUSER" -d postgres > /dev/null 2>&1; then
    break
  fi
  sleep 2
done
docker exec "$CLONE" pg_isready -U "$DBUSER" -d postgres

echo "== 3. recreate an empty '$DB' (the init added PostGIS extensions; the dump brings its own)"
docker exec "$CLONE" psql -U "$DBUSER" -d postgres -q -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE $DB;" -c "CREATE DATABASE $DB OWNER $DBUSER;"

echo "== 4. restore schema, then registry data"
docker exec -i "$CLONE" psql -U "$DBUSER" -d "$DB" -q -v ON_ERROR_STOP=0 \
  < live_schema.sql > restore_schema.log 2>&1 || true
docker exec -i "$CLONE" psql -U "$DBUSER" -d "$DB" -q -v ON_ERROR_STOP=1 \
  < live_registry_data.sql > restore_data.log 2>&1
docker exec -i "$CLONE" psql -U "$DBUSER" -d "$DB" -q -v ON_ERROR_STOP=1 \
  < live_sequences.sql >> restore_data.log 2>&1
echo "schema restore errors: $(grep -c 'ERROR' restore_schema.log || true)"
grep 'ERROR' restore_schema.log | sort | uniq -c | head -20 || true

# Database-level settings are not in a plain dump. 3DCityDB relies on the
# database search_path (citydb, citydb_pkg, ...), so copy it from live.
SP=$(docker exec "$LIVE" psql -U "$DBUSER" -d "$DB" -At -c \
  "select substr(c, 13) from pg_db_role_setting s join pg_database d on d.oid = s.setdatabase,
          unnest(s.setconfig) c
   where d.datname = '$DB' and s.setrole = 0 and c like 'search_path=%';")
echo "search_path from live: $SP"
docker exec "$CLONE" psql -U "$DBUSER" -d postgres -q -v ON_ERROR_STOP=1 \
  -c "ALTER DATABASE $DB SET search_path TO $SP;"

echo "== 5. quick check"
docker exec "$CLONE" psql -U "$DBUSER" -d "$DB" -At -F'|' \
  -c "select version from citydb_pkg.citydb_version();" \
  -c "select id, name, version, db_prefix from citydb.ade;" \
  -c "select srid from citydb.database_srs;" \
  -c "select count(*) from citydb.objectclass;" \
  -c "select count(*) from citydb.cityobject;"
echo "Clone ready on 127.0.0.1:${PORT} (container $CLONE, work dir $WORK)."
