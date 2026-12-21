from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import xmlschema
from lxml import etree

REPO_ROOT = Path(__file__).resolve().parents[3]
BUNDLE = REPO_ROOT / "citydb_gateway" / "schemas" / "xsd"   # offline mirror: schemas.opengis.net, www.w3.org, ...
ADE_DIR = REPO_ROOT / "cim-database" / "ade-extensions"
HOSTS = ("schemas.opengis.net", "www.w3.org", "docs.oasis-open.org", "www.citygml.org")

CITYGML_MODULES = (
    ("citygml/2.0", "citygml/2.0/cityGMLBase.xsd"),
    ("citygml/building/2.0", "citygml/building/2.0/building.xsd"),
    ("citygml/generics/2.0", "citygml/generics/2.0/generics.xsd"),
    ("citygml/appearance/2.0", "citygml/appearance/2.0/appearance.xsd"),
    ("citygml/cityobjectgroup/2.0", "citygml/cityobjectgroup/2.0/cityObjectGroup.xsd"),
    ("citygml/vegetation/2.0", "citygml/vegetation/2.0/vegetation.xsd"),
    ("citygml/transportation/2.0", "citygml/transportation/2.0/transportation.xsd"),
    ("citygml/relief/2.0", "citygml/relief/2.0/relief.xsd"),
    ("citygml/waterbody/2.0", "citygml/waterbody/2.0/waterBody.xsd"),
    ("citygml/landuse/2.0", "citygml/landuse/2.0/landUse.xsd"),
    ("citygml/cityfurniture/2.0", "citygml/cityfurniture/2.0/cityFurniture.xsd"),
    ("citygml/bridge/2.0", "citygml/bridge/2.0/bridge.xsd"),
    ("citygml/tunnel/2.0", "citygml/tunnel/2.0/tunnel.xsd"),
)
ADE_SCHEMAS = {
    "http://www.citygml.org/ade/energy/3.0": "http://www.citygml.org/ade/energy/3.0/Energy_ADE_3.0_beta7.xsd",
    "http://www.citygml.org/ade/dynamizer_ade/1.0": (ADE_DIR / "dynamizer-ade-1.0/schema/dynamizer-ade-1.0.xsd").as_uri(),
    "http://www.polito.it/cim/ade/synthesizer/1.0": (ADE_DIR / "synthesizer-ade-1.0/schema/synthesizer-ade-1.0.xsd").as_uri(),
}


class _OfflineResolver(etree.Resolver):
    """Schema imports come from the offline bundle or the repo's ADE folders; anything else fails."""

    def resolve(self, url, public_id, context):  # noqa: ANN001 - lxml signature
        if url is None:
            return None
        local = None
        for scheme in ("http://", "https://"):
            if url.startswith(scheme) and url[len(scheme):].split("/", 1)[0] in HOSTS:
                local = (BUNDLE / url[len(scheme):]).resolve()
        if url.startswith("file://") or url.startswith("/"):
            local = Path(url.removeprefix("file://")).resolve()
        allowed = (BUNDLE.resolve(), ADE_DIR.resolve())
        if local is None or not local.is_file() or not any(local.is_relative_to(a) for a in allowed):
            raise etree.XMLSchemaParseError(f"schema {url} is not available offline")
        return self.resolve_filename(str(local), context)


def _imports() -> list[tuple[str, str]]:
    imports = [(f"http://www.opengis.net/{ns}", f"http://schemas.opengis.net/{loc}") for ns, loc in CITYGML_MODULES]
    return imports + list(ADE_SCHEMAS.items())


def _entry_text() -> str:
    return (
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:cis:validation-entry">'
        + "".join(f'<xs:import namespace="{ns}" schemaLocation="{loc}"/>' for ns, loc in _imports())
        + "</xs:schema>"
    )


def citygml_schema() -> etree.XMLSchema:
    """libxml2: CityGML 2.0 (all modules) + Energy ADE 3.0 beta 7 + Dynamizer ADE 1.0 + Synthesizer ADE 1.0, offline."""
    parser = etree.XMLParser(no_network=True)
    parser.resolvers.add(_OfflineResolver())
    return etree.XMLSchema(etree.fromstring(_entry_text().encode(), parser, base_url=str(BUNDLE / "entry.xsd")))


def _uri_mapper(url: str) -> str:
    for scheme in ("http://", "https://"):
        if url.startswith(scheme) and url[len(scheme):].split("/", 1)[0] in HOSTS:
            return (BUNDLE / url[len(scheme):]).as_uri()
    return url


@lru_cache(maxsize=1)
def citygml_xmlschema() -> xmlschema.XMLSchema10:
    """The same schema set in xmlschema, built `lax` only because of GML 3.1.1's referenceSystems.xsd (as in
    citydb_gateway/app/validation/xsd.py); any other build error is raised."""
    schema = xmlschema.XMLSchema10(_entry_text(), base_url=str(BUNDLE), uri_mapper=_uri_mapper,
                                   allow="local", defuse="always", validation="lax")
    unexpected = [e for e in schema.all_errors if "referenceSystems.xsd" not in str(e.url)]
    if not schema.built or unexpected:
        raise RuntimeError(f"the offline schema set does not build: {unexpected[:3]}")
    return schema


def validate_citygml_xsd(path: str | Path, max_errors: int = 20) -> dict:
    """Validate one CityGML file against CityGML 2.0 + Energy ADE + Dynamizer ADE + Synthesizer ADE, offline,
    with two engines, and check that every `xlink:href="#id"` resolves inside the file.

    - `valid` / `errors`: xmlschema, which follows the XSD 1.0 rules for xs:anyURI.
    - `lxml_errors`: libxml2's errors, except `dyn:attributeRef`. libxml2 rejects '[' and ']' in xs:anyURI,
      which XSD 1.0 allows (XLink 5.4), so the Dynamizer ADE's XPath attributeRef
      (//app:X3DMaterial[@gml:id='...']/app:diffuseColor) fails there only; `lxml_attributeref` counts those.
    Parses the whole document in memory: fine for the sample window, not for a city-wide file of several GB.
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=True)
    document = etree.parse(str(path), parser)
    lxml_schema = citygml_schema()
    lxml_schema.validate(document)
    lxml_log = [(e.line, e.message) for e in lxml_schema.error_log]
    attribute_ref = [e for e in lxml_log if "dynamizer_ade/1.0}attributeRef" in e[1] and "xs:anyURI" in e[1]]
    other = [e for e in lxml_log if e not in attribute_ref]

    errors = [(getattr(e, "sourceline", None), e.reason or str(e)) for e in citygml_xmlschema().iter_errors(document)]
    ns = {"gml": "http://www.opengis.net/gml", "xlink": "http://www.w3.org/1999/xlink"}
    ids = set(document.xpath("//@gml:id", namespaces=ns))
    dangling = sorted({h for h in document.xpath("//@xlink:href", namespaces=ns) if h.startswith("#") and h[1:] not in ids})
    return {
        "file": Path(path).name,
        "valid": not errors and not dangling,
        "error_count": len(errors),
        "errors": errors[:max_errors],
        "dangling_xlinks": dangling[:max_errors],
        "lxml_errors": other[:max_errors],
        "lxml_attributeref": len(attribute_ref),
    }
