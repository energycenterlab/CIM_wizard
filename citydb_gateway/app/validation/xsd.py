"""Offline XSD validation of CityGML 2.0 (+ Energy ADE 3.0 beta 7) with lxml or xmlschema.

The schema bundle in schemas/xsd/ mirrors the canonical URL tree (built by
scripts/build_schema_bundle.py). Every absolute schemaLocation the XSDs use
(schemas.opengis.net, www.w3.org, docs.oasis-open.org, www.citygml.org) is mapped
into that tree; any other URL, and any file outside the tree, is refused, so
schema loading never touches the network or the rest of the disk.

- lxml (libxml2): fast, line numbers; parses the whole document into memory, so
  documents above XMLSCHEMA_LAZY_ABOVE_BYTES are routed to xmlschema instead.
- xmlschema: XPath-style error paths; streams large files (`lazy`).
Untrusted documents: a DOCTYPE anywhere in the prolog is refused before parsing
(CityGML never needs one), and both parsers run without DTDs or entity expansion.

Measured 2026-11-18 (lxml 6.1 / libxml2 2.14, xmlschema 4.3): cim-database/report_house.gml
is valid in both engines; schema compile takes 0.3 s (lxml) and 1 s (xmlschema).
"""

from __future__ import annotations

import re
import threading
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal

import xmlschema
from lxml import etree

from app.settings import get_settings

Engine = Literal["lxml", "xmlschema"]

XMLSCHEMA_LAZY_ABOVE_BYTES = 20 * 1024 * 1024
PROLOG_SNIFF_BYTES = 1024 * 1024

URL_HOSTS = ("schemas.opengis.net", "www.w3.org", "docs.oasis-open.org", "www.citygml.org")

ENTRY_IMPORTS = (
    ("http://www.opengis.net/citygml/2.0", "http://schemas.opengis.net/citygml/2.0/cityGMLBase.xsd"),
    ("http://www.opengis.net/citygml/building/2.0", "http://schemas.opengis.net/citygml/building/2.0/building.xsd"),
    ("http://www.opengis.net/citygml/generics/2.0", "http://schemas.opengis.net/citygml/generics/2.0/generics.xsd"),
    ("http://www.opengis.net/citygml/appearance/2.0", "http://schemas.opengis.net/citygml/appearance/2.0/appearance.xsd"),
    ("http://www.opengis.net/citygml/cityobjectgroup/2.0", "http://schemas.opengis.net/citygml/cityobjectgroup/2.0/cityObjectGroup.xsd"),
    ("http://www.opengis.net/citygml/vegetation/2.0", "http://schemas.opengis.net/citygml/vegetation/2.0/vegetation.xsd"),
    ("http://www.opengis.net/citygml/transportation/2.0", "http://schemas.opengis.net/citygml/transportation/2.0/transportation.xsd"),
    ("http://www.opengis.net/citygml/relief/2.0", "http://schemas.opengis.net/citygml/relief/2.0/relief.xsd"),
    ("http://www.opengis.net/citygml/waterbody/2.0", "http://schemas.opengis.net/citygml/waterbody/2.0/waterBody.xsd"),
    ("http://www.opengis.net/citygml/landuse/2.0", "http://schemas.opengis.net/citygml/landuse/2.0/landUse.xsd"),
    ("http://www.opengis.net/citygml/cityfurniture/2.0", "http://schemas.opengis.net/citygml/cityfurniture/2.0/cityFurniture.xsd"),
    ("http://www.opengis.net/citygml/bridge/2.0", "http://schemas.opengis.net/citygml/bridge/2.0/bridge.xsd"),
    ("http://www.opengis.net/citygml/tunnel/2.0", "http://schemas.opengis.net/citygml/tunnel/2.0/tunnel.xsd"),
    ("http://www.citygml.org/ade/energy/3.0", "http://www.citygml.org/ade/energy/3.0/Energy_ADE_3.0_beta7.xsd"),
)


@dataclass(frozen=True)
class XsdIssue:
    line: int | None
    column: int | None
    path: str | None
    message: str


@dataclass(frozen=True)
class XsdReport:
    valid: bool
    engine: Engine
    errors: tuple[XsdIssue, ...]
    truncated: bool


_DOCTYPE_ISSUE = XsdIssue(
    line=1, column=None, path=None, message="DOCTYPE declarations (DTDs, entities) are not allowed in CityGML"
)
_ROOT_START = re.compile(rb"<[A-Za-z_]")


