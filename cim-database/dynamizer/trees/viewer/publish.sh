#!/usr/bin/env bash
# Publish the seasonal tree viewer next to the 3DCityDB web client on eclab3.
#
#   cim-database/dynamizer/trees/viewer/publish.sh [tiles_dir]
#
# - Takes the index.html that the running web map container serves (citydb-442-webmap), adds
#   <base href="/3dwebclient/"> and loads tree-phenology.js and photo-view.js after script.js, and puts both in
#   webmap-data/tree-time: http://130.192.238.11:28000/data/tree-time/index.html?<viewer parameters>.
#   The stock client and its container are not changed.
# - With tiles_dir (output of trees_to_3dtiles.py), also syncs the instanced tree layer to
#   webmap-data/torino_trees_3dtiles: http://130.192.238.11:28000/data/torino_trees_3dtiles/tileset.json
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
CONTAINER=${CONTAINER:-citydb-442-webmap}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
PAGE_DIR=$DATA/tree-time

ssh "$HOST" "docker exec $CONTAINER cat /var/www/3dwebclient/index.html" > "$HERE/index.stock.html"
python3 - "$HERE/index.stock.html" "$HERE/index.html" <<'EOF'
import sys
src, dst = sys.argv[1:3]
s = open(src, encoding="utf-8").read()
assert s.count("<head>") == 1 and s.count('<script src="script.js"></script>') == 1, "client index.html changed; check the patch"
s = s.replace("<head>", '<head>\n    <base href="/3dwebclient/">  <!-- added: page lives in /data/tree-time/ -->', 1)
s = s.replace('<script src="script.js"></script>',
              '<script src="script.js"></script>\n<script src="/data/tree-time/tree-phenology.js"></script>  <!-- added -->'
              '\n<script src="/data/tree-time/photo-view.js"></script>  <!-- added: ?view=po_photo -->', 1)
open(dst, "w", encoding="utf-8").write(s)
EOF
rm "$HERE/index.stock.html"
ssh "$HOST" "mkdir -p $PAGE_DIR"
rsync -a "$HERE/index.html" "$HERE/tree-phenology.js" "$HERE/photo-view.js" "$HOST:$PAGE_DIR/"
echo "published: http://130.192.238.11:28000/data/tree-time/index.html"

if [ $# -ge 1 ]; then
    test -f "$1/tileset.json" || { echo "no tileset.json in $1" >&2; exit 1; }
    ssh "$HOST" "mkdir -p $DATA/torino_trees_3dtiles"
    rsync -a --delete "$1/" "$HOST:$DATA/torino_trees_3dtiles/"
    echo "published: http://130.192.238.11:28000/data/torino_trees_3dtiles/tileset.json"
fi
