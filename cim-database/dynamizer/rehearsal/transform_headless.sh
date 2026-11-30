#!/usr/bin/env bash
# Run the ADE Manager transformation without the GUI, on the laptop.
#   transform_headless.sh <ade.xsd> <output folder>
# Prints the full stack trace on failure (the GUI swallows Errors).
#
# The ADE Manager's graph library (AGG, AggV21Build.jar) uses JDK-internal XML classes.
# On Java 17+ they must be exported, otherwise Transform fails silently in the GUI with
# java.lang.IllegalAccessError. The same flags go into IMPEXP_OPTS for the GUI.
set -euo pipefail
XSD=$(realpath "${1:?ADE xsd}")
OUT=$(realpath -m "${2:?output folder}")
IMPEXP=${IMPEXP_HOME:-$HOME/3DCityDB-Importer-Exporter}
ADEM=$IMPEXP/plugins/plugin-ade-manager
CP="$(ls "$ADEM"/plugin-ade-manager-*.jar | head -1):$(ls "$IMPEXP"/lib/*.jar "$ADEM"/lib/*.jar | tr '\n' ':')"
EXPORTS=(--add-exports java.xml/com.sun.org.apache.xerces.internal.dom=ALL-UNNAMED
         --add-exports java.xml/com.sun.org.apache.xerces.internal.parsers=ALL-UNNAMED
         --add-exports java.xml/com.sun.org.apache.xml.internal.serialize=ALL-UNNAMED)
mkdir -p "$OUT"
cd "$(dirname "$0")"
java -Xmx2g -Djava.awt.headless=true "${EXPORTS[@]}" -cp "$CP" RunTransform.java "$XSD" "$OUT"
