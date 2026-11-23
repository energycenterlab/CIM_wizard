"""Live Energy ADE export against the Alderaan sample (citydb-442-energyade3, port 25432).

Run: pytest -m live. Measured 2026-11-18: 13 buildings with ng3 rows, 13 ThermalZones,
24 PartyWallSurfaces (12 of them owned by no building), 99 thermal-boundary links.
"""

import socket

import pytest
from lxml import etree
from sqlalchemy import text

pytestmark = pytest.mark.live

ALDERAAN_PORT = 25432
NRG3 = "http://www.citygml.org/ade/energy/3.0"
GML_ID = "{http://www.opengis.net/gml}id"
XLINK = "{http://www.w3.org/1999/xlink}href"


@pytest.fixture(scope="module")
def alderaan_export():
    from app.citydb import buildings
    from app.citydb.meta import read_srs
    from app.db import build_engine
    from app.exporters.citygml import iter_citygml
    from app.exporters.citygml_ade import EnergyAdeWriter
    from app.settings import get_settings

    settings = get_settings().model_copy(update={"CITYDB_PORT": ALDERAAN_PORT})
    try:
        socket.create_connection((settings.CITYDB_HOST, ALDERAAN_PORT), timeout=3).close()
    except OSError:
        pytest.skip("Alderaan database not reachable")
    engine = build_engine(settings)
    with engine.connect() as conn:
        building_ids = [row.id for row in conn.execute(text("SELECT id FROM ng3_building ORDER BY id"))]
        srs = read_srs(conn)
        envelope = buildings.read_envelope_3d(conn, building_ids)
    document = b"".join(iter_citygml(engine, building_ids, srs["gml_srs_name"], envelope, ade=EnergyAdeWriter()))
    engine.dispose()
    return document


def test_alderaan_energy_ade_export_is_xsd_valid(alderaan_export):
    from app.validation.xsd import validate_citygml

    for engine_name in ("lxml", "xmlschema"):
        report = validate_citygml(alderaan_export, engine=engine_name, max_errors=5)
        assert report.valid, (engine_name, report.errors)


def test_alderaan_counts_match_ng3_rows(alderaan_export):
    tree = etree.fromstring(alderaan_export)
    assert len(tree.findall(f".//{{{NRG3}}}ThermalZone")) == 13
    assert len(tree.findall(f".//{{{NRG3}}}PartyWallSurface")) == 24
    assert len(tree.findall(f".//{{{NRG3}}}thermalBoundary")) == 99


def test_every_xlink_resolves_inside_the_document(alderaan_export):
    tree = etree.fromstring(alderaan_export)
    written = {element.get(GML_ID) for element in tree.iter() if element.get(GML_ID)}
    hrefs = [element.get(XLINK) for element in tree.iter() if element.get(XLINK)]
    assert hrefs
    assert [href for href in hrefs if href[1:] not in written] == []
