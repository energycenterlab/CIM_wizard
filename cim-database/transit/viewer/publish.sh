#!/usr/bin/env bash
# Publish the GTT transit layer on eclab3, next to the 3DCityDB web client.
#
#   cim-database/transit/viewer/publish.sh <out_dir>     # out_dir = output of transit_to_3dtiles.py
#
# - transit.js and <out_dir>/transit_network.json go to webmap-data/torino_transit/:
#   http://130.192.238.11:28000/data/torino_transit/transit.js
# - <out_dir>/vehicles (GLB prototypes of transit_vehicle_models.py) go to webmap-data/torino_transit/vehicles/
# - <out_dir>/stops_3dtiles is synced to webmap-data/torino_transit_stops_3dtiles:
#   http://130.192.238.11:28000/data/torino_transit_stops_3dtiles/tileset.json
# The torino-time page loads transit.js (cim-database/dynamizer/torino-time/publish.sh).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
OUT=${1:?usage: publish.sh <out_dir of transit_to_3dtiles.py>}
test -f "$OUT/transit_network.json" || { echo "no transit_network.json in $OUT" >&2; exit 1; }
test -f "$OUT/stops_3dtiles/tileset.json" || { echo "no stops_3dtiles/tileset.json in $OUT" >&2; exit 1; }
test -f "$OUT/vehicles/bus_12m.glb" || { echo "no vehicles/*.glb in $OUT (run transit_vehicle_models.py $OUT)" >&2; exit 1; }
ssh "$HOST" "mkdir -p $DATA/torino_transit/vehicles $DATA/torino_transit_stops_3dtiles"
rsync -a "$HERE/transit.js" "$OUT/transit_network.json" "$HOST:$DATA/torino_transit/"
rsync -a --delete --include '*.glb' --include models.json --exclude '*' "$OUT/vehicles/" "$HOST:$DATA/torino_transit/vehicles/"
rsync -a --delete "$OUT/stops_3dtiles/" "$HOST:$DATA/torino_transit_stops_3dtiles/"
echo "published: http://130.192.238.11:28000/data/torino_transit/transit.js (+ transit_network.json, vehicles/*.glb)"
echo "published: http://130.192.238.11:28000/data/torino_transit_stops_3dtiles/tileset.json"
