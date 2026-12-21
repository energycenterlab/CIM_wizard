#!/usr/bin/env bash
# Register (or list) this ADE on a 3DCityDB 4 container on eclab3, without the GUI. Runs on the laptop.
#
#   install/register_headless.sh <container> list
#   install/register_headless.sh <container> register
#   install/register_headless.sh <container> replace     (upgrade the registered syn ADE to this package, e.g. 1.0 -> 1.1)
#
#   <container>: citydb-v4-synclone (the rehearsal clone) or citydb-v4-4.4.0 (live, 65432).
#
# How: compiles RunRegister.java against the laptop's Importer/Exporter 5.5.3 + ADE Manager 2.3.3, copies
# the class, the ADE Manager plugin and this ADE package to eclab3, and runs it in the 3dcitydb/impexp:5.5.3
# image with --network container:<container>. Inside that namespace the database is 127.0.0.1, which its
# pg_hba.conf trusts, so no password is read, sent or stored.
#
# `register` is one transaction: it commits only if the ADE Manager logged no error and the checks in
# RunRegister.java pass (citydb.ade row, the 7 syn_ tables, del_/env_ functions, the del/env_cityobject
# hooks). Otherwise it rolls back (sequence values used by the attempt are not given back).
# `replace` also drops the views on syn_ tables and removes the registered syn ADE first, in the same
# transaction; apply sql/syn_views.sql and sql/syn_functions.sql again afterwards.
set -euo pipefail
C=${1:?container}
ACTION=${2:?list or register}
HOST=${HOST:-eclabuser@130.192.238.11}
REMOTE=${REMOTE:-cim/cim-database/synthesizer-rehearsal/register}
PREFIX=syn
FIRST_CLASS=14000
TABLES=8         # 1.1: + syn_geometryestimate
VERSION=1.1
HERE=$(cd "$(dirname "$0")" && pwd)
PKG=$(cd "$HERE/.." && pwd)
IMPEXP=${IMPEXP_HOME:-$HOME/3DCityDB-Importer-Exporter}
ADEM=$IMPEXP/plugins/plugin-ade-manager

BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
javac --release 21 -d "$BUILD" -cp "$(ls "$ADEM"/plugin-ade-manager-*.jar | head -1):$IMPEXP/lib/*" "$HERE/RunRegister.java"

ssh "$HOST" "mkdir -p $REMOTE"
rsync -a --delete "$BUILD"/ "$HOST:$REMOTE/classes/"
rsync -a --delete "$ADEM"/ "$HOST:$REMOTE/plugin-ade-manager/"
# the impexp image has no GUI jar, but the plugin class extends GUI types
rsync -a "$IMPEXP"/lib/impexp-client-gui-5.5.3.jar "$HOST:$REMOTE/gui/"
rsync -a --delete --exclude install --exclude tools --exclude docs "$PKG"/ "$HOST:$REMOTE/ade-package/"

ssh "$HOST" "docker run --rm --network container:$C -v \$HOME/$REMOTE:/work:ro --entrypoint java \
  3dcitydb/impexp:5.5.3 -Djava.awt.headless=true \
  --add-exports java.xml/com.sun.org.apache.xerces.internal.dom=ALL-UNNAMED \
  --add-exports java.xml/com.sun.org.apache.xerces.internal.parsers=ALL-UNNAMED \
  --add-exports java.xml/com.sun.org.apache.xml.internal.serialize=ALL-UNNAMED \
  -cp '/work/classes:/work/plugin-ade-manager/plugin-ade-manager-2.3.3.jar:/opt/impexp/lib/*:/work/gui/*:/work/plugin-ade-manager/lib/*' \
  RunRegister $ACTION /work/ade-package $PREFIX $FIRST_CLASS $TABLES $VERSION"
