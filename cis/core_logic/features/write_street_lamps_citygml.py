from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd

from ._street_lamps import HEAD_RGB, LIGHT_OFF, POLE_RGB, prototype, rotation_matrix

SRS = "EPSG:32632"
HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:frn="http://www.opengis.net/citygml/cityfurniture/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)


def _attr(name: str, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _prototype_xml(pid: str, mount: str, height: float) -> tuple[str, list[str], list[str]]:
    parts = prototype(mount, height)
    ids = {"pole": [], "head": []}
    body = []
    for kind in ("pole", "head"):
        for k, ring in enumerate(parts[kind]):
            polygon_id = f"{pid}_{kind[0]}{k}"
            ids[kind].append(polygon_id)
            coords = " ".join(f"{x:g} {y:g} {z:g}" for x, y, z in ring + [ring[0]])
            body.append(f'<gml:surfaceMember><gml:Polygon gml:id="{polygon_id}"><gml:exterior><gml:LinearRing>'
                        f'<gml:posList srsDimension="3">{coords}</gml:posList></gml:LinearRing></gml:exterior>'
                        "</gml:Polygon></gml:surfaceMember>")
    return f'<gml:MultiSurface gml:id="{pid}">{"".join(body)}</gml:MultiSurface>', ids["pole"], ids["head"]


def _material_xml(material_id: str, diffuse, targets: list[str], emissive=None) -> str:
    emissive_xml = f"<app:emissiveColor>{emissive[0]:.4f} {emissive[1]:.4f} {emissive[2]:.4f}</app:emissiveColor>" if emissive else ""
    return (f'<app:surfaceDataMember><app:X3DMaterial gml:id="{material_id}">'
            "<app:ambientIntensity>0.4</app:ambientIntensity>"
            f"<app:diffuseColor>{diffuse[0]:.4f} {diffuse[1]:.4f} {diffuse[2]:.4f}</app:diffuseColor>"
            f"{emissive_xml}<app:specularColor>0 0 0</app:specularColor>"
            + "".join(f"<app:target>#{t}</app:target>" for t in targets)
            + "</app:X3DMaterial></app:surfaceDataMember>")


def write_street_lamps_citygml(lamps: pd.DataFrame, path: str | Path, model_name: str = "torino_street_lamps") -> int:
    """Write street lamps as CityGML 2.0 `frn:CityFurniture` (class street lighting) with LoD2 implicit geometry.

    One prototype per (mount, height), `proto_lamp_<mount>_<height>`, written once and referenced by
    xlink; each lamp places it at its ground point, turned so the arm faces the road. Poles use
    `mat_lamp_pole`, heads `mat_lamp_head` (emissive black = off), the material the street-lamp
    Dynamizer switches on from dusk to dawn. Needs `place_street_lamps` + `add_lamp_ground_height`.
    Returns the number of lamps written.
    """
    output = Path(path)
    written: dict[str, tuple[list[str], list[str]]] = {}
    with output.open("w", encoding="utf-8") as handle:
        handle.write(HEADER + f"<gml:name>{escape(model_name)}</gml:name>")
        handle.write(
            f'<gml:boundedBy><gml:Envelope srsName="{SRS}" srsDimension="3">'
            f"<gml:lowerCorner>{lamps.x_32632.min() - 3:.3f} {lamps.y_32632.min() - 3:.3f} {lamps.ground_z.min():.2f}</gml:lowerCorner>"
            f"<gml:upperCorner>{lamps.x_32632.max() + 3:.3f} {lamps.y_32632.max() + 3:.3f} {lamps.ground_z.max() + 13:.2f}</gml:upperCorner>"
            "</gml:Envelope></gml:boundedBy>\n"
        )
        for lamp in lamps.itertuples(index=False):
            pid = lamp.proto_id
            if pid in written:
                geometry = f'<core:relativeGMLGeometry xlink:href="#{pid}"/>'
            else:
                xml, pole_ids, head_ids = _prototype_xml(pid, lamp.mount, float(lamp.height_m))
                written[pid] = (pole_ids, head_ids)
                geometry = f"<core:relativeGMLGeometry>{xml}</core:relativeGMLGeometry>"
            matrix = " ".join(f"{round(v, 6) + 0.0:.6g}" for v in rotation_matrix(lamp.azimuth_deg))
            road = lamp.road_name if isinstance(lamp.road_name, str) else ""
            parts = [
                f'<core:cityObjectMember><frn:CityFurniture gml:id="lamp_{lamp.lamp_id}">',
                f"<gml:name>street lamp{(' ' + escape(road)) if road else ''}</gml:name>",
                _attr("lamp_source", lamp.source), _attr("osm_ref", lamp.osm_ref),
                _attr("road_class", lamp.highway) if lamp.highway else "",
                _attr("road_name", road) if road else "",
                _attr("mount", lamp.mount), _attr("height_m", f"{lamp.height_m:g}"),
                _attr("power_W", f"{lamp.power_W:g}"), _attr("luminous_flux_lm", f"{lamp.luminous_flux_lm:g}"),
                _attr("estimated", lamp.estimated) if lamp.estimated else "",
                _attr("ground_surface", lamp.ground_surface),
                "<frn:class>street lighting</frn:class><frn:function>street lamp</frn:function>",
                "<frn:lod2ImplicitRepresentation><core:ImplicitGeometry>",
                f"<core:transformationMatrix>{matrix}</core:transformationMatrix>",
                geometry,
                f'<core:referencePoint><gml:Point srsName="{SRS}" srsDimension="3">'
                f"<gml:pos>{lamp.x_32632:.3f} {lamp.y_32632:.3f} {lamp.ground_z:.2f}</gml:pos></gml:Point></core:referencePoint>",
                "</core:ImplicitGeometry></frn:lod2ImplicitRepresentation>",
                "</frn:CityFurniture></core:cityObjectMember>\n",
            ]
            handle.write("".join(parts))
        handle.write('<app:appearanceMember><app:Appearance gml:id="street_lamp_materials">')
        handle.write(_material_xml("mat_lamp_pole", POLE_RGB, [t for poles, _ in written.values() for t in poles]))
        handle.write(_material_xml("mat_lamp_head", HEAD_RGB, [t for _, heads in written.values() for t in heads], LIGHT_OFF))
        handle.write("</app:Appearance></app:appearanceMember>\n</core:CityModel>\n")
    return len(lamps)
