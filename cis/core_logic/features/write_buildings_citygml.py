from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon

from .write_dynamizers_citygml import dynamizer_member_xml

CRS = "EPSG:32632"
_SIG3D = "http://www.sig3d.org/codelists/standard/building/2.0/"
CLASS_FUNCTION = {
    "residential": ("habitation", "residential building"),
    "office": ("administration", "office building"),
    "educational": ("schools, education, research", "building for education and research"),
}
ROOF_TYPE_CODE = {"flat": "1000", "gabled": "3100"}
WINDOW_DAY_RGB = (168, 207, 232)   # daylight glass, see _window_lights.STATE_RGB
CITYMODEL_OPEN = (
    '<core:CityModel xmlns:bldg="http://www.opengis.net/citygml/building/2.0" '
    'xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:nrg3="http://www.citygml.org/ade/energy/3.0" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)
CITYMODEL_OPEN_CORE = (
    '<core:CityModel xmlns:bldg="http://www.opengis.net/citygml/building/2.0" '
    'xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)
SYN_NS = 'xmlns:syn="http://www.polito.it/cim/ade/synthesizer/1.0"'
DYN_NS = 'xmlns:dyn="http://www.citygml.org/ade/dynamizer_ade/1.0"'
SYN_CODELISTS = "http://www.polito.it/cim/ade/synthesizer/1.0/codelists/"
_TARGET_ID = re.compile(r"@gml:id='([^']+)'")


def _city_model_open(energy_ade: bool, syntheses: bool, dynamizers: bool) -> str:
    root = CITYMODEL_OPEN if energy_ade else CITYMODEL_OPEN_CORE
    extra = " ".join(ns for ns, used in ((SYN_NS, syntheses), (DYN_NS, dynamizers)) if used)
    return root[:-1] + " " + extra + ">" if extra else root


def _synthesis_members_xml(syntheses: dict) -> str:
    """The methods (gml:featureMember) and the syntheses (core:cityObjectMember) of the Synthesizer ADE."""
    methods = syntheses["methods"]
    out = []
    for method_id, group in methods.groupby("method_id", sort=False):
        first = group.iloc[0]
        targets = sorted({p for props in group["target_properties"] for p in props})
        out.append(
            f'<gml:featureMember><syn:SynthesisMethod gml:id="{escape(method_id)}">'
            f"<gml:name>{escape(first['name'])}</gml:name>"
            f'<syn:methodType codeSpace="{SYN_CODELISTS}MethodType.xml">{escape(first["method_type"])}</syn:methodType>'
            + "".join(f"<syn:targetProperty>{escape(t)}</syn:targetProperty>" for t in targets)
            + "<syn:softwareName>cis core_logic</syn:softwareName>"
            f"<syn:reference>{escape(first['reference'])}</syn:reference>"
            "</syn:SynthesisMethod></gml:featureMember>"
        )
    for synthesis in syntheses["syntheses"].itertuples(index=False):
        steps = methods.loc[methods["synthesis_id"].eq(synthesis.synthesis_id)].sort_values("step")
        out.append(
            f'<core:cityObjectMember><syn:Synthesis gml:id="{escape(synthesis.synthesis_id)}">'
            f"<gml:name>{escape(synthesis.name)}</gml:name>"
            f'<syn:status codeSpace="{SYN_CODELISTS}SynthesisStatus.xml">active</syn:status>'
            f"<syn:purpose>{escape(synthesis.purpose)}</syn:purpose>"
            f"<syn:baseModel>{escape(synthesis.base_model)}</syn:baseModel>"
            "<syn:creator>cis core_logic pipeline</syn:creator>"
            f"<syn:randomSeed>{int(synthesis.random_seed)}</syn:randomSeed>"
            + "".join(
                f"<syn:step><syn:SynthesisStep><syn:stepNumber>{int(step.step)}</syn:stepNumber>"
                f'<syn:method xlink:href="#{escape(step.method_id)}"/></syn:SynthesisStep></syn:step>'
                for step in steps.itertuples(index=False)
            )
            + "</syn:Synthesis></core:cityObjectMember>"
        )
    return "\n".join(out) + "\n"


def _estimates_by_building(syntheses: dict | None) -> dict:
    """building_id -> the `syn:attributeEstimate` elements of every synthesis, in synthesis and attribute order."""
    if not syntheses:
        return {}
    estimates = syntheses["estimates"].sort_values(["building_id", "synthesis_id", "property"], kind="stable")
    out: dict = {}
    for row in estimates.itertuples(index=False):
        if isinstance(row.uom, str):
            value = f'<syn:numericValue uom="{escape(row.uom)}">{row.numeric:.6g}</syn:numericValue>'
        else:
            value = f"<syn:value>{escape(str(row.value))}</syn:value>"
        out.setdefault(row.building_id, []).append(
            "<syn:attributeEstimate><syn:AttributeEstimate>"
            f"<syn:targetProperty>{escape(row.property)}</syn:targetProperty>{value}"
            f'<syn:dataOrigin codeSpace="{SYN_CODELISTS}DataOrigin.xml">estimated</syn:dataOrigin>'
            f'<syn:method xlink:href="#{escape(row.method_id)}"/>'
            f'<syn:synthesis xlink:href="#{escape(row.synthesis_id)}"/>'
            "</syn:AttributeEstimate></syn:attributeEstimate>"
        )
    return out


def _poslist(coordinates: np.ndarray) -> str:
    closed = coordinates
    if not np.allclose(coordinates[0], coordinates[-1]):
        closed = np.vstack([coordinates, coordinates[0]])
    return " ".join(f"{pt[0]:.4f} {pt[1]:.4f} {pt[2]:.4f}" for pt in closed)


def _polygon_xml(polygon: Polygon, polygon_id: str) -> str:
    exterior = shapely.get_coordinates(shapely.get_exterior_ring(polygon), include_z=True)
    parts = [
        f'<gml:Polygon gml:id="{polygon_id}" srsName="{CRS}" srsDimension="3">',
        "<gml:exterior><gml:LinearRing>",
        f"<gml:posList>{_poslist(exterior)}</gml:posList>",
        "</gml:LinearRing></gml:exterior>",
    ]
    for interior in polygon.interiors:
        hole = shapely.get_coordinates(interior, include_z=True)
        parts.append("<gml:interior><gml:LinearRing>")
        parts.append(f"<gml:posList>{_poslist(hole)}</gml:posList>")
        parts.append("</gml:LinearRing></gml:interior>")
    parts.append("</gml:Polygon>")
    return "".join(parts)


def _storeys_above(raw: object) -> int | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip().lower()
    if re.fullmatch(r"\d+", text):
        return int(text)
    match = re.fullmatch(r"(\d+)\+(\d+)", text)
    if match:
        return int(match.group(1)) + int(match.group(2))
    match = re.fullmatch(r"(\d+)\+s", text)
    if match:
        return int(match.group(1))
    return None


def _construction_year(period: object) -> str | None:
    if isinstance(period, str) and re.fullmatch(r"\d{4}", period.strip()):
        return period.strip()
    return None


def _window_xml(opening_id: str, polygon: Polygon) -> str:
    """One bldg:opening with a Window. The window geometry is LoD3, as CityGML 2.0 requires."""
    return (
        f'<bldg:opening><bldg:Window gml:id="{opening_id}">'
        "<bldg:lod3MultiSurface>"
        f'<gml:MultiSurface gml:id="{opening_id}_lod3" srsName="{CRS}" srsDimension="3">'
        f"<gml:surfaceMember>{_polygon_xml(polygon, f'{opening_id}_polygon')}</gml:surfaceMember>"
        "</gml:MultiSurface></bldg:lod3MultiSurface>"
        "</bldg:Window></bldg:opening>"
    )


def _surface_xml(surface: pd.Series, energy_ade: bool = True, openings_xml: str = "") -> str:
    tag = surface["surface_type"]
    surface_id = surface["surface_id"]
    lines = ["<bldg:boundedBy>", f'<bldg:{tag} gml:id="{surface_id}">']
    construction_id = surface["construction_id"]
    u_value = surface["u_value"]
    if energy_ade and isinstance(construction_id, str) and pd.notna(u_value):
        lines.append(f'<nrg3:layeredConstruction xlink:href="#{escape(construction_id)}"/>')
    lines.append("<bldg:lod2MultiSurface>")
    lines.append(f'<gml:MultiSurface gml:id="{surface_id}_lod2" srsName="{CRS}" srsDimension="3">')
    lines.append("<gml:surfaceMember>")
    lines.append(_polygon_xml(surface.geometry, f"{surface_id}_polygon"))
    lines.append("</gml:surfaceMember></gml:MultiSurface></bldg:lod2MultiSurface>")
    if openings_xml:
        lines.append(openings_xml)
    if energy_ade:
        lines.append(
            f'<nrg3:bdgBdrySurfAzimuth uom="decimal degree">{surface["azimuth_deg"]:.4f}</nrg3:bdgBdrySurfAzimuth>'
        )
        lines.append(
            f'<nrg3:bdgBdrySurfInclination uom="decimal degree">{surface["inclination_deg"]:.1f}</nrg3:bdgBdrySurfInclination>'
        )
        adiabatic = "true" if surface["is_adiabatic"] else "false"
        lines.append(f"<nrg3:bdgBdrySurfIsAdiabatic>{adiabatic}</nrg3:bdgBdrySurfIsAdiabatic>")
        lines.append(
            f'<nrg3:bdgBdrySurfOpeningToSurfaceRatio uom="unit interval">{surface["opening_ratio"]:.4f}</nrg3:bdgBdrySurfOpeningToSurfaceRatio>'
        )
        lines.append(
            f'<nrg3:bdgBdrySurfTotalSurfaceArea uom="m^2">{surface["area_m2"]:.4f}</nrg3:bdgBdrySurfTotalSurfaceArea>'
        )
    lines.append(f"</bldg:{tag}></bldg:boundedBy>")
    return "".join(lines)


def _device_xml(device: pd.Series) -> str:
    name = device["eureca_name"]
    if not isinstance(name, str):
        return ""
    element = device["device_element"]
    device_id = f"b_{device['building_id']}_heating"
    lines = [
        "<nrg3:device>",
        f'<nrg3:{element} gml:id="{device_id}">',
        f'<gml:name codeSpace="{escape(device["eureca_codespace"])}">{escape(name)}</gml:name>',
        "<nrg3:deviceOperation>",
        f'<nrg3:DeviceOperation gml:id="{device_id}_operation">',
        "<nrg3:type>spaceHeating</nrg3:type>",
        "</nrg3:DeviceOperation></nrg3:deviceOperation>",
    ]
    if element == "Boiler":
        lines.append(f'<nrg3:hasCondensation>{device["has_condensation"]}</nrg3:hasCondensation>')
    if element == "HeatPump":
        lines.append(f'<nrg3:heatSource>{escape(device["heat_source"])}</nrg3:heatSource>')
    lines.append(f"</nrg3:{element}></nrg3:device>")
    return "".join(lines)


def _library_xml(surfaces: gpd.GeoDataFrame, name: str, source: str) -> str:
    library = (
        surfaces.dropna(subset=["construction_id"])[["construction_id", "u_value", "surface_type"]]
        .dropna(subset=["u_value"])
        .drop_duplicates()
    )
    lines = [
        "<core:cityObjectMember>",
        '<nrg3:LayeredConstructionLibrary gml:id="torino_constructions">',
        f"<gml:name>{escape(name)}</gml:name>",
        f"<nrg3:source>{escape(source)}</nrg3:source>",
    ]
    for construction in library.itertuples(index=False):
        lines.append("<nrg3:libraryMember>")
        lines.append(f'<nrg3:LayeredConstruction gml:id="{escape(construction.construction_id)}">')
        lines.append(f"<gml:name>{escape(construction.construction_id)}</gml:name>")
        lines.append(f'<nrg3:uValue uom="W/(K*m^2)">{construction.u_value}</nrg3:uValue>')
        lines.append("</nrg3:LayeredConstruction></nrg3:libraryMember>")
    lines.append("</nrg3:LayeredConstructionLibrary></core:cityObjectMember>")
    return "".join(lines)


def _thermal_zone_xml(building_gml_id: str, height, storeys: int | None, faces: gpd.GeoDataFrame) -> str:
    ground = faces.loc[faces["surface_type"].eq("GroundSurface"), "area_m2"]
    footprint = float(ground.sum()) if len(ground) else None
    height_m = float(height) if height is not None and np.isfinite(height) else None
    lines = [
        "<nrg3:thermalZone>",
        f'<nrg3:ThermalZone gml:id="{building_gml_id}_zone">',
        "<gml:name>Thermal zone</gml:name>",
    ]
    if footprint is not None:
        lines.append(
            f'<nrg3:area><nrg3:QualifiedArea><nrg3:value uom="m^2">{footprint:.4f}</nrg3:value>'
            '<nrg3:type codeSpace="area_codeSpace">footprintArea</nrg3:type></nrg3:QualifiedArea></nrg3:area>'
        )
        if storeys is not None:
            lines.append(
                f'<nrg3:area><nrg3:QualifiedArea><nrg3:value uom="m^2">{footprint * storeys:.4f}</nrg3:value>'
                '<nrg3:type codeSpace="area_codeSpace">grossFloorArea</nrg3:type></nrg3:QualifiedArea></nrg3:area>'
            )
        if height_m is not None:
            lines.append(
                f'<nrg3:volume><nrg3:QualifiedVolume><nrg3:value uom="m^3">{footprint * height_m:.4f}</nrg3:value>'
                '<nrg3:type codeSpace="volume_codeSpace">grossVolume</nrg3:type></nrg3:QualifiedVolume></nrg3:volume>'
            )
    members = "".join(
        f'<gml:surfaceMember xlink:href="#{face.surface_id}_polygon"/>'
        for face in faces.itertuples(index=False)
    )
    lines.append(
        f'<nrg3:lod2Solid><gml:Solid gml:id="{building_gml_id}_zone_solid"><gml:exterior>'
        f'<gml:CompositeSurface gml:id="{building_gml_id}_zone_shell">{members}</gml:CompositeSurface>'
        "</gml:exterior></gml:Solid></nrg3:lod2Solid>"
    )
    lines.append("<nrg3:isCooled>false</nrg3:isCooled><nrg3:isHeated>true</nrg3:isHeated>")
    lines.append("<nrg3:coincidesWithLod2Hull>false</nrg3:coincidesWithLod2Hull>")
    lines.append("<nrg3:coincidesWithLod3Hull>false</nrg3:coincidesWithLod3Hull>")
    lines.append("</nrg3:ThermalZone></nrg3:thermalZone>")
    return "".join(lines)


def write_buildings_citygml(
    buildings: pd.DataFrame,
    surfaces: gpd.GeoDataFrame,
    devices: pd.DataFrame,
    path: str | Path,
    energy_ade: bool = True,
    city_model_name: str | None = None,
    library_name: str = "Torino residential constructions",
    library_source: str = "TABULA U-values on the building archetype",
    openings: gpd.GeoDataFrame | None = None,
    window_classes: pd.Series | dict | None = None,
    syntheses: dict | None = None,
    dynamizers: list[dict] | None = None,
) -> Path:
    """Write LoD2 buildings to CityGML 2.0 (with optional Energy ADE 3.0).

    `openings` (rows of `generate_facade_openings` with an `opening_id`) are written as LoD3
    `bldg:Window` openings of the wall surface named by their `surface_id`.
    `window_classes` (building_id -> window light class, from `assign_window_light_classes`) gives
    every window polygon the X3DMaterial `mat_window_<class>` (daylight colour), the material the
    window Dynamizers switch between daylight, lights on and lights off; each building also gets
    the generic attribute `window_light_class`.

    `syntheses` (from `build_archetype_syntheses`) adds the Synthesizer ADE 1.0: its methods and syntheses as
    members of the city model, and on each building one `syn:attributeEstimate` per synthesis and attribute
    (buildings that are not written are skipped). `dynamizers` (dicts of `write_dynamizers_citygml`) adds the
    Dynamizer ADE 1.0: only the Dynamizers whose `attributeRef` target is written in this file are kept
    (e.g. the window Dynamizers of `mat_window_<class>`), so the file has no dangling reference.
    """
    output = Path(path)
    windows_of: dict[str, list] = {}
    if openings is not None and len(openings):
        windows = openings.loc[openings["opening_id"].notna()]
        for surface_id, opening_id, polygon in zip(windows["surface_id"], windows["opening_id"], windows.geometry):
            windows_of.setdefault(surface_id, []).append((opening_id, polygon))
    usable = surfaces.loc[surfaces["surface_type"].eq("WallSurface"), "building_id"].unique()
    selected = surfaces.loc[surfaces["building_id"].isin(usable)].sort_values(
        ["building_id", "surface_type", "surface_id"]
    )
    attributes = buildings.drop(columns=["lod0_3d_footprint_32632"], errors="ignore")
    attributes = attributes.drop_duplicates("building_id").set_index("building_id", drop=False)
    device_rows = devices.set_index("building_id", drop=False)
    window_of = dict(window_classes) if window_classes is not None else {}
    window_targets: dict[str, list[str]] = {}

    minimum = selected.total_bounds
    z_values = shapely.get_coordinates(selected.geometry.to_numpy(), include_z=True)[:, 2]
    with output.open("w", encoding="utf-8") as handle:
        handle.write('<?xml version="1.0" encoding="utf-8"?>\n')
        handle.write(_city_model_open(energy_ade, bool(syntheses), bool(dynamizers)))
        if city_model_name:
            handle.write(f"<gml:name>{escape(city_model_name)}</gml:name>")
        handle.write(
            f'<gml:boundedBy><gml:Envelope srsName="{CRS}" srsDimension="3">'
            f"<gml:lowerCorner>{minimum[0]:.4f} {minimum[1]:.4f} {z_values.min():.4f}</gml:lowerCorner>"
            f"<gml:upperCorner>{minimum[2]:.4f} {minimum[3]:.4f} {z_values.max():.4f}</gml:upperCorner>"
            "</gml:Envelope></gml:boundedBy>"
        )
        if energy_ade:
            handle.write(_library_xml(selected, library_name, library_source) + "\n")
        else:
            handle.write("\n")
        if syntheses:
            handle.write(_synthesis_members_xml(syntheses))
        estimates_of = _estimates_by_building(syntheses)
        for building_id, faces in selected.groupby("building_id", sort=False):
            building = attributes.loc[building_id]
            device = device_rows.loc[building_id]
            lines = [
                "<core:cityObjectMember>",
                f'<bldg:Building gml:id="b_{building_id}">',
                f"<gml:name>building {building_id}</gml:name>",
            ]
            light_class = window_of.get(building_id)
            if isinstance(light_class, str):   # city-object attributes first, then the ADE device
                lines.append('<gen:stringAttribute name="window_light_class">'
                             f"<gen:value>{escape(light_class)}</gen:value></gen:stringAttribute>")
            if energy_ade:
                lines.append(_device_xml(device))
            lines.extend(estimates_of.get(building_id, ()))   # CityObject hooks, before the Building properties
            bclass, bfunc = CLASS_FUNCTION.get(building.get("building_type"), CLASS_FUNCTION["residential"])
            lines.append(f'<bldg:class codeSpace="{_SIG3D}_AbstractBuilding_class.xml">{bclass}</bldg:class>')
            lines.append(f'<bldg:function codeSpace="{_SIG3D}_AbstractBuilding_function.xml">{bfunc}</bldg:function>')
            year = _construction_year(building["construction_period"])
            if year is not None:
                lines.append(f"<bldg:yearOfConstruction>{year}</bldg:yearOfConstruction>")
            roof_code = ROOF_TYPE_CODE.get(building.get("roof_type"))
            if roof_code is not None:
                lines.append(f'<bldg:roofType codeSpace="{_SIG3D}_AbstractBuilding_roofType.xml">{roof_code}</bldg:roofType>')
            height = pd.to_numeric(building["building_height_m"], errors="coerce")
            if np.isfinite(height):
                lines.append(f'<bldg:measuredHeight uom="m">{float(height):.4f}</bldg:measuredHeight>')
            storeys = _storeys_above(building["floor_count_raw"])
            if storeys is not None:
                lines.append(f"<bldg:storeysAboveGround>{storeys}</bldg:storeysAboveGround>")
            for face in faces.itertuples(index=False):
                openings_xml = "".join(
                    _window_xml(opening_id, polygon) for opening_id, polygon in windows_of.get(face.surface_id, ())
                )
                lines.append(_surface_xml(pd.Series(face._asdict()), energy_ade=energy_ade, openings_xml=openings_xml))
                if isinstance(light_class, str):
                    for opening_id, _ in windows_of.get(face.surface_id, ()):
                        window_targets.setdefault(light_class, []).append(f"{opening_id}_polygon")
            if energy_ade:
                lines.append(_thermal_zone_xml(f"b_{building_id}", height, storeys, faces))
            lines.append("</bldg:Building></core:cityObjectMember>")
            handle.write("".join(lines) + "\n")
        if window_targets:
            handle.write('<app:appearanceMember><app:Appearance gml:id="window_materials">')
            day = tuple(round(c / 255, 4) for c in WINDOW_DAY_RGB)
            for light_class, targets in sorted(window_targets.items()):
                handle.write(
                    f'<app:surfaceDataMember><app:X3DMaterial gml:id="mat_window_{light_class}">'
                    "<app:ambientIntensity>0.4</app:ambientIntensity>"
                    f"<app:diffuseColor>{day[0]} {day[1]} {day[2]}</app:diffuseColor>"
                    "<app:specularColor>0 0 0</app:specularColor>"
                    + "".join(f"<app:target>#{t}</app:target>" for t in targets)
                    + "</app:X3DMaterial></app:surfaceDataMember>"
                )
            handle.write("</app:Appearance></app:appearanceMember>\n")
        written_targets = {f"mat_window_{light_class}" for light_class in window_targets}
        for dynamizer in dynamizers or ():
            target = _TARGET_ID.search(dynamizer["attribute_ref"])
            if target and target.group(1) in written_targets:
                handle.write(dynamizer_member_xml(dynamizer))
        handle.write("</core:CityModel>\n")
    return output
