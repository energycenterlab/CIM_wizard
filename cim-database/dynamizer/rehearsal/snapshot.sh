#!/usr/bin/env bash
# Snapshot of everything the ADE registration can change, for diffing.
# Runs ON eclab3:
#
#   ssh eclabuser@130.192.238.11 'bash -s' -- <container> <label> < snapshot.sh
#
# Writes $WORK/snap_<label>/:
#   ddl.sql          pg_dump --schema-only of schemas citydb and citydb_pkg
#                    (tables, functions, triggers, constraints, sequences)
#   functions.tsv    schema, name, arguments, md5 of each function definition
#   registry/*.tsv   data of the 3DCityDB/ADE registry tables, sorted
# Only reads the database.
set -euo pipefail

C=${1:?container}
LABEL=${2:?label}
DBUSER=cim_wizard_user
DB=citydb
WORK=${WORK:-$HOME/cim/cim-database/dynamizer-rehearsal}
OUT="$WORK/snap_$LABEL"
REGISTRY_TABLES=(ade schema schema_to_objectclass schema_referencing objectclass
                 aggregation_info database_srs index_table)

mkdir -p "$OUT/registry"

docker exec "$C" pg_dump -U "$DBUSER" -d "$DB" --schema-only -n citydb -n citydb_pkg \
  | grep -v -E '^-- (Dumped|Started|Completed)' > "$OUT/ddl.sql"

docker exec "$C" psql -U "$DBUSER" -d "$DB" -At -F$'\t' -c "
  select n.nspname, p.proname, pg_get_function_identity_arguments(p.oid),
         md5(pg_get_functiondef(p.oid))
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace
  where n.nspname in ('citydb', 'citydb_pkg') and p.prokind in ('f', 'p')
  order by 1, 2, 3;" > "$OUT/functions.tsv"

for s in $(docker exec "$C" psql -U "$DBUSER" -d "$DB" -At -c "
    select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
    where c.relkind = 'S' and n.nspname = 'citydb' order by 1;"); do
  printf '%s\t%s\n' "$s" "$(docker exec "$C" psql -U "$DBUSER" -d "$DB" -At -F$'\t' -c "select last_value, is_called from $s;")"
done > "$OUT/sequences.tsv"

for t in "${REGISTRY_TABLES[@]}"; do
  docker exec "$C" psql -U "$DBUSER" -d "$DB" -At -F$'\t' \
    -c "select * from citydb.$t t order by t::text;" > "$OUT/registry/$t.tsv"
done

echo "$OUT: $(wc -l < "$OUT/ddl.sql") DDL lines, $(wc -l < "$OUT/functions.tsv") functions"
