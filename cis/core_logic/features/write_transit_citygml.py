import math
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from ._transit import ATTRIBUTION, MATERIALS, METRO_DEPTH, prototypes

SRS = "EPSG:32632"
HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:grp="http://www.opengis.net/citygml/cityobjectgroup/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:frn="http://www.opengis.net/citygml/cityfurniture/2.0" '
    'xmlns:tran="http://www.opengis.net/citygml/transportation/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" xmlns:xlink="http://www.w3.org/1999/xlink">'
)


def _attr(name: str, value) -> str:
    if value is None or value == "" or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, (int, np.integer)) and not isinstance(value, bool):
        return f'<gen:intAttribute name="{name}"><gen:value>{int(value)}</gen:value></gen:intAttribute>'
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _pos(points: np.ndarray, closed: bool = False) -> str:
    pts = np.vstack([points, points[:1]]) if closed else points
    return " ".join(f"{x:.3f} {y:.3f} {z:.3f}" for x, y, z in pts)


def _matrix(rotation_deg: float | None) -> str:
    t = math.radians(rotation_deg or 0.0)
    c, s = math.cos(t), math.sin(t)
    return " ".join(f"{round(v, 6) + 0.0:.6g}" for v in (c, -s, 0, 0, s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1))


class _Prototypes:
    """Writes each prototype inline once, then by xlink; remembers its polygon ids per material."""

    def __init__(self):
        self.parts, self.written, self.targets = prototypes(), set(), {m: [] for m in MATERIALS}

    def geometry(self, pid: str) -> str:
        if pid in self.written:
            return f'<core:relativeGMLGeometry xlink:href="#{pid}"/>'
        self.written.add(pid)
        members = []
        for material, polygons in self.parts[pid].items():
            for k, ring in enumerate(polygons):
                polygon_id = f"{pid}_{material.removeprefix('mat_')}_{k}"
                self.targets[material].append(polygon_id)
                coords = " ".join(f"{x:g} {y:g} {z:g}" for x, y, z in ring + [ring[0]])
                members.append(f'<gml:surfaceMember><gml:Polygon gml:id="{polygon_id}"><gml:exterior><gml:LinearRing>'
                               f'<gml:posList srsDimension="3">{coords}</gml:posList></gml:LinearRing></gml:exterior>'
                               "</gml:Polygon></gml:surfaceMember>")
        return f'<core:relativeGMLGeometry><gml:MultiSurface gml:id="{pid}">{"".join(members)}</gml:MultiSurface></core:relativeGMLGeometry>'


def _implicit(lod_tag: str, protos: _Prototypes, pid: str, rotation_deg, x: float, y: float, z: float) -> str:
    return (f"<{lod_tag}><core:ImplicitGeometry><core:transformationMatrix>{_matrix(rotation_deg)}</core:transformationMatrix>"
            f"{protos.geometry(pid)}<core:referencePoint><gml:Point srsName=\"{SRS}\" srsDimension=\"3\">"
            f"<gml:pos>{x:.3f} {y:.3f} {z:.3f}</gml:pos></gml:Point></core:referencePoint></core:ImplicitGeometry></{lod_tag}>")


