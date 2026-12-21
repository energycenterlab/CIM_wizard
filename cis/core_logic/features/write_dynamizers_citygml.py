from pathlib import Path
from xml.sax.saxutils import escape

HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:dyn="http://www.citygml.org/ade/dynamizer_ade/1.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)
INTERPOLATION = "http://www.opengis.net/def/timeseries/InterpolationCode/"


def _attr(name: str, value) -> str:
    tag = "intAttribute" if isinstance(value, int) and not isinstance(value, bool) else "stringAttribute"
    return f'<gen:{tag} name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:{tag}>'


def _tvp_xml(ts_id: str, points: list, interpolation: str, uom: str) -> str:
    """TimeseriesML 1.0 TVP, the same encoding the 3DCityDB loaders store in dym_atomictimeseries."""
    out = [
        '<tsml:TimeseriesTVP xmlns:tsml="http://www.opengis.net/tsml/1.0" '
        'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'gml:id="{ts_id}_tvp">',
        "<tsml:metadata><tsml:TimeseriesMetadata><tsml:temporalExtent>"
        f'<gml:TimePeriod gml:id="{ts_id}_period"><gml:beginPosition>{points[0][0].isoformat()}</gml:beginPosition>'
        f"<gml:endPosition>{points[-1][0].isoformat()}</gml:endPosition></gml:TimePeriod>"
        "</tsml:temporalExtent></tsml:TimeseriesMetadata></tsml:metadata>",
        "<tsml:defaultPointMetadata><tsml:PointMetadata>"
        f'<tsml:interpolationType xlink:href="{INTERPOLATION}{interpolation}" xlink:title="{interpolation}"/>'
        f'<tsml:uom code="1">{escape(uom)}</tsml:uom>'
        "</tsml:PointMetadata></tsml:defaultPointMetadata>",
    ]
    for time, value, comment in points:
        text = " ".join(f"{c:.4f}" for c in value) if isinstance(value, (tuple, list)) else f"{value:g}"
        note = f"<tsml:comment>{escape(str(comment))}</tsml:comment>" if comment else ""
        out.append(f"<tsml:point><tsml:TimeValuePair><tsml:time>{time.isoformat()}</tsml:time>"
                   f"<tsml:value>{text}</tsml:value>{note}</tsml:TimeValuePair></tsml:point>")
    out.append("</tsml:TimeseriesTVP>")
    return "".join(out)


def _sensor_xml(sensor: dict | None) -> str:
    """dyn:linkToSensor: where the live values of the attribute come from (sensorID, serviceType, URL)."""
    if not sensor:
        return ""
    link = f"<dyn:linkToObservation>{escape(sensor['linkToObservation'])}</dyn:linkToObservation>" if sensor.get("linkToObservation") else ""
    return (f"<dyn:linkToSensor><dyn:SensorConnection><dyn:sensorID>{escape(str(sensor['sensorID']))}</dyn:sensorID>"
            f"<dyn:serviceType>{escape(sensor['serviceType'])}</dyn:serviceType>{link}</dyn:SensorConnection></dyn:linkToSensor>")


def dynamizer_member_xml(dynamizer: dict) -> str:
    """One `core:cityObjectMember` holding one `dyn:Dynamizer` (the dict format of `write_dynamizers_citygml`).
    Needs the prefixes core, dyn, gen and gml on the enclosing CityModel."""
    points = dynamizer["points"]
    ts_id = dynamizer["gml_id"].replace("DYN_", "TS_", 1) + f"_{points[0][0].year}"
    return "".join([
        f'<core:cityObjectMember><dyn:Dynamizer gml:id="{dynamizer["gml_id"]}">',
        f"<gml:name>{escape(dynamizer['name'])}</gml:name>",
        *(_attr(k, v) for k, v in dynamizer.get("attributes", {}).items()),
        f"<dyn:attributeRef>{escape(dynamizer['attribute_ref'])}</dyn:attributeRef>",
        f"<dyn:startTime>{points[0][0].isoformat()}</dyn:startTime>",
        f"<dyn:endTime>{points[-1][0].isoformat()}</dyn:endTime>",
        f'<dyn:dynamicData><dyn:AtomicTimeseries gml:id="{ts_id}">',
        "<dyn:dynamicDataTVP>",
        _tvp_xml(ts_id, points, dynamizer["interpolation"], dynamizer["uom"]),
        "</dyn:dynamicDataTVP></dyn:AtomicTimeseries></dyn:dynamicData>",
        _sensor_xml(dynamizer.get("sensor")),
        "</dyn:Dynamizer></core:cityObjectMember>\n",
    ])


def write_dynamizers_citygml(dynamizers: list[dict], path: str | Path, model_name: str = "torino_dynamizers") -> int:
    """Write Dynamizers as CityGML 2.0 + Dynamizer ADE 1.0 (TUM, http://www.citygml.org/ade/dynamizer_ade/1.0).

    Each dict (from `tree_phenology_dynamizers`, `window_light_dynamizers`, `street_lamp_dynamizers`,
    `transit_line_dynamizers`)
    becomes a top-level `dyn:Dynamizer` whose `attributeRef` points at an appearance attribute of
    another layer (e.g. //app:X3DMaterial[@gml:id='mat_leaf_linden']/app:diffuseColor), with an inline
    `dyn:AtomicTimeseries` holding a TimeseriesML TVP series (colour keyframes). Keys: gml_id, name,
    attribute_ref, interpolation (Continuous | ConstSucc), uom, points [(Timestamp, value, comment)] where a
    value is an (r, g, b) colour or a number, attributes {name: value}, and optionally sensor {sensorID,
    serviceType, linkToObservation} for a `dyn:linkToSensor` (e.g. the GTFS-RT feed of a transit line).
    Returns the number of Dynamizers written.
    """
    output = Path(path)
    with output.open("w", encoding="utf-8") as handle:
        handle.write(HEADER + f"<gml:name>{escape(model_name)}</gml:name>\n")
        for dynamizer in dynamizers:
            handle.write(dynamizer_member_xml(dynamizer))
        handle.write("</core:CityModel>\n")
    return len(dynamizers)
