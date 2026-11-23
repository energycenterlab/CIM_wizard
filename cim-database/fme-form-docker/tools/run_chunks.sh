#!/bin/bash
# Chunked Energy ADE load: runs tools/run_ws.sh once per chunk, in order, and stops at the first failure.
# The first chunk (c01, which also carries the LayeredConstructionLibrary) uses the delete-enabled workspace,
# all later ones the _nodelete copy. A chunk's GML (work/data/chunks/<c>.gml) is deleted after a successful run.
# Usage (from ~/cim/cim-database/fme-form-docker):
#   nohup setsid tools/run_chunks.sh <tag> c01 c02 ... </dev/null >/dev/null 2>&1 &
# Progress: work/logs/<tag>.driver ; per chunk: work/logs/<tag>_<c>.{out,mem,log}
# NOTE: chunks without the library get no ng3_cityobject.layered_construction_id (the workspace resolves those
# xlinks only inside one document); repair them afterwards from the GML.
set -u
cd "$(dirname "$0")/.."
tag=$1; shift
drv=work/logs/$tag.driver
echo "$(date -Is) start chunks: $*" >> "$drv"
for c in "$@"; do
  ws=Energy_ADE_3.0_to_3DCityDB_4.4.0_torino65432_nodelete.fmw
  [ "$c" = c01 ] && ws=Energy_ADE_3.0_to_3DCityDB_4.4.0_torino65432.fmw
  echo "$(date -Is) run $c with $ws" >> "$drv"
  tools/run_ws.sh "${tag}_$c" "$ws" "chunks/$c.gml"
  out=work/logs/${tag}_$c.out
  if grep -q " exit 0 elapsed" "$out" && grep -q "Translation was SUCCESSFUL" "$out"; then
    echo "$(date -Is) ok $c: $(tail -1 "$out")" >> "$drv"
    rm -f "work/data/chunks/$c.gml"
  else
    echo "$(date -Is) STOP: $c failed: $(tail -1 "$out")" >> "$drv"
    exit 1
  fi
done
echo "$(date -Is) ALL DONE" >> "$drv"
