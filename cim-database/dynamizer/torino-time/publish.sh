#!/usr/bin/env bash
# Publish the all-in-one Torino time page next to the 3DCityDB web client on eclab3.
#
#   cim-database/dynamizer/torino-time/publish.sh
#
# - Takes the index.html that the running web map container serves (citydb-442-webmap), adds
#   <base href="/3dwebclient/">, and after script.js loads the four Dynamizer add-ons and
#   torino-time.js. The page goes to webmap-data/torino-time:
#   http://130.192.238.11:28000/data/torino-time/index.html?<viewer parameters>.
# - The add-ons are the files the single-topic pages publish; publish those first:
#     dynamizer/trees/viewer/publish.sh        -> /data/tree-time/tree-phenology.js
#     dynamizer/windows/viewer/publish.sh      -> /data/window-time/window-lights.js (+ classes JSON)
#     public_lighting/viewer/publish.sh        -> /data/window-time/street-lamps.js (+ lamp tiles)
#     dynamizer/viewer/publish.sh              -> /data/ec-time/dynamizer-time.js
# - The stock client and its container are not changed.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
CONTAINER=${CONTAINER:-citydb-442-webmap}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
PAGE_DIR=$DATA/torino-time

for f in tree-time/tree-phenology.js window-time/window-lights.js window-time/street-lamps.js \
         window-time/window_light_classes.json ec-time/dynamizer-time.js; do
  ssh "$HOST" "test -s $DATA/$f" || { echo "missing on the server: $DATA/$f (publish that page first)" >&2; exit 1; }
done

ssh "$HOST" "docker exec $CONTAINER cat /var/www/3dwebclient/index.html" > "$HERE/index.stock.html"
python3 - "$HERE/index.stock.html" "$HERE/index.html" <<'PY'
import sys
src, dst = sys.argv[1:3]
s = open(src, encoding="utf-8").read()
assert s.count("<head>") == 1 and s.count('<script src="script.js"></script>') == 1, "client index.html changed; check the patch"
s = s.replace("<head>", '<head>\n    <base href="/3dwebclient/">  <!-- added: page lives in /data/torino-time/ -->', 1)
s = s.replace('<script src="script.js"></script>',
              '<script src="script.js"></script>\n'
              '<!-- added: every Torino Dynamizer on one clock (cim-database/dynamizer/torino-time) -->\n'
              "<script>window.dynamizerTimeDefaults = {cycle: 'week'};  // the Energy Center's 2025 run follows any year</script>\n"
              '<script src="/data/tree-time/tree-phenology.js"></script>\n'
              '<script src="/data/window-time/window-lights.js"></script>\n'
              '<script src="/data/window-time/street-lamps.js"></script>\n'
              '<script src="/data/ec-time/dynamizer-time.js"></script>\n'
              '<script src="/data/torino-time/torino-time.js"></script>', 1)
open(dst, "w", encoding="utf-8").write(s)
PY
rm "$HERE/index.stock.html"
ssh "$HOST" "mkdir -p $PAGE_DIR"
rsync -a "$HERE/index.html" "$HERE/torino-time.js" "$HOST:$PAGE_DIR/"
echo "published: http://130.192.238.11:28000/data/torino-time/index.html"