def write_transit_citygml(network: dict, path: str | Path, vehicles_in_service: dict | None = None,
                          model_name: str = "torino_transit") -> dict:
    """Write the draped GTT network (`drape_transit_network`) as CityGML 2.0, like the 3DCityDB layers on 65432.

    | gml:id | CityGML | content |
    |---|---|---|
    | `line_<route_id>` | `grp:CityObjectGroup` | one per line: mode, name, GTFS colour, agency, trips that day; members = its routes (role route), stops (stop), metro stations (station) |
    | `route_<shape_id>` | `gen:GenericCityObject` | a route variant: 3D curve (`lod1Geometry` MultiCurve) on the relief, the metro's at rail level |
    | `stop_<stop_id>` | `frn:CityFurniture` | bus / tram stop, implicit shelter or pole facing the road |
    | `tram_track_w<osm>_<k>` | `tran:Railway` | tram track: `lod0Network` centre line + `TrafficArea` track bed |
    | `metro_track_w<osm>_<k>` | `tran:Railway` | metro line 1 track at rail level (relief - 18 m, assumed) |
    | `metro_station_<stop_id>` | `gen:GenericCityObject` | 60 x 16 x 8 m station hall at rail level, along the track |
    | `metro_entrance_n<osm>` | `frn:CityFurniture` | red metro totem at an entrance |
    | `network_tram`, `network_metro` | `grp:CityObjectGroup` | tracks, stations and entrances of each network |

    `vehicles_in_service` (route_id -> int) is written on each line group as the generic attribute the
    line Dynamizers (`transit_line_dynamizers`) change over the day. Returns object counts.
    """
    protos = _Prototypes()
    routes, stops, lines = network["routes"], network["stops"], network["lines"]
    stations, tram, metro = network.get("stations"), network.get("tram_tracks"), network.get("metro_tracks")
    entrances = network.get("entrances")
    vehicles_in_service = vehicles_in_service or {}
    body, counts = [], {}

    members = {r: [] for r in lines["route_id"]}
    for route in routes.itertuples(index=False):
        if not route.curve_3d:
            continue
        rid = f"route_{route.shape_id}"
        for r in route.route_ids.split(","):
            members.setdefault(r, []).append(("route", rid))
        curves = "".join(f'<gml:curveMember><gml:LineString srsDimension="3"><gml:posList>{_pos(c)}</gml:posList></gml:LineString></gml:curveMember>'
                         for c in route.curve_3d)
        body.append(f'<core:cityObjectMember><gen:GenericCityObject gml:id="{rid}"><gml:name>{escape(str(route.headsign))}</gml:name>'
                    + _attr("shape_id", route.shape_id) + _attr("route_ids", route.route_ids) + _attr("mode", route.mode)
                    + _attr("direction_id", route.direction_id) + _attr("trips_day", int(route.trips_day))
                    + _attr("length_m", f"{route.length_m:.1f}")
                    + _attr("height", f"rail level, relief - {METRO_DEPTH:g} m (assumed)" if route.mode == "metro" else "relief + 0.35 m")
                    + f"<gen:class>public transport route</gen:class><gen:function>{route.mode}</gen:function>"
                    f'<gen:lod1Geometry><gml:MultiCurve srsName="{SRS}" srsDimension="3">{curves}</gml:MultiCurve></gen:lod1Geometry>'
                    "</gen:GenericCityObject></core:cityObjectMember>")
    counts["routes"] = sum(1 for c in routes["curve_3d"] if c)

    for stop in stops.itertuples(index=False):
        sid = f"stop_{stop.stop_id}"
        for r in stop.route_ids.split(","):
            members.setdefault(r, []).append(("stop", sid))
        short = ", ".join(sorted(lines.set_index("route_id").reindex(stop.route_ids.split(","))["short_name"].dropna()))
        body.append(f'<core:cityObjectMember><frn:CityFurniture gml:id="{sid}"><gml:name>{escape(str(stop.stop_name))}</gml:name>'
                    + _attr("stop_id", stop.stop_id) + _attr("stop_code", stop.stop_code) + _attr("lines", short)
                    + _attr("modes", stop.modes) + _attr("departures_day", int(stop.departures_day))
                    + _attr("wheelchair_boarding", stop.wheelchair_boarding) + _attr("shelter_source", stop.shelter_source)
                    + "<frn:class>transport</frn:class>"
                    + f"<frn:function>{'tram stop' if 'tram' in stop.modes else 'bus stop'}</frn:function>"
                    + _implicit("frn:lod2ImplicitRepresentation", protos, stop.prototype, stop.azimuth_deg,
                                stop.geometry.x, stop.geometry.y, stop.ground_z)
                    + "</frn:CityFurniture></core:cityObjectMember>")
    counts["stops"] = len(stops)

    network_members = {"tram": [], "metro": []}
    if stations is not None and len(stations):
        for station in stations.itertuples(index=False):
            sid = f"metro_station_{station.stop_id}"
            network_members["metro"].append(("station", sid))
            for r in station.route_ids.split(","):
                members.setdefault(r, []).append(("station", sid))
            body.append(f'<core:cityObjectMember><gen:GenericCityObject gml:id="{sid}"><gml:name>{escape(str(station.stop_name))}</gml:name>'
                        + _attr("stop_id", station.stop_id) + _attr("departures_day", int(station.departures_day))
                        + _attr("estimated", f"rail level relief - {METRO_DEPTH:g} m; hall 60 x 16 x 8 m")
                        + "<gen:class>metro station</gen:class><gen:function>metro</gen:function>"
                        + _implicit("gen:lod2ImplicitRepresentation", protos, "proto_metro_station", station.rotation_deg,
                                    station.geometry.x, station.geometry.y, station.rail_z)
                        + "</gen:GenericCityObject></core:cityObjectMember>")
    counts["metro_stations"] = 0 if stations is None else len(stations)

    bed_ids = []
    if tram is not None and len(tram):
        for track in tram.itertuples(index=False):
            tid = f"tram_track_w{track.osm_way_id}_{track.part}"
            network_members["tram"].append(("track", tid))
            quads = "".join(f'<gml:surfaceMember><gml:Polygon gml:id="{tid}_bed_{k}"><gml:exterior><gml:LinearRing>'
                            f"<gml:posList srsDimension=\"3\">{_pos(q, closed=True)}</gml:posList></gml:LinearRing></gml:exterior>"
                            "</gml:Polygon></gml:surfaceMember>" for k, q in enumerate(track.bed_quads))
            bed_ids += [f"{tid}_bed_{k}" for k in range(len(track.bed_quads))]
            body.append(f'<core:cityObjectMember><tran:Railway gml:id="{tid}"><gml:name>{escape(track.name or "tram track")}</gml:name>'
                        + _attr("osm_way_id", int(track.osm_way_id)) + _attr("service", track.service) + _attr("gauge", track.gauge)
                        + "<tran:class>tram track</tran:class><tran:function>tram</tran:function>"
                        f'<tran:trafficArea><tran:TrafficArea gml:id="{tid}_ta"><tran:function>tram track bed</tran:function>'
                        f'<tran:lod2MultiSurface><gml:MultiSurface srsName="{SRS}" srsDimension="3">{quads}</gml:MultiSurface></tran:lod2MultiSurface>'
                        "</tran:TrafficArea></tran:trafficArea>"
                        f'<tran:lod0Network><gml:GeometricComplex><gml:element><gml:LineString srsName="{SRS}" srsDimension="3">'
                        f"<gml:posList>{_pos(track.centre_3d)}</gml:posList></gml:LineString></gml:element></gml:GeometricComplex></tran:lod0Network>"
                        "</tran:Railway></core:cityObjectMember>")
    counts["tram_tracks"] = 0 if tram is None else len(tram)

    if metro is not None and len(metro):
        for track in metro.itertuples(index=False):
            tid = f"metro_track_w{track.osm_way_id}_{track.part}"
            network_members["metro"].append(("track", tid))
            body.append(f'<core:cityObjectMember><tran:Railway gml:id="{tid}"><gml:name>metro line 1</gml:name>'
                        + _attr("osm_way_id", int(track.osm_way_id)) + _attr("estimated", f"rail level relief - {METRO_DEPTH:g} m")
                        + "<tran:class>metro track</tran:class><tran:function>metro</tran:function>"
                        f'<tran:lod0Network><gml:GeometricComplex><gml:element><gml:LineString srsName="{SRS}" srsDimension="3">'
                        f"<gml:posList>{_pos(track.centre_3d)}</gml:posList></gml:LineString></gml:element></gml:GeometricComplex></tran:lod0Network>"
                        "</tran:Railway></core:cityObjectMember>")
    counts["metro_tracks"] = 0 if metro is None else len(metro)

    if entrances is not None and len(entrances):
        for entrance in entrances.itertuples(index=False):
            eid = f"metro_entrance_n{entrance.osm_node_id}"
            network_members["metro"].append(("entrance", eid))
            body.append(f'<core:cityObjectMember><frn:CityFurniture gml:id="{eid}"><gml:name>{escape(entrance.name or "metro entrance")}</gml:name>'
                        + _attr("osm_node_id", int(entrance.osm_node_id)) + _attr("station_stop_id", entrance.station_stop_id)
                        + _attr("wheelchair", entrance.wheelchair)
                        + "<frn:class>transport</frn:class><frn:function>metro entrance</frn:function>"
                        + _implicit("frn:lod2ImplicitRepresentation", protos, "proto_metro_entrance", 0.0,
                                    entrance.geometry.x, entrance.geometry.y, entrance.ground_z)
                        + "</frn:CityFurniture></core:cityObjectMember>")
    counts["metro_entrances"] = 0 if entrances is None else len(entrances)

    def group(gid, name, cls, attributes, items):
        refs = "".join(f'<grp:groupMember grp:role="{role}" xlink:href="#{ref}"/>' for role, ref in items)
        return (f'<core:cityObjectMember><grp:CityObjectGroup gml:id="{gid}"><gml:name>{escape(name)}</gml:name>{attributes}'
                f"<grp:class>{cls}</grp:class><grp:function>public transport line</grp:function>{refs}"
                "</grp:CityObjectGroup></core:cityObjectMember>")

    groups = []
    for line in lines.itertuples(index=False):
        items = members.get(line.route_id, [])
        if not items:
            continue
        attributes = (_attr("route_id", line.route_id) + _attr("short_name", line.short_name) + _attr("long_name", line.long_name)
                      + _attr("mode", line.mode) + _attr("colour", f"#{line.color}" if line.color else "")
                      + _attr("agency", line.agency_name) + _attr("trips_day", int(line.trips_day))
                      + _attr("vehicles_in_service", int(vehicles_in_service[line.route_id]) if line.route_id in vehicles_in_service else None)
                      + _attr("source", ATTRIBUTION))
        groups.append(group(f"line_{line.route_id}", f"{line.mode} {line.short_name}", line.mode, attributes, items))
    for kind, items in network_members.items():
        if items:
            groups.append(group(f"network_{kind}", f"{kind} network", kind, _attr("source", "OpenStreetMap contributors (ODbL)"), items))
    counts["line_groups"] = len(groups)

    appearance = ['<app:appearanceMember><app:Appearance gml:id="transit_materials">']
    targets = dict(protos.targets)
    targets["mat_tram_track"] = targets.get("mat_tram_track", []) + bed_ids
    for material, (rgb, transparency) in MATERIALS.items():
        if targets.get(material):
            appearance.append(f'<app:surfaceDataMember><app:X3DMaterial gml:id="{material}"><app:ambientIntensity>0.4</app:ambientIntensity>'
                              f"<app:diffuseColor>{rgb[0]} {rgb[1]} {rgb[2]}</app:diffuseColor><app:specularColor>0 0 0</app:specularColor>"
                              f"<app:transparency>{transparency}</app:transparency>"
                              + "".join(f"<app:target>#{t}</app:target>" for t in targets[material])
                              + "</app:X3DMaterial></app:surfaceDataMember>")
    appearance.append("</app:Appearance></app:appearanceMember>")
    Path(path).write_text(HEADER + f"<gml:name>{escape(model_name)}</gml:name>\n" + "\n".join(body + groups + appearance)
                          + "\n</core:CityModel>\n", encoding="utf-8")
    return counts
