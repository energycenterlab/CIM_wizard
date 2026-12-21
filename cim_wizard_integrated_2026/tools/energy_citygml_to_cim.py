"""Load a CityGML 2.0 + Energy ADE 3.0 file into the CIM integrated DB as one
project-scenario.

The script streams the GML (it can be > 1 GB) and writes one gzip psql
script. Nothing touches the database until that script is run:

    zcat out.sql.gz | ssh eclabuser@130.192.238.11 docker exec -i cim-integrateddb \\
        psql -U cim_wizard_user -d cim_wizard_integrated -q -v ON_ERROR_STOP=1

The script runs in one transaction and replaces an earlier load of the same
scenario, so it can be re-run.

Where the GML ends up
---------------------
cim_vector (what the CIM Wizard backend and web client read)
    cim_wizard_project_scenario   project + scenario row, boundary, centre
    cim_wizard_building           footprint (GroundSurface, 2D, EPSG:4326),
                                  ground z, building_name = gml:id
    cim_wizard_building_properties  height, footprint area, gross volume,
                                  storeys, type, construction year,
                                  tabula_type = construction archetype code
citydb (3DCityDB 4 tables + Energy ADE 3.0 ng2_* tables, the layout that
CitydbMapperCalculator writes, so its CityJSON export works on the result)
    citymodel                     gmlid = scenario_id
    cityobject + building         gmlid = CIM building uuid, height, storeys
    thematic_surface + surface_geometry   every Ground/Roof/Wall surface, 3D
    ng2_thematic_surface          azimuth, inclination, total area,
                                  opening-to-surface ratio, adiabatic flag
    ng2_cityobject                surface -> layered construction
    ng2_library + ng2_layered_construction   construction library, U-values
    ng2_building_partition        thermal zone: heated, cooled, hull flags,
                                  lod2 solid (rebuilt from its boundaries)
    ng2_qualified_attribute       zone footprint area, gross floor area,
                                  gross volume (with their descriptions)
    ng2_them_surf_to_thermal_zone zone boundary surfaces
    ng2_device + ng2_device_operation   heating system (boiler, heat pump)
    cityobject_genericattrib      values without an ADE column: class,
                                  function, year of construction, the
                                  project building_id, a U-value copy on
                                  each surface (read by the CityJSON export)

The thermal boundaries inside each zone (gml:id <surface>_tz) point at the
same polygons as the building's own surfaces, so they are stored once and
linked to the zone. The script checks that their attributes match and
reports any difference.

Ids are deterministic: building uuid = uuid5(cim_wizard/building,
"<source>|<building_id>"), project uuid = uuid5(cim_wizard/project,
<project name>), and a baseline scenario shares the project's uuid (the
convention of the existing projects).

Usage (webgis env):
    python tools/energy_citygml_to_cim.py \\
        --gml ../env_info_modeler/core_logic/torino_residenziale.gml \\
        --core ../env_info_modeler/core_logic/torino_residenziale_core.gml \\
        --project-name "torino express gml" --scenario-name baseline \\
        --out /tmp/torino_express_gml.sql.gz
"""
from __future__ import annotations

import argparse
import csv
import gzip
import re
import shutil
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

from lxml import etree

NS = {
    "core": "http://www.opengis.net/citygml/2.0",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
    "gml": "http://www.opengis.net/gml",
    "nrg3": "http://www.citygml.org/ade/energy/3.0",
    "xlink": "http://www.w3.org/1999/xlink",
}

BUILDING_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "cim_wizard/building")
PROJECT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "cim_wizard/project")

# 3DCityDB 4 object classes (as CitydbMapperCalculator uses them)
OC_BUILDING = 26
OC_SURFACE = {"GroundSurface": 35, "RoofSurface": 33, "WallSurface": 34}

# Energy ADE 3.0 object classes: the ids, names and superclasses registered on
# the Torino 3DCityDB 4.4 (port 65432). Superclasses 3 and 7 are this DB's
# AbstractFeature and AbstractCityObject (65432 uses _Feature 2, _CityObject 3).
ADE_CLASSES = [
    (11005, None, "AbstractQualifiedAttribute", 1, 0),
    (11006, 11005, "QualifiedArea", 0, 0),
    (11008, 11005, "QualifiedVolume", 0, 0),
    (11050, 3, "AbstractLayeredConstruction", 1, 0),
    (11051, 11050, "LayeredConstruction", 0, 0),
    (11080, 7, "AbstractBuildingPartition", 1, 0),
    (11045, 11080, "AbstractThermalZone", 1, 0),
    (11081, 11045, "ThermalZone", 0, 0),
    (11100, 3, "DeviceOperation", 0, 0),
    (11101, 7, "AbstractDevice", 1, 0),
    (11102, 11101, "Boiler", 0, 0),
    (11106, 11101, "HeatPump", 0, 0),
    (11141, 11140, "LayeredConstructionLibrary", 0, 1),
]
OC_QUALIFIED_AREA, OC_QUALIFIED_VOLUME = 11006, 11008
OC_LAYERED_CONSTRUCTION, OC_THERMAL_ZONE = 11051, 11081
OC_DEVICE_OPERATION, OC_LIBRARY = 11100, 11141
OC_DEVICE = {"Boiler": 11102, "HeatPump": 11106}

TYPE_FROM_FUNCTION = {"residential building": "residential"}


def q(name: str) -> str:
    prefix, local = name.split(":")
    return f"{{{NS[prefix]}}}{local}"


def local(el) -> str:
    return etree.QName(el).localname


def text(el, path: str):
    found = el.find(path, NS)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def attr(el, path: str, name: str):
    found = el.find(path, NS)
    return None if found is None else found.get(name)


def number(el, path: str):
    value = text(el, path)
    return None if value is None else float(value)


def boolean(el, path: str):
    value = text(el, path)
    if value is None:
        return None
    return value.lower() in ("true", "1")


