#!/usr/bin/env bash
# Publish the Noi add-on (and, given a tiles folder, the 3D Tiles layer) on eclab3.
#
#   cim-database/public_lighting/luci_artista/viewer/publish.sh [tiles_dir]
#
# - noi-lights.js goes to webmap-data/window-time/, next to street-lamps.js; the window-lights page and the
#   all-in-one Torino page load it (their publish.sh scripts write those pages' index.html).
# - tiles_dir (output of noi_to_3dtiles.py) is synced to webmap-data/torino_noi_3dtiles:
#   http://130.192.238.11:28000/data/torino_noi_3dtiles/tileset.json
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
ssh "$HOST" "mkdir -p $DATA/window-time"
rsync -a "$HERE/noi-lights.js" "$HOST:$DATA/window-time/"
echo "published: http://130.192.238.11:28000/data/window-time/noi-lights.js"
if [ $# -ge 1 ]; then
    test -f "$1/tileset.json" || { echo "no tileset.json in $1" >&2; exit 1; }
    ssh "$HOST" "mkdir -p $DATA/torino_noi_3dtiles"
    rsync -a --delete "$1/" "$HOST:$DATA/torino_noi_3dtiles/"
    echo "published: http://130.192.238.11:28000/data/torino_noi_3dtiles/tileset.json"
fi
