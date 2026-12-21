import re
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from ._wall_geometry import azimuth_inclination, newell_normal

CRS = "EPSG:32632"
SIG3D = "http://www.sig3d.org/codelists/standard/building/2.0/"
HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<core:CityModel xmlns:bldg="http://www.opengis.net/citygml/building/2.0" '
    'xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:nrg3="http://www.citygml.org/ade/energy/3.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)
# IDF surface type + outside boundary condition -> CityGML boundary surface (exterior shell only)
EXTERIOR = {
    ("wall", "outdoors"): "WallSurface", ("roof", "outdoors"): "RoofSurface",
    ("ceiling", "outdoors"): "RoofSurface", ("floor", "outdoors"): "OuterFloorSurface",
    ("wall", "ground"): "WallSurface", ("floor", "ground"): "GroundSurface", ("roof", "ground"): "RoofSurface",
}
OPENING = {"window": "Window", "glassdoor": "Door", "door": "Door"}


def gml_id(text: str, prefix: str = "") -> str:
    """A valid gml:id (NCName) from an IDF name: 'TZ LAB' -> 'TZ_LAB'."""
    clean = re.sub(r"[^A-Za-z0-9_.-]", "_", text.strip())
    return prefix + clean if prefix or not clean[:1].isalpha() else clean


def _poslist(points: np.ndarray) -> str:
    closed = np.vstack([points, points[:1]])
    return " ".join(f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in closed)


def _polygon(points: np.ndarray, pid: str) -> str:
    return (f'<gml:Polygon gml:id="{pid}"><gml:exterior><gml:LinearRing>'
            f"<gml:posList srsDimension=\"3\">{_poslist(points)}</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon>")


def _area(points: np.ndarray) -> float:
    nxt = np.roll(points, -1, axis=0)
    return 0.5 * float(np.linalg.norm(np.cross(points, nxt).sum(axis=0)))