def ring_wkt(pos_list: str) -> str:
    tokens = pos_list.split()
    if len(tokens) % 3:
        raise ValueError("posList is not 3D")
    return "(" + ",".join(" ".join(tokens[i:i + 3]) for i in range(0, len(tokens), 3)) + ")"


def polygon_wkt(polygon) -> str:
    rings = [polygon.find("gml:exterior/gml:LinearRing/gml:posList", NS)]
    rings += polygon.findall("gml:interior/gml:LinearRing/gml:posList", NS)
    return "POLYGON Z (" + ",".join(ring_wkt(r.text) for r in rings) + ")"


def building_number(gml_id: str) -> int:
    match = re.fullmatch(r"b_(\d+)", gml_id or "")
    if not match:
        raise ValueError(f"building gml:id {gml_id!r} is not b_<integer>")
    return int(match.group(1))


class CopyWriter:
    """One COPY ... FROM STDIN block, written to its own gzip member."""

    def __init__(self, folder: Path, order: int, table: str, columns: list[str]):
        self.path = folder / f"{order:02d}_{table}.sql.gz"
        self.handle = gzip.open(self.path, "wt", encoding="utf-8", newline="")
        self.handle.write(f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv);\n")
        self.writer = csv.writer(self.handle, lineterminator="\n")
        self.rows = 0

    def write(self, row) -> None:
        self.writer.writerow(row)
        self.rows += 1

    def close(self) -> None:
        self.handle.write("\\.\n")
        self.handle.close()


STAGE_TABLES = {
    "st_library": ["gml_id", "name", "source"],
    "st_construction": ["gml_id", "name", "u_value", "u_value_uom", "library_gml"],
    "st_building": ["gml_id", "building_number", "bid", "name", "class", "class_cs",
                    "function", "function_cs", "height", "height_uom", "storeys",
                    "year", "in_core"],
    "st_surface": ["gml_id", "building_gml", "kind", "ms_gml_id", "construction",
                   "azimuth", "azimuth_uom", "inclination", "inclination_uom",
                   "adiabatic", "open_ratio", "open_ratio_uom", "area", "area_uom"],
    "st_polygon": ["surface_gml", "idx", "gml_id", "wkt"],
    "st_zone": ["gml_id", "building_gml", "name", "solid_gml_id", "heated", "cooled",
                "lod2_hull", "lod3_hull"],
    "st_zone_qattr": ["zone_gml", "kind", "type", "type_cs", "value", "uom", "description"],
    "st_zone_boundary": ["zone_gml", "surface_gml"],
    "st_device": ["gml_id", "building_gml", "kind", "name", "name_cs", "has_condensation",
                  "heat_source", "op_gml_id", "op_type", "op_type_cs"],
}

STAGE_DDL = """
CREATE TEMP TABLE st_library (gml_id text PRIMARY KEY, name text, source text) ON COMMIT DROP;
CREATE TEMP TABLE st_construction (gml_id text PRIMARY KEY, name text, u_value double precision,
    u_value_uom text, library_gml text) ON COMMIT DROP;
CREATE TEMP TABLE st_building (gml_id text PRIMARY KEY, building_number bigint, bid uuid,
    name text, class text, class_cs text, function text, function_cs text,
    height double precision, height_uom text, storeys integer, year integer,
    in_core boolean) ON COMMIT DROP;
CREATE TEMP TABLE st_surface (gml_id text PRIMARY KEY, building_gml text, kind text,
    ms_gml_id text, construction text, azimuth double precision, azimuth_uom text,
    inclination double precision, inclination_uom text, adiabatic boolean,
    open_ratio double precision, open_ratio_uom text, area double precision,
    area_uom text) ON COMMIT DROP;
CREATE TEMP TABLE st_polygon (surface_gml text, idx integer, gml_id text, wkt text) ON COMMIT DROP;
CREATE TEMP TABLE st_zone (gml_id text PRIMARY KEY, building_gml text, name text,
    solid_gml_id text, heated boolean, cooled boolean, lod2_hull boolean,
    lod3_hull boolean) ON COMMIT DROP;
CREATE TEMP TABLE st_zone_qattr (zone_gml text, kind text, type text, type_cs text,
    value double precision, uom text, description text) ON COMMIT DROP;
CREATE TEMP TABLE st_zone_boundary (zone_gml text, surface_gml text) ON COMMIT DROP;
CREATE TEMP TABLE st_device (gml_id text PRIMARY KEY, building_gml text, kind text,
    name text, name_cs text, has_condensation boolean, heat_source text,
    op_gml_id text, op_type text, op_type_cs text) ON COMMIT DROP;
"""