def bundle_dir() -> Path:
    return (get_settings().SCHEMA_DIR / "xsd").resolve()


def _inside(candidate: Path, root: Path) -> Path | None:
    resolved = candidate.resolve()
    return resolved if resolved.is_relative_to(root) else None


def local_path_for_url(url: str, root: Path) -> Path | None:
    """`http(s)://<known host>/<path>` -> file under `root`, or None (unknown host, or a
    path that would leave the bundle via `..`)."""
    for scheme in ("http://", "https://"):
        if not url.startswith(scheme):
            continue
        host_and_path = url[len(scheme):]
        if host_and_path.split("/", 1)[0] in URL_HOSTS:
            return _inside(root / host_and_path, root.resolve())
    return None


def entry_schema_text() -> str:
    imports = "\n".join(
        f'  <xs:import namespace="{namespace}" schemaLocation="{location}"/>' for namespace, location in ENTRY_IMPORTS
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'targetNamespace="urn:citydb-gateway:validation-entry" elementFormDefault="qualified">\n'
        f"{imports}\n</xs:schema>\n"
    )


class _BundleResolver(etree.Resolver):
    """Serves schema imports from the bundle only; anything else fails the compile."""

    def __init__(self, root: Path):
        super().__init__()
        self.root = root

    def resolve(self, url, public_id, context):  # noqa: ANN001 - lxml callback signature
        if url is None:
            return None
        if url.startswith(("http://", "https://")):
            local = local_path_for_url(url, self.root)
        else:
            plain = url[len("file://"):] if url.startswith("file://") else url
            local = _inside(Path(plain), self.root)
        if local is None or not local.is_file():
            raise etree.XMLSchemaParseError(f"schema {url} is not in the offline bundle {self.root}")
        return self.resolve_filename(str(local), context)


def _safe_lxml_parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False)


def _compile_lxml_schema() -> etree.XMLSchema:
    root = bundle_dir()
    parser = etree.XMLParser(no_network=True)
    parser.resolvers.add(_BundleResolver(root))
    entry = etree.parse(BytesIO(entry_schema_text().encode()), parser, base_url=str(root / "entry.xsd"))
    return etree.XMLSchema(entry)


_thread_state = threading.local()


def lxml_schema() -> etree.XMLSchema:
    """One compiled schema per thread: an lxml XMLSchema keeps its error_log on the instance,
    so sharing it across FastAPI's threadpool would mix errors of concurrent requests."""
    schema = getattr(_thread_state, "schema", None)
    if schema is None:
        schema = _compile_lxml_schema()
        _thread_state.schema = schema
    return schema


def _xmlschema_uri_mapper(url: str) -> str:
    local = local_path_for_url(url, bundle_dir())
    return local.as_uri() if local is not None else url


@lru_cache(maxsize=1)
def xmlschema_schema() -> xmlschema.XMLSchema10:
    """Built in `lax` mode: GML 3.1.1's referenceSystems.xsd contains a restriction that
    xmlschema's strict XSD 1.0 rules reject (libxml2 accepts it). The build is checked so
    that lax mode cannot hide any other schema problem."""
    root = bundle_dir()
    schema = xmlschema.XMLSchema10(
        entry_schema_text(),
        base_url=str(root),
        uri_mapper=_xmlschema_uri_mapper,
        allow="local",
        defuse="always",
        validation="lax",
    )
    unexpected = [error for error in schema.all_errors if "referenceSystems.xsd" not in str(error.url)]
    if not schema.built or unexpected:
        raise RuntimeError(
            f"xmlschema could not build the bundle in {root}: {unexpected[:3]}; rebuild it with "
            "scripts/build_schema_bundle.py"
        )
    return schema


def _head(source: Path | bytes) -> bytes:
    if isinstance(source, Path):
        with source.open("rb") as handle:
            return handle.read(PROLOG_SNIFF_BYTES)
    return source[:PROLOG_SNIFF_BYTES]


def prolog_declares_doctype(head: bytes) -> bool:
    """True if a DOCTYPE appears before the root element (or no root starts in `head`)."""
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        head = head.decode("utf-16", errors="ignore").encode("utf-8")
    match = _ROOT_START.search(head)
    if match is None:
        return b"<!DOCTYPE" in head or len(head) >= PROLOG_SNIFF_BYTES
    return b"<!DOCTYPE" in head[: match.start()]


