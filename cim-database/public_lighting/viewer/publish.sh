#!/usr/bin/env bash
# Publish the street-lamp add-on (and, given a tiles folder, the 3D Tiles layer) on eclab3.
#
#   cim-database/public_lighting/viewer/publish.sh [tiles_dir]
#
# - street-lamps.js goes to webmap-data/window-time/, where the window-lights page loads it
#   (cim-database/dynamizer/windows/viewer/publish.sh writes that page's index.html).
# - tiles_dir (output of lamps_to_3dtiles.py) is synced to webmap-data/torino_street_lamps_3dtiles:
#   http://130.192.238.11:28000/data/torino_street_lamps_3dtiles/tileset.json
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
ssh "$HOST" "mkdir -p $DATA/window-time"
rsync -a "$HERE/street-lamps.js" "$HOST:$DATA/window-time/"
echo "published: http://130.192.238.11:28000/data/window-time/street-lamps.js"
if [ $# -ge 1 ]; then
    test -f "$1/tileset.json" || { echo "no tileset.json in $1" >&2; exit 1; }
    ssh "$HOST" "mkdir -p $DATA/torino_street_lamps_3dtiles"
    rsync -a --delete "$1/" "$HOST:$DATA/torino_street_lamps_3dtiles/"
    echo "published: http://130.192.238.11:28000/data/torino_street_lamps_3dtiles/tileset.json"
fi