class Loader:
    def __init__(self, args, folder: Path):
        self.args = args
        self.out = {
            name: CopyWriter(folder, 10 + i, name, cols)
            for i, (name, cols) in enumerate(STAGE_TABLES.items())
        }
        self.core = {}
        self.unhandled = Counter()
        self.boundary_mismatch = Counter()
        self.ground_polygons = Counter()
        self.core_seen = set()
        self.core_diff = Counter()
        self.core_error = None

    # ---- library ----

    def library(self, lib) -> None:
        gid = lib.get(q("gml:id"))
        self.out["st_library"].write([gid, text(lib, "gml:name"), text(lib, "nrg3:source")])
        for child in lib:
            if child.tag not in (q("gml:name"), q("nrg3:source"), q("nrg3:libraryMember")):
                self.unhandled[f"library/{local(child)}"] += 1
        for lc in lib.findall("nrg3:libraryMember/nrg3:LayeredConstruction", NS):
            self.out["st_construction"].write([
                lc.get(q("gml:id")), text(lc, "gml:name"), number(lc, "nrg3:uValue"),
                attr(lc, "nrg3:uValue", "uom"), gid,
            ])
            for child in lc:
                if child.tag not in (q("gml:name"), q("nrg3:uValue")):
                    self.unhandled[f"LayeredConstruction/{local(child)}"] += 1

    # ---- building ----

    def surface(self, surf, building_gml: str):
        gid = surf.get(q("gml:id"))
        lc = surf.find("nrg3:layeredConstruction", NS)
        construction = lc.get(q("xlink:href")).lstrip("#") if lc is not None else None
        ms = surf.find("bldg:lod2MultiSurface/gml:MultiSurface", NS)
        values = (
            construction,
            number(surf, "nrg3:bdgBdrySurfAzimuth"),
            number(surf, "nrg3:bdgBdrySurfInclination"),
            boolean(surf, "nrg3:bdgBdrySurfIsAdiabatic"),
            number(surf, "nrg3:bdgBdrySurfOpeningToSurfaceRatio"),
            number(surf, "nrg3:bdgBdrySurfTotalSurfaceArea"),
        )
        return gid, ms, values

    def building(self, b) -> None:
        gid = b.get(q("gml:id"))
        num = building_number(gid)
        bid = uuid.uuid5(BUILDING_NAMESPACE, f"{self.args.source}|{num}")
        known = {q(t) for t in ("gml:name", "bldg:class", "bldg:function",
                                "bldg:measuredHeight", "bldg:storeysAboveGround",
                                "bldg:yearOfConstruction", "bldg:boundedBy",
                                "nrg3:device", "nrg3:thermalZone")}
        for child in b:
            if child.tag not in known:
                self.unhandled[f"Building/{local(child)}"] += 1

        storeys = text(b, "bldg:storeysAboveGround")
        year = text(b, "bldg:yearOfConstruction")
        record = [
            gid, num, str(bid), text(b, "gml:name"),
            text(b, "bldg:class"), attr(b, "bldg:class", "codeSpace"),
            text(b, "bldg:function"), attr(b, "bldg:function", "codeSpace"),
            number(b, "bldg:measuredHeight"), attr(b, "bldg:measuredHeight", "uom"),
            None if storeys is None else int(float(storeys)),
            None if year is None else int(year[:4]),
            gid in self.core,
        ]
        self.out["st_building"].write(record)
        if gid in self.core:
            self.compare_core(gid, b, record)

        own = {}
        for surf in b.findall("bldg:boundedBy/*", NS):
            kind = local(surf)
            if kind not in OC_SURFACE:
                self.unhandled[f"boundedBy/{kind}"] += 1
                continue
            sid, ms, values = self.surface(surf, gid)
            own[sid] = values
            uoms = {
                "azimuth": attr(surf, "nrg3:bdgBdrySurfAzimuth", "uom"),
                "inclination": attr(surf, "nrg3:bdgBdrySurfInclination", "uom"),
                "ratio": attr(surf, "nrg3:bdgBdrySurfOpeningToSurfaceRatio", "uom"),
                "area": attr(surf, "nrg3:bdgBdrySurfTotalSurfaceArea", "uom"),
            }
            construction, azimuth, inclination, adiabatic, ratio, area = values
            self.out["st_surface"].write([
                sid, gid, kind, None if ms is None else ms.get(q("gml:id")), construction,
                azimuth, uoms["azimuth"], inclination, uoms["inclination"], adiabatic,
                ratio, uoms["ratio"], area, uoms["area"],
            ])
            polygons = surf.findall("bldg:lod2MultiSurface//gml:Polygon", NS)
            if kind == "GroundSurface":
                self.ground_polygons[len(polygons)] += 1
            for i, poly in enumerate(polygons):
                self.out["st_polygon"].write([sid, i, poly.get(q("gml:id")), polygon_wkt(poly)])
            for child in surf:
                if child.tag not in (q("nrg3:layeredConstruction"), q("bldg:lod2MultiSurface"),
                                     q("nrg3:bdgBdrySurfAzimuth"), q("nrg3:bdgBdrySurfInclination"),
                                     q("nrg3:bdgBdrySurfIsAdiabatic"),
                                     q("nrg3:bdgBdrySurfOpeningToSurfaceRatio"),
                                     q("nrg3:bdgBdrySurfTotalSurfaceArea")):
                    self.unhandled[f"{kind}/{local(child)}"] += 1

        for zone in b.findall("nrg3:thermalZone/nrg3:ThermalZone", NS):
            self.zone(zone, gid, own)
        for device in b.findall("nrg3:device/*", NS):
            self.device(device, gid)

    def zone(self, zone, building_gml: str, own: dict) -> None:
        zid = zone.get(q("gml:id"))
        solid = zone.find("nrg3:lod2Solid/gml:Solid", NS)
        self.out["st_zone"].write([
            zid, building_gml, text(zone, "gml:name"),
            None if solid is None else solid.get(q("gml:id")),
            boolean(zone, "nrg3:isHeated"), boolean(zone, "nrg3:isCooled"),
            boolean(zone, "nrg3:coincidesWithLod2Hull"),
            boolean(zone, "nrg3:coincidesWithLod3Hull"),
        ])
        for kind, path in (("area", "nrg3:area/nrg3:QualifiedArea"),
                           ("volume", "nrg3:volume/nrg3:QualifiedVolume")):
            for qa in zone.findall(path, NS):
                self.out["st_zone_qattr"].write([
                    zid, kind, text(qa, "nrg3:type"), attr(qa, "nrg3:type", "codeSpace"),
                    number(qa, "nrg3:value"), attr(qa, "nrg3:value", "uom"),
                    text(qa, "nrg3:description"),
                ])
        for boundary in zone.findall("nrg3:thermalBoundary/*", NS):
            tz_id = boundary.get(q("gml:id")) or ""
            surface_id = tz_id[:-3] if tz_id.endswith("_tz") else tz_id
            if surface_id not in own:
                self.boundary_mismatch["boundary without building surface"] += 1
                continue
            _, _, values = self.surface(boundary, building_gml)
            if values != own[surface_id]:
                self.boundary_mismatch["boundary attributes differ"] += 1
            self.out["st_zone_boundary"].write([zid, surface_id])
        known = {q(t) for t in ("gml:name", "nrg3:area", "nrg3:volume", "nrg3:lod2Solid",
                                "nrg3:isCooled", "nrg3:isHeated", "nrg3:coincidesWithLod2Hull",
                                "nrg3:coincidesWithLod3Hull", "nrg3:thermalBoundary")}
        for child in zone:
            if child.tag not in known:
                self.unhandled[f"ThermalZone/{local(child)}"] += 1

    def device(self, device, building_gml: str) -> None:
        kind = local(device)
        if kind not in OC_DEVICE:
            self.unhandled[f"device/{kind}"] += 1
            return
        op = device.find("nrg3:deviceOperation/nrg3:DeviceOperation", NS)
        self.out["st_device"].write([
            device.get(q("gml:id")), building_gml, kind, text(device, "gml:name"),
            attr(device, "gml:name", "codeSpace"), boolean(device, "nrg3:hasCondensation"),
            text(device, "nrg3:heatSource"),
            None if op is None else op.get(q("gml:id")),
            None if op is None else text(op, "nrg3:type"),
            None if op is None else attr(op, "nrg3:type", "codeSpace"),
        ])
        for child in device:
            if child.tag not in (q("gml:name"), q("nrg3:deviceOperation"),
                                 q("nrg3:hasCondensation"), q("nrg3:heatSource")):
                self.unhandled[f"{kind}/{local(child)}"] += 1

    # ---- core file ----

    def read_core(self, path: Path) -> None:
        """Index the core file (plain CityGML) to compare it with the main file."""
        try:
            self._read_core(path)
        except etree.XMLSyntaxError as exc:
            # The core export can be cut off before </core:CityModel>.
            self.core_error = str(exc)

    def _read_core(self, path: Path) -> None:
        for _, b in etree.iterparse(str(path), events=("end",), tag=q("bldg:Building"),
                                    huge_tree=True):
            gid = b.get(q("gml:id"))
            ground = b.find("bldg:boundedBy/bldg:GroundSurface//gml:posList", NS)
            self.core[gid] = (
                text(b, "gml:name"), text(b, "bldg:class"), text(b, "bldg:function"),
                number(b, "bldg:measuredHeight"), text(b, "bldg:storeysAboveGround"),
                text(b, "bldg:yearOfConstruction"),
                None if ground is None else " ".join(ground.text.split()),
                len(b.findall("bldg:boundedBy/*", NS)),
            )
            b.clear()
            parent = b.getparent()
            if parent is not None:
                while parent.getprevious() is not None:
                    del parent.getparent()[0]

    def compare_core(self, gid: str, b, record) -> None:
        ground = b.find("bldg:boundedBy/bldg:GroundSurface//gml:posList", NS)
        mine = (
            text(b, "gml:name"), text(b, "bldg:class"), text(b, "bldg:function"),
            number(b, "bldg:measuredHeight"), text(b, "bldg:storeysAboveGround"),
            text(b, "bldg:yearOfConstruction"),
            None if ground is None else " ".join(ground.text.split()),
            len(b.findall("bldg:boundedBy/*", NS)),
        )
        labels = ("name", "class", "function", "height", "storeys", "year",
                  "footprint", "surface count")
        for label, a, c in zip(labels, mine, self.core[gid]):
            if a != c:
                self.core_diff[label] += 1
        self.core_seen.add(gid)

    # ---- main pass ----

    def run(self) -> int:
        count = 0
        started = time.time()
        tags = (q("bldg:Building"), q("nrg3:LayeredConstructionLibrary"))
        for _, el in etree.iterparse(str(self.args.gml), events=("end",), tag=tags,
                                     huge_tree=True):
            if el.tag == q("nrg3:LayeredConstructionLibrary"):
                self.library(el)
            else:
                self.building(el)
                count += 1
                if count % 5000 == 0:
                    print(f"  {count} buildings, {time.time() - started:.0f} s", flush=True)
            el.clear()
            member = el.getparent()
            if member is not None:
                while member.getprevious() is not None:
                    del member.getparent()[0]
        for writer in self.out.values():
            writer.close()
        return count


