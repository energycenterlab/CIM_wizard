#!/usr/bin/env bash
# Publish the time-coloured viewer page next to the 3DCityDB web client on eclab3.
#
#   cim-database/dynamizer/viewer/publish.sh
#
# It takes the index.html that the running web map container serves (citydb-442-webmap,
# http://130.192.238.11:28000/3dwebclient/), adds <base href="/3dwebclient/"> so all its relative
# paths still resolve, loads dynamizer-time.js after script.js, and puts both files in the web map's
# data folder: http://130.192.238.11:28000/data/ec-time/index.html?<the usual viewer parameters>.
# The stock client and its container are not changed.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
CONTAINER=${CONTAINER:-citydb-442-webmap}
REMOTE_DIR=${REMOTE_DIR:-/home/eclabuser/cim/cim-database/webmap-data/ec-time}

ssh "$HOST" "docker exec $CONTAINER cat /var/www/3dwebclient/index.html" > "$HERE/index.stock.html"
python3 - "$HERE/index.stock.html" "$HERE/index.html" <<'EOF'
import sys
src, dst = sys.argv[1:3]
s = open(src, encoding="utf-8").read()
assert s.count("<head>") == 1 and s.count('<script src="script.js"></script>') == 1, "client index.html changed; check the patch"
s = s.replace("<head>", '<head>\n    <base href="/3dwebclient/">  <!-- added: page lives in /data/ec-time/ -->', 1)
s = s.replace('<script src="script.js"></script>',
              '<script src="script.js"></script>\n<script src="/data/ec-time/dynamizer-time.js"></script>  <!-- added -->', 1)
open(dst, "w", encoding="utf-8").write(s)
EOF
rm "$HERE/index.stock.html"
ssh "$HOST" "mkdir -p $REMOTE_DIR"
rsync -a "$HERE/index.html" "$HERE/dynamizer-time.js" "$HOST:$REMOTE_DIR/"
echo "published: http://130.192.238.11:28000/data/ec-time/index.html"
