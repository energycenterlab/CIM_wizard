"""CityGML buildings (+ Energy ADE zones) -> GeoJSON FeatureCollection in EPSG:4326 with z.

Features per building: the building (ground footprint), each thermal zone (its shell surfaces),
every boundary surface (ground, roof, wall) and every window.
Usage: python gml_building_to_geojson.py in.gml out.geojson [full_model.gml for the U-value library]
"""
import json
from pathlib import Path
import re
import sys

import xml.etree.ElementTree as etree
from pyproj import Transformer

NS = {
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "core": "http://www.opengis.net/citygml/2.0",
    "gml": "http://www.opengis.net/gml",
    "nrg3": "http://www.citygml.org/ade/energy/3.0",
    "xlink": "http://www.w3.org/1999/xlink",
}
GML_ID = f"{{{NS['gml']}}}id"
HREF = f"{{{NS['xlink']}}}href"
to_4326 = Transformer.from_crs("EPSG:32632", "EPSG:4326", always_xy=True)


def ring(pos_list):
    values = [float(v) for v in pos_list.split()]
    xs, ys, zs = values[0::3], values[1::3], values[2::3]
    lon, lat = to_4326.transform(xs, ys)
    return [[round(a, 8), round(b, 8), round(z, 3)] for a, b, z in zip(lon, lat, zs)]


def polygon_coords(polygon):
    rings = [ring(polygon.findtext("gml:exterior//gml:posList", namespaces=NS))]
    rings += [ring(p.text) for p in polygon.findall("gml:interior//gml:posList", NS)]
    return rings


def number(element, path):
    text = element.findtext(path, namespaces=NS)
    return float(text) if text is not None else None


def read_library(path):
    """U-values from the LayeredConstructionLibrary at the head of a (large) GML."""
    head = b""
    end_tag = b"</nrg3:LayeredConstructionLibrary>"
    with open(path, "rb") as f:
        while end_tag not in head:
            chunk = f.read(1 << 20)
            if not chunk:
                return {}
            head += chunk
    start = head.index(b"<nrg3:LayeredConstructionLibrary")
    stop = head.index(end_tag) + len(end_tag)
    fragment = (
        b'<root xmlns:gml="http://www.opengis.net/gml" xmlns:nrg3="http://www.citygml.org/ade/energy/3.0">'
        + head[start:stop] + b"</root>"
    )
    root = etree.fromstring(fragment)
    return {c.get(GML_ID): number(c, "nrg3:uValue") for c in root.iter(f"{{{NS['nrg3']}}}LayeredConstruction")}