def header_sql(args, project_id: str, scenario_id: str) -> str:
    classes = ",\n    ".join(
        f"({i}, {'NULL' if s is None else s}, '{n}', {a}, {t}, 1, 11000)"
        for i, s, n, a, t in ADE_CLASSES
    )
    return f"""\\set ON_ERROR_STOP on
\\set project_id '{project_id}'
\\set scenario_id '{scenario_id}'
-- {args.gml.name} -> CIM integrated DB, project "{args.project_name}", scenario "{args.scenario_name}"
BEGIN;
SET LOCAL client_min_messages = warning;

-- Energy ADE 3.0 classes this load uses (ids as on the Torino 3DCityDB 4.4)
INSERT INTO citydb.objectclass
    (id, superclass_id, classname, is_abstract, is_toplevel, ade_id, namespace_id)
VALUES
    {classes}
ON CONFLICT (id) DO NOTHING;
{STAGE_DDL}
"""


def body_sql(args) -> str:
    p = {
        "pname": args.project_name.replace("'", "''"),
        "sname": args.scenario_name.replace("'", "''"),
        "src": args.geometry_source,
        "file": args.gml.name.replace("'", "''"),
    }
    return f"""
-- ======================================================================
-- Ids
-- ======================================================================
CREATE INDEX ON st_surface (building_gml);
CREATE INDEX ON st_polygon (surface_gml);
CREATE INDEX ON st_zone_boundary (zone_gml);
ALTER TABLE st_building ADD COLUMN co_id bigint, ADD COLUMN archetype text;
ALTER TABLE st_surface  ADD COLUMN co_id bigint, ADD COLUMN sg_root bigint;
ALTER TABLE st_polygon  ADD COLUMN sg_id bigint;
ALTER TABLE st_zone     ADD COLUMN co_id bigint, ADD COLUMN sg_solid bigint;
ALTER TABLE st_device   ADD COLUMN co_id bigint, ADD COLUMN op_co_id bigint;
ALTER TABLE st_library  ADD COLUMN co_id bigint;
ALTER TABLE st_construction ADD COLUMN co_id bigint;
UPDATE st_building SET co_id = nextval('citydb.cityobject_seq');
UPDATE st_surface  SET co_id = nextval('citydb.cityobject_seq'),
                       sg_root = nextval('citydb.surface_geometry_seq');
UPDATE st_polygon  SET sg_id = nextval('citydb.surface_geometry_seq');
UPDATE st_zone     SET co_id = nextval('citydb.cityobject_seq'),
                       sg_solid = nextval('citydb.surface_geometry_seq');
UPDATE st_device   SET co_id = nextval('citydb.cityobject_seq'),
                       op_co_id = CASE WHEN op_gml_id IS NOT NULL
                                       THEN nextval('citydb.cityobject_seq') END;
UPDATE st_library  SET co_id = nextval('citydb.cityobject_seq');
UPDATE st_construction SET co_id = nextval('citydb.cityobject_seq');

-- Construction archetype per building (MFH_05_wall -> MFH_05), only when
-- every surface of the building names the same one.
UPDATE st_building b SET archetype = a.archetype
FROM (
    SELECT building_gml, min(regexp_replace(construction, '_(wall|roof|floor)$', '')) AS archetype
    FROM st_surface
    WHERE construction IS NOT NULL
    GROUP BY building_gml
    HAVING count(DISTINCT regexp_replace(construction, '_(wall|roof|floor)$', '')) = 1
) a
WHERE a.building_gml = b.gml_id;

-- Geometry: footprint (2D) from the ground polygon, surfaces in 4326
CREATE TEMP TABLE st_geom ON COMMIT DROP AS
SELECT p.surface_gml, p.idx, p.sg_id, p.gml_id,
       ST_Transform(ST_GeomFromText(p.wkt, 32632), 4326) AS geom
FROM st_polygon p;
CREATE INDEX ON st_geom (surface_gml);

CREATE TEMP TABLE st_fp ON COMMIT DROP AS
SELECT s.building_gml,
       ST_Force2D(CASE WHEN count(*) = 1 THEN ST_GeometryN(ST_Collect(g.geom), 1)
                       ELSE ST_Collect(g.geom) END) AS fp_raw
FROM st_surface s JOIN st_geom g ON g.surface_gml = s.gml_id
WHERE s.kind = 'GroundSurface'
GROUP BY s.building_gml;
ALTER TABLE st_fp ADD COLUMN fp geometry;
UPDATE st_fp SET fp = CASE WHEN ST_IsValid(fp_raw) THEN fp_raw
                           ELSE ST_CollectionExtract(ST_MakeValid(fp_raw), 3) END;
CREATE UNIQUE INDEX ON st_fp (building_gml);

-- ======================================================================
-- Remove an earlier load of this scenario
-- ======================================================================
CREATE TEMP TABLE old_co (id bigint PRIMARY KEY) ON COMMIT DROP;
INSERT INTO old_co
WITH cm AS (SELECT id FROM citydb.citymodel WHERE gmlid = :'scenario_id'),
top AS (SELECT m.cityobject_id AS id FROM citydb.cityobject_member m JOIN cm ON m.citymodel_id = cm.id),
bld AS (SELECT b.id FROM citydb.building b JOIN top USING (id)),
x AS (
    SELECT id FROM top
    UNION SELECT t.id FROM citydb.thematic_surface t JOIN bld ON t.building_id = bld.id
    UNION SELECT p.id FROM citydb.ng2_building_partition p JOIN bld ON p.building_id = bld.id
    UNION SELECT d.id FROM citydb.ng2_device d JOIN bld ON d.cityobject_id = bld.id
    UNION SELECT o.id FROM citydb.ng2_device_operation o
          JOIN citydb.ng2_device d ON o.device_id = d.id JOIN bld ON d.cityobject_id = bld.id
    UNION SELECT l.id FROM citydb.ng2_layered_construction l JOIN top ON l.library_id = top.id
)
SELECT DISTINCT id FROM x;
ANALYZE old_co;

DELETE FROM citydb.ng2_them_surf_to_thermal_zone
 WHERE thematic_surface_id IN (SELECT id FROM old_co) OR thermal_zone_id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_qualified_attribute
 WHERE building_partition_id IN (SELECT id FROM old_co) OR building_id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_device_operation WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_device WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_thematic_surface WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_building_partition WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_cityobject WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_building WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_layered_construction WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.ng2_library WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.cityobject_genericattrib WHERE cityobject_id IN (SELECT id FROM old_co);
DELETE FROM citydb.thematic_surface WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.building WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.surface_geometry WHERE cityobject_id IN (SELECT id FROM old_co);
DELETE FROM citydb.cityobject_member WHERE cityobject_id IN (SELECT id FROM old_co);
DELETE FROM citydb.cityobject WHERE id IN (SELECT id FROM old_co);
DELETE FROM citydb.citymodel WHERE gmlid = :'scenario_id';
DELETE FROM cim_vector.cim_wizard_building_properties WHERE scenario_id = :'scenario_id';

-- ======================================================================
-- cim_vector
-- ======================================================================
INSERT INTO cim_vector.cim_wizard_project_scenario
    (scenario_id, project_id, project_name, scenario_name, project_boundary,
     project_center, project_zoom, project_crs)
SELECT :'scenario_id', :'project_id', '{p["pname"]}', '{p["sname"]}',
       ST_ConvexHull(ST_Collect(fp)), ST_Centroid(ST_ConvexHull(ST_Collect(fp))), 12, 4326
FROM st_fp
ON CONFLICT (scenario_id) DO UPDATE SET
    project_id = EXCLUDED.project_id,
    project_name = EXCLUDED.project_name,
    scenario_name = EXCLUDED.scenario_name,
    project_boundary = EXCLUDED.project_boundary,
    project_center = EXCLUDED.project_center,
    pv_assigned = FALSE,
    updated_at = now();

INSERT INTO cim_vector.cim_wizard_building
    (building_id, lod, building_geometry, building_geometry_source, z_value, building_name)
SELECT DISTINCT ON (b.bid) b.bid, 0, fp.fp, '{p["src"]}', ST_ZMin(g.geom), b.gml_id
FROM st_building b
JOIN st_fp fp ON fp.building_gml = b.gml_id
JOIN st_surface s ON s.building_gml = b.gml_id AND s.kind = 'GroundSurface'
JOIN st_geom g ON g.surface_gml = s.gml_id AND g.idx = 0
ORDER BY b.bid, ST_ZMin(g.geom)
ON CONFLICT (building_id) DO UPDATE SET
    building_geometry = EXCLUDED.building_geometry,
    building_geometry_source = EXCLUDED.building_geometry_source,
    z_value = EXCLUDED.z_value,
    building_name = EXCLUDED.building_name,
    updated_at = now();

INSERT INTO cim_vector.cim_wizard_building_properties
    (scenario_id, building_id, project_id, lod, height, area, volume,
     number_of_floors, type, const_year, tabula_type)
SELECT :'scenario_id', b.bid, :'project_id', 0, b.height,
       COALESCE(fa.value, ST_Area(ST_Transform(fp.fp, 32632))), gv.value,
       b.storeys,
       CASE WHEN b.function = 'residential building' THEN 'residential' ELSE b.function END,
       b.year, b.archetype
FROM st_building b
JOIN st_fp fp ON fp.building_gml = b.gml_id
LEFT JOIN st_zone z ON z.building_gml = b.gml_id
LEFT JOIN st_zone_qattr fa ON fa.zone_gml = z.gml_id AND fa.type = 'footprintArea'
LEFT JOIN st_zone_qattr gv ON gv.zone_gml = z.gml_id AND gv.type = 'grossVolume';

-- ======================================================================
-- citydb: city model, construction library
-- ======================================================================
CREATE TEMP TABLE st_cm ON COMMIT DROP AS SELECT nextval('citydb.citymodel_seq') AS id;
INSERT INTO citydb.citymodel (id, gmlid, name, description, envelope, lineage)
SELECT c.id, :'scenario_id', '{p["pname"]} / {p["sname"]}',
       'CIM project ' || :'project_id' || '; loaded from {p["file"]}',
       (SELECT ST_Envelope(ST_Collect(fp)) FROM st_fp), '{p["file"]}'
FROM st_cm c;

INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, name, lineage)
SELECT co_id, {OC_LIBRARY}, gml_id, '{p["src"]}', name, '{p["file"]}' FROM st_library;
INSERT INTO citydb.ng2_library (id, objectclass_id, source)
SELECT co_id, {OC_LIBRARY}, source FROM st_library;
INSERT INTO citydb.cityobject_member (citymodel_id, cityobject_id)
SELECT (SELECT id FROM st_cm), co_id FROM st_library;

INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, name, lineage)
SELECT co_id, {OC_LAYERED_CONSTRUCTION}, gml_id, '{p["src"]}', name, '{p["file"]}' FROM st_construction;
INSERT INTO citydb.ng2_layered_construction (id, objectclass_id, u_value, u_value_uom, library_id)
SELECT c.co_id, {OC_LAYERED_CONSTRUCTION}, c.u_value, c.u_value_uom, l.co_id
FROM st_construction c LEFT JOIN st_library l ON l.gml_id = c.library_gml;

-- ======================================================================
-- citydb: buildings
-- ======================================================================
INSERT INTO citydb.cityobject
    (id, objectclass_id, gmlid, name, description, envelope, lineage)
SELECT b.co_id, {OC_BUILDING}, b.bid::text, b.gml_id, b.name, ST_Envelope(fp.fp), '{p["file"]}'
FROM st_building b LEFT JOIN st_fp fp ON fp.building_gml = b.gml_id;
INSERT INTO citydb.building
    (id, objectclass_id, measured_height, measured_height_unit, storeys_above_ground)
SELECT co_id, {OC_BUILDING}, height, height_uom, storeys FROM st_building;
INSERT INTO citydb.cityobject_member (citymodel_id, cityobject_id)
SELECT (SELECT id FROM st_cm), co_id FROM st_building;
INSERT INTO citydb.ng2_building (id, type)
SELECT co_id, CASE WHEN function = 'residential building' THEN 'residential' ELSE function END
FROM st_building;
INSERT INTO citydb.ng2_cityobject (id) SELECT co_id FROM st_building;

-- ======================================================================
-- citydb: boundary surfaces (geometry, Energy ADE physics, construction)
-- ======================================================================
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, name, lineage)
SELECT co_id, CASE kind WHEN 'GroundSurface' THEN 35 WHEN 'RoofSurface' THEN 33 ELSE 34 END,
       gml_id, '{p["src"]}', kind, '{p["file"]}'
FROM st_surface;
INSERT INTO citydb.surface_geometry
    (id, gmlid, gmlid_codespace, parent_id, root_id, is_solid, is_composite,
     is_triangulated, is_xlink, is_reverse, cityobject_id)
SELECT sg_root, ms_gml_id, '{p["src"]}', NULL, sg_root, 0, 0, 0, 0, 0, co_id FROM st_surface;
INSERT INTO citydb.surface_geometry
    (id, gmlid, gmlid_codespace, parent_id, root_id, is_solid, is_composite,
     is_triangulated, is_xlink, is_reverse, geometry, cityobject_id)
SELECT g.sg_id, g.gml_id, '{p["src"]}', s.sg_root, s.sg_root, 0, 0, 0, 0, 0, g.geom, s.co_id
FROM st_geom g JOIN st_surface s ON s.gml_id = g.surface_gml;
INSERT INTO citydb.thematic_surface (id, objectclass_id, building_id, lod2_multi_surface_id)
SELECT s.co_id, CASE s.kind WHEN 'GroundSurface' THEN 35 WHEN 'RoofSurface' THEN 33 ELSE 34 END,
       b.co_id, s.sg_root
FROM st_surface s JOIN st_building b ON b.gml_id = s.building_gml;
INSERT INTO citydb.ng2_thematic_surface
    (id, total_surf_area, total_surf_area_uom, open_to_surf_ratio, open_to_surf_ratio_uom,
     azimuth, azimuth_uom, inclination, inclination_uom, is_adiabatic)
SELECT co_id, area, area_uom, open_ratio, open_ratio_uom, azimuth, azimuth_uom,
       inclination, inclination_uom,
       CASE WHEN adiabatic THEN 1 WHEN NOT adiabatic THEN 0 END
FROM st_surface;
INSERT INTO citydb.ng2_cityobject (id, layered_construction_id)
SELECT s.co_id, c.co_id FROM st_surface s LEFT JOIN st_construction c ON c.gml_id = s.construction;

-- ======================================================================
-- citydb: thermal zones
-- ======================================================================
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, name, lineage)
SELECT co_id, {OC_THERMAL_ZONE}, gml_id, '{p["src"]}', name, '{p["file"]}' FROM st_zone;
INSERT INTO citydb.cityobject_member (citymodel_id, cityobject_id)
SELECT (SELECT id FROM st_cm), co_id FROM st_zone;

-- The zone solid is the building's own boundary polygons; stored once as a
-- POLYHEDRALSURFACE on the solid's root row, not as copied child rows.
INSERT INTO citydb.surface_geometry
    (id, gmlid, gmlid_codespace, root_id, is_solid, is_composite, is_triangulated,
     is_xlink, is_reverse, solid_geometry, cityobject_id)
SELECT z.sg_solid, z.solid_gml_id, '{p["src"]}', z.sg_solid, 1, 0, 0, 0, 0,
       ST_GeomFromEWKT(replace(ST_AsEWKT(ST_Collect(g.geom ORDER BY g.surface_gml, g.idx)),
                               'MULTIPOLYGON', 'POLYHEDRALSURFACE')),
       z.co_id
FROM st_zone z
JOIN st_zone_boundary zb ON zb.zone_gml = z.gml_id
JOIN st_geom g ON g.surface_gml = zb.surface_gml
GROUP BY z.sg_solid, z.solid_gml_id, z.co_id;

INSERT INTO citydb.ng2_building_partition
    (id, objectclass_id, is_heated, is_cooled, coincides_with_lod2_hull,
     coincides_with_lod3_hull, building_id, lod2_solid_id)
SELECT z.co_id, {OC_THERMAL_ZONE},
       CASE WHEN z.heated THEN 1 WHEN NOT z.heated THEN 0 END,
       CASE WHEN z.cooled THEN 1 WHEN NOT z.cooled THEN 0 END,
       CASE WHEN z.lod2_hull THEN 1 WHEN NOT z.lod2_hull THEN 0 END,
       CASE WHEN z.lod3_hull THEN 1 WHEN NOT z.lod3_hull THEN 0 END,
       b.co_id, sg.id
FROM st_zone z
JOIN st_building b ON b.gml_id = z.building_gml
LEFT JOIN citydb.surface_geometry sg ON sg.id = z.sg_solid;

INSERT INTO citydb.ng2_qualified_attribute
    (objectclass_id, type, type_codespace, value, value_uom, description, building_partition_id)
SELECT CASE q.kind WHEN 'area' THEN {OC_QUALIFIED_AREA} ELSE {OC_QUALIFIED_VOLUME} END,
       q.type, q.type_cs, q.value, q.uom, q.description, z.co_id
FROM st_zone_qattr q JOIN st_zone z ON z.gml_id = q.zone_gml;

INSERT INTO citydb.ng2_them_surf_to_thermal_zone (thematic_surface_id, thermal_zone_id)
SELECT DISTINCT s.co_id, z.co_id
FROM st_zone_boundary zb
JOIN st_zone z ON z.gml_id = zb.zone_gml
JOIN st_surface s ON s.gml_id = zb.surface_gml;

-- ======================================================================
-- citydb: heating systems
-- ======================================================================
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, name, name_codespace, lineage)
SELECT co_id, CASE kind WHEN 'Boiler' THEN {OC_DEVICE["Boiler"]} ELSE {OC_DEVICE["HeatPump"]} END,
       gml_id, '{p["src"]}', name, name_cs, '{p["file"]}'
FROM st_device;
INSERT INTO citydb.ng2_device (id, objectclass_id, has_condensation, heat_source, cityobject_id)
SELECT d.co_id, CASE d.kind WHEN 'Boiler' THEN {OC_DEVICE["Boiler"]} ELSE {OC_DEVICE["HeatPump"]} END,
       CASE WHEN d.has_condensation THEN 1 WHEN NOT d.has_condensation THEN 0 END,
       d.heat_source, b.co_id
FROM st_device d JOIN st_building b ON b.gml_id = d.building_gml;
INSERT INTO citydb.cityobject (id, objectclass_id, gmlid, gmlid_codespace, lineage)
SELECT op_co_id, {OC_DEVICE_OPERATION}, op_gml_id, '{p["src"]}', '{p["file"]}'
FROM st_device WHERE op_co_id IS NOT NULL;
INSERT INTO citydb.ng2_device_operation (id, type, type_codespace, device_id)
SELECT op_co_id, op_type, op_type_cs, co_id FROM st_device WHERE op_co_id IS NOT NULL;

-- ======================================================================
-- citydb: generic attributes (values without an ADE column). The names
-- thermalZone_*, volume, floorArea, tabulaArchetype and u_value_w_m2k are
-- the ones CitydbMapperCalculator writes and its CityJSON export reads.
-- ======================================================================
INSERT INTO citydb.cityobject_genericattrib
    (id, attrname, datatype, strval, intval, realval, unit, cityobject_id)
SELECT nextval('citydb.cityobject_genericattrib_seq'), a.attrname, a.datatype,
       a.strval, a.intval, a.realval, a.unit, a.co_id
FROM (
    SELECT co_id, 'class' AS attrname, 1 AS datatype, class AS strval,
           NULL::integer AS intval, NULL::double precision AS realval, NULL::text AS unit
    FROM st_building WHERE class IS NOT NULL
    UNION ALL SELECT co_id, 'function', 1, function, NULL, NULL, NULL
    FROM st_building WHERE function IS NOT NULL
    UNION ALL SELECT co_id, 'yearOfConstruction', 2, NULL, year, NULL, NULL
    FROM st_building WHERE year IS NOT NULL
    UNION ALL SELECT co_id, 'sourceBuildingId', 2, NULL, building_number::integer, NULL, NULL
    FROM st_building
    UNION ALL SELECT co_id, 'tabulaArchetype', 1, archetype, NULL, NULL, NULL
    FROM st_building WHERE archetype IS NOT NULL
    UNION ALL SELECT co_id, 'inCoreFile', 1, in_core::text, NULL, NULL, NULL
    FROM st_building
    UNION ALL SELECT co_id, 'thermalZone_numberOfFloors', 3, NULL, NULL, storeys, NULL
    FROM st_building WHERE storeys IS NOT NULL
    UNION ALL SELECT b.co_id, 'thermalZone_volume_m3', 3, NULL, NULL, q.value, 'm3'
    FROM st_building b JOIN st_zone z ON z.building_gml = b.gml_id
    JOIN st_zone_qattr q ON q.zone_gml = z.gml_id AND q.type = 'grossVolume'
    UNION ALL SELECT b.co_id, 'thermalZone_floorArea_m2', 3, NULL, NULL, q.value, 'm2'
    FROM st_building b JOIN st_zone z ON z.building_gml = b.gml_id
    JOIN st_zone_qattr q ON q.zone_gml = z.gml_id AND q.type = 'grossFloorArea'
    UNION ALL SELECT z.co_id, 'volume', 3, NULL, NULL, q.value, 'm3'
    FROM st_zone z JOIN st_zone_qattr q ON q.zone_gml = z.gml_id AND q.type = 'grossVolume'
    UNION ALL SELECT z.co_id, 'floorArea', 3, NULL, NULL, q.value, 'm2'
    FROM st_zone z JOIN st_zone_qattr q ON q.zone_gml = z.gml_id AND q.type = 'grossFloorArea'
    UNION ALL SELECT z.co_id, 'tabulaArchetype', 1, b.archetype, NULL, NULL, NULL
    FROM st_zone z JOIN st_building b ON b.gml_id = z.building_gml WHERE b.archetype IS NOT NULL
    UNION ALL SELECT s.co_id, 'u_value_w_m2k', 3, NULL, NULL, c.u_value, 'W/m2K'
    FROM st_surface s JOIN st_construction c ON c.gml_id = s.construction
    WHERE c.u_value IS NOT NULL
) a;

COMMIT;

ANALYZE cim_vector.cim_wizard_building;
ANALYZE cim_vector.cim_wizard_building_properties;

SELECT 'cim_vector buildings' AS what, count(*) AS n
FROM cim_vector.cim_wizard_building_properties WHERE scenario_id = :'scenario_id'
UNION ALL
SELECT 'citydb members', count(*)
FROM citydb.cityobject_member m JOIN citydb.citymodel c ON c.id = m.citymodel_id
WHERE c.gmlid = :'scenario_id';
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--gml", type=Path, required=True, help="CityGML 2.0 + Energy ADE 3.0 file")
    ap.add_argument("--core", type=Path, help="plain CityGML copy to compare (optional)")
    ap.add_argument("--project-name", required=True)
    ap.add_argument("--scenario-name", default="baseline")
    ap.add_argument("--source", default="torino_express",
                    help="source name in the building uuid5 (default torino_express)")
    ap.add_argument("--geometry-source", default="torino_express_gml",
                    help="cim_wizard_building.building_geometry_source value")
    ap.add_argument("--out", type=Path, required=True, help="output .sql.gz")
    args = ap.parse_args(argv)

    project_id = str(uuid.uuid5(PROJECT_NAMESPACE, args.project_name))
    scenario_id = (project_id if args.scenario_name == "baseline" else
                   str(uuid.uuid5(PROJECT_NAMESPACE, f"{args.project_name}|{args.scenario_name}")))
    print(f"project {args.project_name!r} = {project_id}, scenario {args.scenario_name!r} = {scenario_id}")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        folder = Path(tmp)
        loader = Loader(args, folder)
        if args.core:
            loader.read_core(args.core)
            print(f"core file: {len(loader.core)} buildings"
                  + (f" (stopped early: {loader.core_error})" if loader.core_error else ""))
        n = loader.run()

        with gzip.open(folder / "00_header.sql.gz", "wt", encoding="utf-8") as fh:
            fh.write(header_sql(args, project_id, scenario_id))
        with gzip.open(folder / "90_body.sql.gz", "wt", encoding="utf-8") as fh:
            fh.write(body_sql(args))
        with open(args.out, "wb") as out:
            for part in sorted(folder.glob("*.sql.gz")):
                with open(part, "rb") as fh:
                    shutil.copyfileobj(fh, out)

    print(f"buildings: {n}")
    for name, writer in loader.out.items():
        print(f"  {name:18s} {writer.rows:>9,d} rows")
    print(f"ground polygons per building: {dict(loader.ground_polygons)}")
    print(f"zone boundary checks: {dict(loader.boundary_mismatch) or 'all match'}")
    print(f"elements not loaded: {dict(loader.unhandled) or 'none'}")
    if args.core:
        missing = len(set(loader.core) - loader.core_seen)
        print(f"core buildings found in main file: {len(loader.core_seen)}, missing: {missing}, "
              f"differences: {dict(loader.core_diff) or 'none'}")
    print(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