def _size(source: Path | bytes) -> int:
    return source.stat().st_size if isinstance(source, Path) else len(source)


def validate_with_lxml(source: Path | bytes, max_errors: int = 100) -> XsdReport:
    schema = lxml_schema()
    parser = _safe_lxml_parser()
    try:
        if isinstance(source, Path):
            document = etree.parse(str(source), parser)
        else:
            document = etree.parse(BytesIO(source), parser)
    except etree.XMLSyntaxError as error:
        line, column = error.position if error.position else (None, None)
        issue = XsdIssue(line=line, column=column or None, path=None, message=f"not well-formed XML: {error.msg}")
        return XsdReport(valid=False, engine="lxml", errors=(issue,), truncated=False)

    if document.docinfo.doctype:
        return XsdReport(valid=False, engine="lxml", errors=(_DOCTYPE_ISSUE,), truncated=False)
    try:
        is_valid = schema.validate(document)
    except etree.XMLSchemaValidateError as error:
        issue = XsdIssue(line=None, column=None, path=None, message=f"validator failed: {error}")
        return XsdReport(valid=False, engine="lxml", errors=(issue,), truncated=False)
    if is_valid:
        return XsdReport(valid=True, engine="lxml", errors=(), truncated=False)
    entries = list(schema.error_log)
    issues = tuple(
        XsdIssue(line=entry.line, column=entry.column or None, path=entry.path, message=entry.message)
        for entry in entries[:max_errors]
    )
    return XsdReport(valid=False, engine="lxml", errors=issues, truncated=len(entries) > max_errors)


def _xmlschema_input(source: Path | bytes):
    """Small files: parse with the safe lxml parser so errors carry line numbers and exact
    paths. Large files: a lazy streaming resource that may not open anything else."""
    if _size(source) > XMLSCHEMA_LAZY_ABOVE_BYTES:
        stream = source.open("rb") if isinstance(source, Path) else BytesIO(source)
        return xmlschema.XMLResource(stream, lazy=True, defuse="always", allow="none")
    if isinstance(source, Path):
        return etree.parse(str(source), _safe_lxml_parser())
    return etree.parse(BytesIO(source), _safe_lxml_parser())


def _close(document) -> None:  # noqa: ANN001 - lxml tree or xmlschema resource
    close = getattr(document, "close", None)
    if close is not None:
        close()


def validate_with_xmlschema(source: Path | bytes, max_errors: int = 100) -> XsdReport:
    schema = xmlschema_schema()
    issues: list[XsdIssue] = []
    truncated = False
    document = None
    try:
        document = _xmlschema_input(source)
        for error in schema.iter_errors(document, use_location_hints=False):
            if len(issues) >= max_errors:
                truncated = True
                break
            line = getattr(error, "sourceline", None)
            issues.append(XsdIssue(line=line, column=None, path=error.path, message=error.reason or str(error)))
    except etree.XMLSyntaxError as error:
        line, column = error.position if error.position else (None, None)
        issues.append(XsdIssue(line=line, column=column or None, path=None, message=f"not well-formed XML: {error.msg}"))
    except ElementTree.ParseError as error:
        line, column = error.position if error.position else (None, None)
        issues.append(XsdIssue(line=line, column=column or None, path=None, message=f"not well-formed XML: {error}"))
    except xmlschema.XMLResourceError as error:
        issues.append(XsdIssue(line=None, column=None, path=None, message=f"refused document: {error}"))
    finally:
        if document is not None:
            _close(document)
    return XsdReport(valid=not issues, engine="xmlschema", errors=tuple(issues), truncated=truncated)


def validate_citygml(source: Path | bytes, engine: Engine = "lxml", max_errors: int = 100) -> XsdReport:
    """Validate a CityGML document. lxml requests above XMLSCHEMA_LAZY_ABOVE_BYTES are routed
    to xmlschema's streaming mode; the report names the engine that ran."""
    if prolog_declares_doctype(_head(source)):
        return XsdReport(valid=False, engine=engine, errors=(_DOCTYPE_ISSUE,), truncated=False)
    if engine == "xmlschema" or _size(source) > XMLSCHEMA_LAZY_ABOVE_BYTES:
        return validate_with_xmlschema(source, max_errors)
    return validate_with_lxml(source, max_errors)
