#!/usr/bin/env bash
# Validate a CityGML 2.0 file that uses the Synthesizer ADE, offline.
# The OGC schemas (CityGML 2.0, GML 3.1.1, xAL) come from the citygml4j jar of the local Importer/Exporter;
# an XML catalog redirects http://schemas.opengis.net/... to them.
#   tools/validate.sh [instance.gml]     (default: examples/torino-synthesis-example.gml)
set -euo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
INSTANCE=$(realpath "${1:-$HERE/examples/torino-synthesis-example.gml}")
JAR=$(ls "${IMPEXP_HOME:-$HOME/3DCityDB-Importer-Exporter}"/lib/citygml4j-*.jar | head -1)
PY=${PYTHON:-/home/matia/anaconda3/envs/webgis/bin/python}
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
(cd "$TMP" && unzip -q "$JAR" 'org/citygml4j/schemas/*')
S=$TMP/org/citygml4j/schemas
{
  echo '<?xml version="1.0"?><catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
  for m in citygml/2.0/ citygml/building/2.0/ citygml/cityfurniture/2.0/ citygml/generics/2.0/; do
    echo "<rewriteURI uriStartString=\"http://schemas.opengis.net/$m\" rewritePrefix=\"file://$S/citygml/2.0.0/\"/>"
    echo "<rewriteSystem systemIdStartString=\"http://schemas.opengis.net/$m\" rewritePrefix=\"file://$S/citygml/2.0.0/\"/>"
  done
  echo "<rewriteURI uriStartString=\"http://schemas.opengis.net/gml/3.1.1/\" rewritePrefix=\"file://$S/gml/3.1.1/\"/>"
  echo "<rewriteSystem systemIdStartString=\"http://schemas.opengis.net/gml/3.1.1/\" rewritePrefix=\"file://$S/gml/3.1.1/\"/>"
  echo '</catalog>'
} > "$TMP/catalog.xml"
export XML_CATALOG_FILES=$TMP/catalog.xml
"$PY" -I "$HERE/tools/validate.py" "$HERE/schema/synthesizer-ade-1.0.xsd" "$INSTANCE"
for f in "$HERE"/codelists/*.xml; do
  xmllint --nonet --noout --schema http://schemas.opengis.net/gml/3.1.1/base/gml.xsd "$f"
done
