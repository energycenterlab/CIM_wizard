"""Validate a CityGML 2.0 + Synthesizer ADE file offline (OGC schemas from the citygml4j jar via an XML catalog)."""
# Called by validate.sh, which sets XML_CATALOG_FILES. Args: <ade.xsd> <instance.gml>
import sys, os
from lxml import etree
ade_xsd, instance = os.path.abspath(sys.argv[1]), sys.argv[2]
wrapper = f'''<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:wrapper">
 <xs:import namespace="http://www.opengis.net/citygml/building/2.0" schemaLocation="http://schemas.opengis.net/citygml/building/2.0/building.xsd"/>
 <xs:import namespace="http://www.opengis.net/citygml/cityfurniture/2.0" schemaLocation="http://schemas.opengis.net/citygml/cityfurniture/2.0/cityFurniture.xsd"/>
 <xs:import namespace="http://www.opengis.net/citygml/generics/2.0" schemaLocation="http://schemas.opengis.net/citygml/generics/2.0/generics.xsd"/>
 <xs:import namespace="http://www.polito.it/cim/ade/synthesizer/1.0" schemaLocation="file://{ade_xsd}"/>
</xs:schema>'''
schema = etree.XMLSchema(etree.fromstring(wrapper.encode(), base_url="file:///wrapper.xsd"))
print("schema compiles: OK")
doc = etree.parse(instance)
ok = schema.validate(doc)
print("instance valid:", ok)
for e in schema.error_log: print(" ", e.line, e.message)
# every xlink:href="#id" must resolve inside the file
ids = set(doc.xpath('//@gml:id', namespaces={'gml':'http://www.opengis.net/gml'}))
bad = [h for h in doc.xpath('//@xlink:href', namespaces={'xlink':'http://www.w3.org/1999/xlink'}) if h.startswith('#') and h[1:] not in ids]
print("dangling xlinks:", bad or "none")
sys.exit(0 if ok and not bad else 1)