def _attr(name: str, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _volume(faces: list[np.ndarray]) -> float:
    """Volume enclosed by outward-facing planar faces (divergence theorem; fan per face)."""
    total = 0.0
    for points in faces:
        for k in range(1, len(points) - 1):
            total += np.dot(points[0], np.cross(points[k], points[k + 1])) / 6.0
    return abs(total)


def write_idf_building_citygml(
    model: dict,
    path: str | Path,
    building_id: str = "EC_idf",
    name: str = "Energy Center (EnergyPlus model)",
    energy_ade: bool = True,
) -> dict:
    """Write a placed IDF model (`place_idf_model`) as one CityGML 2.0 building with Energy ADE 3.0.

    - Exterior shell: IDF surfaces facing outdoors or the ground become LoD2 `bldg:WallSurface`,
      `RoofSurface`, `GroundSurface` or `OuterFloorSurface`; their windows become LoD3 `bldg:Window`
      openings. Surfaces between zones (and adiabatic ones) stay inside the zones only.
    - Energy ADE (`energy_ade`): every IDF zone is an `nrg3:ThermalZone` `TZ_<name>` (the ids of the
      Energy Center zones and their simulation Dynamizers on 3DCityDB) with its closed LoD2 solid
      (exterior polygons by xlink, interior ones inline), floor area, volume, heated / cooled flags
      and the IDF's zone data (zone lists, thermostat, setpoints, HVAC, people, lighting, equipment)
      as generic attributes; opaque constructions go into a `LayeredConstructionLibrary` with their
      approximate U-values and each exterior surface carries azimuth, tilt, area and window ratio.
    Returns counts: {'surfaces', 'windows', 'zones', 'constructions'}.
    """
    surfaces = model["surfaces"]
    fenestrations = model["fenestrations"]
    u_values = model.get("u_values", {})
    placement = model.get("placement", {})
    windows_of: dict[str, list] = {}
    for f in fenestrations.itertuples(index=False):
        windows_of.setdefault(f.parent_surface, []).append(f)

    exterior, interior = [], []
    for s in surfaces.itertuples(index=False):
        condition = s.boundary_condition.lower()
        kind = EXTERIOR.get((s.surface_type.lower(), "ground" if condition.startswith("ground") else condition))
        (exterior if kind else interior).append((s, kind))
    used_constructions = sorted({s.construction for s, _ in exterior if s.construction in u_values})

    all_points = np.vstack(list(surfaces["vertices"]))
    lower, upper = all_points.min(axis=0), all_points.max(axis=0)
    ground_z = placement.get("ground_z", float(lower[2]))
    lines = [HEADER, f"<gml:name>{escape(name)}</gml:name>",
             f'<gml:boundedBy><gml:Envelope srsName="{CRS}" srsDimension="3">'
             f"<gml:lowerCorner>{lower[0]:.3f} {lower[1]:.3f} {lower[2]:.3f}</gml:lowerCorner>"
             f"<gml:upperCorner>{upper[0]:.3f} {upper[1]:.3f} {upper[2]:.3f}</gml:upperCorner></gml:Envelope></gml:boundedBy>\n"]
    if energy_ade and used_constructions:
        lines.append(f'<core:cityObjectMember><nrg3:LayeredConstructionLibrary gml:id="{building_id}_constructions">'
                     f"<gml:name>{escape(name)} constructions</gml:name>"
                     f"<nrg3:source>{escape(model.get('source', 'IDF'))}: U = 1 / (0.13 + sum of layer R + 0.04)</nrg3:source>")
        for construction in used_constructions:
            cid = gml_id(construction, f"{building_id}_c_")
            lines.append(f'<nrg3:libraryMember><nrg3:LayeredConstruction gml:id="{cid}"><gml:name>{escape(construction)}</gml:name>'
                         f'<nrg3:uValue uom="W/(K*m^2)">{u_values[construction]}</nrg3:uValue></nrg3:LayeredConstruction></nrg3:libraryMember>')
        lines.append("</nrg3:LayeredConstructionLibrary></core:cityObjectMember>\n")

    lines += [f'<core:cityObjectMember><bldg:Building gml:id="{building_id}">', f"<gml:name>{escape(name)}</gml:name>",
              _attr("source", f"{model.get('source', '')} (EnergyPlus {model.get('version', '')})"),
              _attr("idf_building_name", model.get("building_name", "")),
              _attr("idf_north_axis_deg", f"{model.get('north_axis_deg', 0):g}")]
    if placement:
        lines += [_attr("placement", f"turned {placement['angle_deg']:g} deg counter-clockwise and shifted onto the "
                                     f"footprint (IoU {placement['iou']:.3f}); model z = 0 at {ground_z:g} m"),
                  _attr("placement_iou", f"{placement['iou']:.4f}")]
    lines += [f'<bldg:class codeSpace="{SIG3D}_AbstractBuilding_class.xml">schools, education, research</bldg:class>',
              f'<bldg:function codeSpace="{SIG3D}_AbstractBuilding_function.xml">building for education and research</bldg:function>',
              f'<bldg:measuredHeight uom="m">{upper[2] - ground_z:.2f}</bldg:measuredHeight>']

    n_windows = 0
    for s, kind in exterior:
        sid = gml_id(s.name, f"{building_id}_s_")
        points = s.vertices
        azimuth, inclination = azimuth_inclination(newell_normal(points))
        area = _area(points)
        windows = windows_of.get(s.name, [])
        window_area = sum(_area(w.vertices) * w.multiplier for w in windows)
        opening_xml = "".join(
            f'<bldg:opening><bldg:{OPENING.get(w.surface_type.lower(), "Window")} gml:id="{gml_id(w.name, building_id + "_w_")}">'
            f"<gml:name>{escape(w.name)}</gml:name>{_attr('idf_construction', w.construction)}"
            f'<bldg:lod3MultiSurface><gml:MultiSurface srsName="{CRS}" srsDimension="3"><gml:surfaceMember>'
            f"{_polygon(w.vertices, gml_id(w.name, building_id + '_w_') + '_polygon')}</gml:surfaceMember></gml:MultiSurface>"
            f"</bldg:lod3MultiSurface></bldg:{OPENING.get(w.surface_type.lower(), 'Window')}></bldg:opening>"
            for w in windows
        )
        n_windows += len(windows)
        surface = [f'<bldg:boundedBy><bldg:{kind} gml:id="{sid}"><gml:name>{escape(s.name)}</gml:name>',
                   _attr("idf_construction", s.construction), _attr("idf_zone", s.zone),
                   _attr("idf_boundary_condition", s.boundary_condition)]
        if energy_ade and s.construction in u_values:
            surface.append(f'<nrg3:layeredConstruction xlink:href="#{gml_id(s.construction, building_id + "_c_")}"/>')
        surface.append(f'<bldg:lod2MultiSurface><gml:MultiSurface srsName="{CRS}" srsDimension="3"><gml:surfaceMember>'
                       f"{_polygon(points, sid + '_polygon')}</gml:surfaceMember></gml:MultiSurface></bldg:lod2MultiSurface>")
        surface.append(opening_xml)
        if energy_ade:
            surface.append(f'<nrg3:bdgBdrySurfAzimuth uom="decimal degree">{azimuth:.4f}</nrg3:bdgBdrySurfAzimuth>'
                           f'<nrg3:bdgBdrySurfInclination uom="decimal degree">{inclination:.1f}</nrg3:bdgBdrySurfInclination>'
                           "<nrg3:bdgBdrySurfIsAdiabatic>false</nrg3:bdgBdrySurfIsAdiabatic>"
                           f'<nrg3:bdgBdrySurfOpeningToSurfaceRatio uom="unit interval">{min(window_area / area, 1) if area else 0:.4f}'
                           "</nrg3:bdgBdrySurfOpeningToSurfaceRatio>"
                           f'<nrg3:bdgBdrySurfTotalSurfaceArea uom="m^2">{area:.4f}</nrg3:bdgBdrySurfTotalSurfaceArea>')
        surface.append(f"</bldg:{kind}></bldg:boundedBy>")
        lines.append("".join(surface))

    n_zones = 0
    if energy_ade:
        exterior_ids = {s.name: gml_id(s.name, f"{building_id}_s_") for s, _ in exterior}
        info = model.get("zone_info", {})
        for zone, faces in surfaces.groupby("zone", sort=True):
            zid = gml_id(zone)
            floor_area = sum(_area(p) for p, t in zip(faces["vertices"], faces["surface_type"]) if t.lower() == "floor")
            members = []
            for f in faces.itertuples(index=False):
                if f.name in exterior_ids:
                    members.append(f'<gml:surfaceMember xlink:href="#{exterior_ids[f.name]}_polygon"/>')
                else:
                    members.append(f"<gml:surfaceMember>{_polygon(f.vertices, gml_id(f.name, zid + '_'))}</gml:surfaceMember>")
            zone_info = info.get(zone, {})
            heated = zone_info.get("heating_setpoint", "none") != "none"
            cooled = zone_info.get("cooling_setpoint", "none") != "none" and "OFF" not in zone_info.get("cooling_setpoint", "")
            lines.append(
                f'<nrg3:thermalZone><nrg3:ThermalZone gml:id="{zid}"><gml:name>{escape(zone)}</gml:name>'
                + "".join(_attr(f"idf_{k}", v) for k, v in zone_info.items())
                + f'<nrg3:area><nrg3:QualifiedArea><nrg3:value uom="m^2">{floor_area:.4f}</nrg3:value>'
                '<nrg3:type codeSpace="area_codeSpace">netFloorArea</nrg3:type></nrg3:QualifiedArea></nrg3:area>'
                f'<nrg3:volume><nrg3:QualifiedVolume><nrg3:value uom="m^3">{_volume(list(faces["vertices"])):.4f}</nrg3:value>'
                '<nrg3:type codeSpace="volume_codeSpace">netVolume</nrg3:type></nrg3:QualifiedVolume></nrg3:volume>'
                f'<nrg3:lod2Solid><gml:Solid gml:id="{zid}_solid"><gml:exterior><gml:CompositeSurface gml:id="{zid}_shell">'
                + "".join(members)
                + "</gml:CompositeSurface></gml:exterior></gml:Solid></nrg3:lod2Solid>"
                f"<nrg3:isCooled>{str(cooled).lower()}</nrg3:isCooled><nrg3:isHeated>{str(heated).lower()}</nrg3:isHeated>"
                "<nrg3:coincidesWithLod2Hull>false</nrg3:coincidesWithLod2Hull>"
                "<nrg3:coincidesWithLod3Hull>false</nrg3:coincidesWithLod3Hull>"
                "</nrg3:ThermalZone></nrg3:thermalZone>"
            )
            n_zones += 1
    lines.append("</bldg:Building></core:cityObjectMember>\n</core:CityModel>\n")
    Path(path).write_text("\n".join(lines), encoding="utf-8")
    return {"surfaces": len(exterior), "windows": n_windows, "zones": n_zones, "constructions": len(used_constructions)}
