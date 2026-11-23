"""Energy ADE schema mapping parsing and the beta-7 defect fixes, offline.

Input: cim-database/ade-extensions/energy-ade-3-beta7-0.4/schema-mapping/schema-mapping.xml,
the same mapping the 3DCityDB on 65432 and 25432 stores in citydb.ade.
"""

from lxml import etree

from app.citydb.ade_mapping import AttributeDef, parse_schema_mapping
from app.citydb.ade_ng3 import column_value, resolve_column
from app.exporters.citygml_ade import ELEMENT_ALIASES, format_value
from app.exporters.xsd_order import sort_children
from app.settings import PROJECT_DIR

MAPPING_FILE = (
    PROJECT_DIR.parent / "cim-database" / "ade-extensions" / "energy-ade-3-beta7-0.4" / "schema-mapping" / "schema-mapping.xml"
)


def _mapping():
    return parse_schema_mapping(MAPPING_FILE.read_text(encoding="utf-8"))


def _attribute(mapping, type_id, column):
    return next(m for m in mapping.types[type_id].members if isinstance(m, AttributeDef) and m.value_column == column)


def test_mapping_has_the_energy_ade_types_and_injections():
    mapping = _mapping()
    assert mapping.namespace == "http://www.citygml.org/ade/energy/3.0"
    assert mapping.db_prefix == "ng3"
    assert len(mapping.types) == 73
    assert [injection.table for injection in mapping.injections] == [
        "ng3_cityobject", "ng3_building", "ng3_thematic_surface", "ng3_opening"
    ]


def test_thermal_zone_inherits_partition_members_base_first():
    mapping = _mapping()
    chain = [type_def.id for type_def in mapping.chain("ng3_ThermalZoneType")]
    assert chain == ["ng3_AbstractBuildingPartitionType", "ng3_AbstractThermalZoneType", "ng3_ThermalZoneType"]
    assert mapping.is_cityobject("ng3_ThermalZoneType")


def test_subtype_members_read_their_own_table():
    tables = {table for table, _ in _parse_pv_members()}
    assert tables == {"ng3_device", "ng3_solar_collector"}


def _parse_pv_members():
    return _mapping().members_with_tables("ng3_PhotovoltaicCollectorType")


def test_qualified_attribute_source_goes_to_source_element():
    attribute = _attribute(_mapping(), "ng3_AbstractQualifiedAttributeType", "source")
    assert attribute.element == "source"


def test_collector_type_goes_to_type_element():
    attribute = _attribute(_mapping(), "ng3_SolarThermalCollectorType", "type")
    assert attribute.element == "type"


def test_unit_attribute_is_parsed():
    mapping = _mapping()
    members = mapping.members_of("ng3_RegularTimeSeriesType")
    time_interval = next(m for m in members if isinstance(m, AttributeDef) and m.element == "timeInterval")
    assert ("unit", "time_interval_unit") in time_interval.xml_attributes


def test_misspelt_column_and_its_uom_resolve_to_the_table_columns():
    row = {"open_to_surf_ratio": 0.2, "open_to_surf_ratio_uom": "ratio"}
    assert column_value(row, "open_to_surf_ration") == 0.2
    assert resolve_column(row, "open_to_surf_ration_uom") == "open_to_surf_ratio_uom"


def test_values_element_is_renamed_for_the_beta7_xsd():
    assert ELEMENT_ALIASES["values"] == "valuesList"


def test_booleans_stored_as_numbers_become_xml_booleans():
    assert format_value(1, "boolean") == "true"
    assert format_value(0, "boolean") == "false"


def test_ade_property_is_moved_to_its_xsd_position_in_a_building():
    bldg = "http://www.opengis.net/citygml/building/2.0"
    gen = "http://www.opengis.net/citygml/generics/2.0"
    nrg3 = "http://www.citygml.org/ade/energy/3.0"
    building = etree.Element(f"{{{bldg}}}Building")
    etree.SubElement(building, f"{{{bldg}}}function")
    etree.SubElement(building, f"{{{nrg3}}}bdgType")
    etree.SubElement(building, f"{{{nrg3}}}referencePoint")  # a CityObject-level ADE property
    etree.SubElement(building, f"{{{gen}}}stringAttribute")
    sort_children(building)
    order = [etree.QName(child).localname for child in building]
    assert order == ["referencePoint", "stringAttribute", "function", "bdgType"]
