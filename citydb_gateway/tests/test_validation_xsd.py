"""Offline XSD validation. The reference document is cim-database/report_house.gml
(CityGML 2.0 + Energy ADE 3.0 beta 7, nine variants of one house)."""

import socket

import pytest

from app.validation import xsd
from app.settings import PROJECT_DIR

REPORT_HOUSE = PROJECT_DIR.parent / "cim-database" / "report_house.gml"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("network disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def _broken_report_house() -> bytes:
    content = REPORT_HOUSE.read_bytes()
    content = content.replace(b"<bldg:measuredHeight", b"<bldg:measuredHeightX", 1)
    return content.replace(b"</bldg:measuredHeight>", b"</bldg:measuredHeightX>", 1)


def test_known_urls_map_into_the_bundle():
    root = xsd.bundle_dir()
    local = xsd.local_path_for_url("http://schemas.opengis.net/gml/3.1.1/base/gml.xsd", root)
    assert local == root / "schemas.opengis.net/gml/3.1.1/base/gml.xsd"
    assert local.is_file()


def test_unknown_host_is_not_mapped():
    assert xsd.local_path_for_url("http://example.com/evil.xsd", xsd.bundle_dir()) is None


@pytest.mark.parametrize("engine", ["lxml", "xmlschema"])
def test_report_house_is_valid_offline(engine):
    report = xsd.validate_citygml(REPORT_HOUSE, engine=engine)
    assert report.valid, report.errors[:3]


def test_lxml_reports_the_line_of_a_wrong_element():
    report = xsd.validate_citygml(_broken_report_house(), engine="lxml")
    assert not report.valid
    assert report.errors[0].line is not None
    assert "measuredHeightX" in report.errors[0].message


def test_xmlschema_reports_line_and_path_of_a_wrong_element():
    report = xsd.validate_citygml(_broken_report_house(), engine="xmlschema")
    assert not report.valid
    assert report.errors[0].line is not None
    assert report.errors[0].path.endswith("bldg:Building")


@pytest.mark.parametrize("engine", ["lxml", "xmlschema"])
def test_doctype_with_entities_is_refused(engine):
    hostile = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
        b'<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0">&e;</core:CityModel>'
    )
    report = xsd.validate_citygml(hostile, engine=engine)
    assert not report.valid
    assert all("root:" not in issue.message for issue in report.errors)


def test_not_well_formed_xml_is_reported_not_raised():
    report = xsd.validate_citygml(b"<core:CityModel", engine="lxml")
    assert not report.valid
    assert report.errors[0].message.startswith("not well-formed XML")


def test_dot_dot_url_cannot_leave_the_bundle():
    url = "http://schemas.opengis.net/../../../../etc/passwd"
    assert xsd.local_path_for_url(url, xsd.bundle_dir()) is None


def test_doctype_is_refused_on_the_streaming_path(monkeypatch):
    monkeypatch.setattr(xsd, "XMLSCHEMA_LAZY_ABOVE_BYTES", 0)
    hostile = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "boom">]><core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0"/>'
    report = xsd.validate_citygml(hostile, engine="lxml")
    assert not report.valid
    assert "DOCTYPE" in report.errors[0].message


def test_large_documents_are_routed_to_streaming_xmlschema(monkeypatch):
    monkeypatch.setattr(xsd, "XMLSCHEMA_LAZY_ABOVE_BYTES", 1000)
    report = xsd.validate_citygml(REPORT_HOUSE, engine="lxml")
    assert report.engine == "xmlschema"
    assert report.valid, report.errors[:3]


def test_malformed_xml_is_reported_by_xmlschema():
    report = xsd.validate_citygml(b"<core:CityModel xmlns:core='http://www.opengis.net/citygml/2.0'><a></core:CityModel>", engine="xmlschema")
    assert not report.valid
    assert report.errors[0].message.startswith("not well-formed XML")


def test_error_list_is_truncated_at_max_errors():
    content = REPORT_HOUSE.read_bytes().replace(b"<bldg:measuredHeight", b"<bldg:measuredHeightX").replace(
        b"</bldg:measuredHeight>", b"</bldg:measuredHeightX>"
    )
    report = xsd.validate_citygml(content, engine="lxml", max_errors=1)
    assert len(report.errors) == 1
    assert report.truncated


def test_oversized_upload_gets_413_and_leaves_no_temp_file(monkeypatch, tmp_path):
    import tempfile

    from fastapi.testclient import TestClient

    from app.settings import get_settings
    from main import app

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "UPLOAD_MAX_BYTES", 10)
    client = TestClient(app)
    response = client.post("/api/v1/validate/citygml", files={"file": ("x.gml", b"<a>" + b" " * 100 + b"</a>")})
    assert response.status_code == 413
    assert list(tmp_path.iterdir()) == []
