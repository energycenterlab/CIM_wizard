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
#     public_lighting/luci_artista/viewer/publish.sh -> /data/window-time/noi-lights.js (+ Noi tiles)
#     dynamizer/viewer/publish.sh              -> /data/ec-time/dynamizer-time.js
#     transit/viewer/publish.sh <out_dir>      -> /data/torino_transit/transit.js (+ network JSON, stop tiles)
# - The stock client and its container are not changed.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=${HOST:-eclabuser@130.192.238.11}
CONTAINER=${CONTAINER:-citydb-442-webmap}
DATA=${DATA:-/home/eclabuser/cim/cim-database/webmap-data}
PAGE_DIR=$DATA/torino-time

for f in tree-time/tree-phenology.js window-time/window-lights.js window-time/street-lamps.js window-time/noi-lights.js \
         window-time/window_light_classes.json ec-time/dynamizer-time.js \
         torino_transit/transit.js torino_transit/transit_network.json; do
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
              '<script src="/data/window-time/noi-lights.js"></script>\n'
              '<script src="/data/ec-time/dynamizer-time.js"></script>\n'
              '<script src="/data/torino_transit/transit.js"></script>\n'
              '<script src="/data/torino-time/torino-time.js"></script>', 1)
open(dst, "w", encoding="utf-8").write(s)
PY
rm "$HERE/index.stock.html"
# short links: each redirects to the first link after the comment line that holds its marker in
# viewer_link_torino_time.txt
#   via-garibaldi.html     "Via Garibaldi"             all layers, Noi lit red
#   ifc-energy-center.html "IFC-rooted Energy Center"  torino_v2.4 (IFC Energy Center), no energy_center tiles
python3 - "$HERE/viewer_link_torino_time.txt" "$HERE" <<'PY'
import html, json, sys
src, out = sys.argv[1:3]
lines = open(src, encoding="utf-8").read().splitlines()
for marker, name, title in [
        ("Via Garibaldi", "via-garibaldi.html", "Via Garibaldi: Noi (Luci d'Artista), Torino time viewer"),
        ("IFC-rooted Energy Center", "ifc-energy-center.html", "Torino time viewer with the IFC Energy Center")]:
    i = next(k for k, l in enumerate(lines) if l.startswith("#") and marker in l)
    link = next(l for l in lines[i:] if l.startswith("http"))
    open(f"{out}/{name}", "w", encoding="utf-8").write(
        f'<!doctype html>\n<meta charset="utf-8">\n<title>{html.escape(title)}</title>\n'
        f'<meta http-equiv="refresh" content="0; url={html.escape(link)}">\n'
        f'<script>location.replace({json.dumps(link)});</script>\n'
        f'<a href="{html.escape(link)}">{html.escape(title)}</a>\n')
PY
ssh "$HOST" "mkdir -p $PAGE_DIR"
rsync -a "$HERE/index.html" "$HERE/torino-time.js" "$HERE/via-garibaldi.html" "$HERE/ifc-energy-center.html" "$HOST:$PAGE_DIR/"
echo "published: http://130.192.238.11:28000/data/torino-time/index.html"
echo "published: http://130.192.238.11:28000/data/torino-time/via-garibaldi.html (short link)"
echo "published: http://130.192.238.11:28000/data/torino-time/ifc-energy-center.html (short link, IFC Energy Center)"
