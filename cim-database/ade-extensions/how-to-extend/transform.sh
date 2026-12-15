#!/usr/bin/env bash
# ADE Manager "Transform" without the GUI (laptop, Importer/Exporter 5.5.3 + ADE Manager 2.3.3, Java 21).
# Touches no database: it only writes CREATE/DROP SQL and schema-mapping.xml into the output folder.
#
#   transform.sh <ade.xsd> <output folder> <ADE name> <db prefix> <first objectclass id> <namespace> [version] [description]
#
# Example (the teaching ADE in this folder):
#   ./transform.sh example-ade/schema/cim-example-ade.xsd example-ade "CIM example ADE" cimx 13000 \
#       http://www.polito.it/cim/ade/example/1.0
#
# Object class ids already taken on 65432: Energy ADE 11001-11143, Dynamizer ADE 12000-12005.
# The three --add-exports flags are needed on Java 17+ (the ADE Manager's graph library uses JDK-internal XML classes).
set -euo pipefail
XSD=$(realpath "${1:?ade xsd}")
OUT=$(realpath -m "${2:?output folder}")
shift 2
IMPEXP=${IMPEXP_HOME:-$HOME/3DCityDB-Importer-Exporter}
ADEM=$IMPEXP/plugins/plugin-ade-manager
CP="$(ls "$ADEM"/plugin-ade-manager-*.jar | head -1):$(ls "$IMPEXP"/lib/*.jar "$ADEM"/lib/*.jar | tr '\n' ':')"
mkdir -p "$OUT"
cd "$(dirname "$0")"
java -Xmx2g -Djava.awt.headless=true \
    --add-exports java.xml/com.sun.org.apache.xerces.internal.dom=ALL-UNNAMED \
    --add-exports java.xml/com.sun.org.apache.xerces.internal.parsers=ALL-UNNAMED \
    --add-exports java.xml/com.sun.org.apache.xml.internal.serialize=ALL-UNNAMED \
    -cp "$CP" RunTransform.java "$XSD" "$OUT" "$@"
