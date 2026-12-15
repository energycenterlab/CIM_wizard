#!/usr/bin/env bash
# Publish the window-lights viewer next to the 3DCityDB web client on eclab3.
#
#   cim-database/dynamizer/windows/viewer/publish.sh window_light_classes.json
#
# - Takes the index.html that the running web map container serves (citydb-442-webmap), adds
#   <base href="/3dwebclient/"> and loads the tree colours (/data/tree-time/tree-phenology.js),
#   window-lights.js, street-lamps.js and noi-lights.js (Luci d'Artista) after script.js, and puts
#   the page in webmap-data/window-time:
#   http://130.192.238.11:28000/data/window-time/index.html?<viewer parameters>.
#   The stock client and its container are not changed.
# - window_light_classes.json (building -> light class) is written by
#   load_window_lights.py --classes-json and published next to the page.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
CONTAINER=${CONTAINER:-citydb-442-webmap}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
PAGE_DIR=$DATA/window-time
CLASSES=${1:?usage: publish.sh window_light_classes.json}
test -s "$CLASSES" || { echo "$CLASSES is missing or empty" >&2; exit 1; }

ssh "$HOST" "docker exec $CONTAINER cat /var/www/3dwebclient/index.html" > "$HERE/index.stock.html"
python3 - "$HERE/index.stock.html" "$HERE/index.html" <<'EOF'
import sys
src, dst = sys.argv[1:3]
s = open(src, encoding="utf-8").read()
assert s.count("<head>") == 1 and s.count('<script src="script.js"></script>') == 1, "client index.html changed; check the patch"
s = s.replace("<head>", '<head>\n    <base href="/3dwebclient/">  <!-- added: page lives in /data/window-time/ -->', 1)
s = s.replace('<script src="script.js"></script>',
              '<script src="script.js"></script>\n'
              '<script src="/data/tree-time/tree-phenology.js"></script>  <!-- added -->\n'
              '<script src="/data/window-time/window-lights.js"></script>  <!-- added -->\n'
              '<script src="/data/window-time/street-lamps.js"></script>  <!-- added: cim-database/public_lighting -->\n'
              '<script src="/data/window-time/noi-lights.js"></script>  <!-- added: public_lighting/luci_artista -->', 1)
open(dst, "w", encoding="utf-8").write(s)
EOF
rm "$HERE/index.stock.html"
ssh "$HOST" "mkdir -p $PAGE_DIR"
rsync -a "$HERE/index.html" "$HERE/window-lights.js" "$HOST:$PAGE_DIR/"
rsync -a "$CLASSES" "$HOST:$PAGE_DIR/window_light_classes.json"
echo "published: http://130.192.238.11:28000/data/window-time/index.html"