def main(source, target, library_source=None):
    tree = etree.parse(source)
    u_values = {
        c.get(GML_ID): number(c, "nrg3:uValue")
        for c in tree.iter(f"{{{NS['nrg3']}}}LayeredConstruction")
    }
    if library_source:
        u_values.update(read_library(library_source))

    features = []

    def add(geometry_rings, properties):
        geometry = (
            {"type": "Polygon", "coordinates": geometry_rings[0]}
            if len(geometry_rings) == 1
            else {"type": "MultiPolygon", "coordinates": geometry_rings}
        )
        features.append({"type": "Feature", "id": properties["id"], "geometry": geometry, "properties": properties})

    for building in tree.iter(f"{{{NS['bldg']}}}Building"):
        building_id = building.get(GML_ID)

        polygons = {p.get(GML_ID): polygon_coords(p) for p in building.iter(f"{{{NS['gml']}}}Polygon")}
        # Which thermal zone's shell each polygon belongs to.
        zone_of_polygon = {}
        zones = building.findall("nrg3:thermalZone/nrg3:ThermalZone", NS)
        for zone in zones:
            for member in zone.findall("nrg3:lod2Solid//gml:surfaceMember", NS):
                zone_of_polygon.setdefault(member.get(HREF).lstrip("#"), []).append(zone.get(GML_ID))

        # Building: attributes, ground footprint as geometry.
        ground_rings = [
            polygons[p.get(GML_ID)]
            for p in building.findall("bldg:boundedBy/bldg:GroundSurface//gml:Polygon", NS)
        ]
        add(ground_rings, {
            "id": building_id,
            "feature_type": "Building",
            "building_id": building_id,
            "name": building.findtext("gml:name", namespaces=NS),
            "class": building.findtext("bldg:class", namespaces=NS),
            "function": building.findtext("bldg:function", namespaces=NS),
            "roof_type": building.findtext("bldg:roofType", namespaces=NS),
            "measured_height_m": number(building, "bldg:measuredHeight"),
            "storeys_above_ground": number(building, "bldg:storeysAboveGround"),
            "thermal_zone_ids": ",".join(z.get(GML_ID) for z in zones),
        })

        # Thermal zones: geometry = the shell's surfaces.
        for zone in zones:
            areas = {
                q.findtext("nrg3:type", namespaces=NS): number(q, "nrg3:value")
                for q in zone.findall("nrg3:area/nrg3:QualifiedArea", NS)
            }
            volumes = {
                q.findtext("nrg3:type", namespaces=NS): number(q, "nrg3:value")
                for q in zone.findall("nrg3:volume/nrg3:QualifiedVolume", NS)
            }
            shell = [m.get(HREF).lstrip("#") for m in zone.findall("nrg3:lod2Solid//gml:surfaceMember", NS)]
            add([polygons[p] for p in shell], {
                "id": zone.get(GML_ID),
                "feature_type": "ThermalZone",
                "building_id": building_id,
                "name": zone.findtext("gml:name", namespaces=NS),
                "description": zone.findtext("gml:description", namespaces=NS),
                "footprint_area_m2": areas.get("footprintArea"),
                "gross_floor_area_m2": areas.get("grossFloorArea"),
                "gross_volume_m3": volumes.get("grossVolume"),
                "is_heated": zone.findtext("nrg3:isHeated", namespaces=NS) == "true",
                "is_cooled": zone.findtext("nrg3:isCooled", namespaces=NS) == "true",
                "shell_surface_count": len(shell),
            })

        # Boundary surfaces (from bldg:boundedBy; thermalBoundary repeats them) and their windows.
        for surface in building.findall("bldg:boundedBy/*", NS):
            surface_id = surface.get(GML_ID)
            kind = surface.tag.split("}")[1]
            construction = surface.find("nrg3:layeredConstruction", NS)
            construction_id = construction.get(HREF).lstrip("#") if construction is not None else None
            own_polygons = [p.get(GML_ID) for p in surface.findall("bldg:lod2MultiSurface//gml:Polygon", NS)]
            level = re.search(r"_l(\d+)$", surface_id)
            zone_id = next((zone_of_polygon[p][0] for p in own_polygons if p in zone_of_polygon), None)
            add([polygons[p] for p in own_polygons], {
                "id": surface_id,
                "feature_type": kind,
                "building_id": building_id,
                "thermal_zone_id": zone_id,
                "level_index": int(level.group(1)) if level else None,
                "azimuth_deg": number(surface, "nrg3:bdgBdrySurfAzimuth"),
                "inclination_deg": number(surface, "nrg3:bdgBdrySurfInclination"),
                "is_adiabatic": surface.findtext("nrg3:bdgBdrySurfIsAdiabatic", namespaces=NS) == "true",
                "opening_to_surface_ratio": number(surface, "nrg3:bdgBdrySurfOpeningToSurfaceRatio"),
                "total_surface_area_m2": number(surface, "nrg3:bdgBdrySurfTotalSurfaceArea"),
                "construction_id": construction_id,
                "u_value_w_m2k": u_values.get(construction_id),
            })
            for window in surface.findall("bldg:opening/bldg:Window", NS):
                add([polygons[p.get(GML_ID)] for p in window.findall(".//gml:Polygon", NS)], {
                    "id": window.get(GML_ID),
                    "feature_type": "Window",
                    "building_id": building_id,
                    "parent_surface_id": surface_id,
                    "thermal_zone_id": zone_id,
                    "level_index": int(level.group(1)) if level else None,
                })

    collection = {
        "type": "FeatureCollection",
        "name": Path(source).stem,
        "features": features,
    }
    with open(target, "w", encoding="utf-8") as f:
        json.dump(collection, f, ensure_ascii=False)

    counts = {}
    for feature in features:
        counts[feature["properties"]["feature_type"]] = counts.get(feature["properties"]["feature_type"], 0) + 1
    print(target, counts)


if __name__ == "__main__":
    main(*sys.argv[1:4])
