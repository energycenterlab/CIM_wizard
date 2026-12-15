"""Build the EnergyPlus IDF contract (the converter's middle layer) from 3DCityDB rows.

The converter (energycenterlab/Buildings_Models_Plugins, project_EnergyPlus_IDF, `citygml2idf`)
reads CityGML 2.0 + Energy ADE 3.0 and writes one IDF per building through a typed middle layer;
`INPUT_GUIDE.md` says what it reads. This module runs the same steps on the rows of the live
database instead of a file, so each contract is exactly the converter's
`middle_layer_<building>.json`: `crs`, `buildings` (one), `constructions`, `materials`,
`window_constructions`. The converter's writer (`write/writer.py`) turns it into the IDF unchanged.

Steps (model/reader.py of the converter, same order, same rules):
  1. surfaces       the building's ONE LoD; thermal boundaries (else the shell of a hull zone,
                    else LoD1 solids), one Surface per polygon
  2. ground         each building lowered so its lowest point is z = 0
  3. constructions  surface -> zone -> building; layers, else U-value (Material:NoMass), else
                    DEFAULT_CONSTRUCTION
  4. adjacency      bdgBdrySurfIsAdiabatic and relatedTo adjacentTo
  5. zones          ownership and the boundary waterfall (FAST or DETAILED)
  6. zone physics   infiltration
  7. convex         each dented Outdoors face cut into convex pieces (app/idf/convex.py: the
                    converter's cut, or a triangulation where that cut never finishes)
  8. windows        LoD2: the opening ratio, drawn; LoD3: bldg:Window polygons
  9. neighbours     only when asked: the Outdoors faces of buildings within R metres

One difference, the guide's own rule applied by the exporter: every thermal boundary must point
out of its zone (A4, Winding; A7). Torino stores both zone copies of the slab between stacked
zones wound upward, so a copy whose winding points into its zone (its area vector agrees with the
rest of the zone's shell) is re-wound, with a warning, before its Floor/Ceiling type is read.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from app.citydb.idf import (
    GAS_CLASS,
    REVERSE_CONSTRUCTION_CLASS,
    StoredBuilding,
    StoredConstruction,
    StoredLayer,
    StoredPolygon,
    StoredSurface,
)
from app.idf import classify, convex, rings, surface_types
from app.idf.model import (
    ABSENT,
    INVALID,
    OK,
    Building,
    Construction,
    Material,
    Model,
    ShadingFace,
    Surface,
    Window,
    WindowConstruction,
    Zone,
    to_jsonable,
    trace,
)
from app.idf.units import to_reference

# 3DCityDB objectclass -> the CityGML / Energy ADE element the converter would read.
TYPE_NAMES = {
    30: "CeilingSurface", 31: "InteriorWallSurface", 32: "FloorSurface", 33: "RoofSurface",
    34: "WallSurface", 35: "GroundSurface", 36: "ClosureSurface",
    60: "OuterCeilingSurface", 61: "OuterFloorSurface",
    11082: "AtticFloorSurface", 11083: "BasementCeilingSurface",
    11084: "IntermediateFloorSurface", 11085: "PartyWallSurface",
}

PATH_BOUNDARIES = "energy_ade_boundaries"
PATH_SHELL = "citygml_building_shell"
PATH_LOD1 = "raw_solid_fallback"
PATH_NONE = "none"

# The converter's numbers (model/constructions.py, materials.py, openings.py).
MAX_LAYERS = 10
MIN_NOMASS_RESISTANCE = 0.001
DEFAULT_NAME = "DEFAULT_CONSTRUCTION"
DEFAULT_ROUGHNESS = "MediumRough"
DEFAULT_CONDUCTIVITY = 1.0
DEFAULT_DENSITY = 1000.0
DEFAULT_SPECIFIC_HEAT = 900.0
DEFAULT_THICKNESS = 0.10
DEFAULT_AIRGAP_RESISTANCE = 0.18
MIN_SPECIFIC_HEAT = 100.0
DEFAULT_GLAZING_U = 2.8
DEFAULT_GLAZING_SHGC = 0.7
MAX_WINDOW_TO_WALL_RATIO = 0.95
DEFAULT_WINDOW_NAME = "DEFAULT_WINDOW"


def _default_material(name: str, note: str) -> Material:
    return Material(name=name, eplus="Material", thickness=DEFAULT_THICKNESS, conductivity=DEFAULT_CONDUCTIVITY,
                    density=DEFAULT_DENSITY, specific_heat=DEFAULT_SPECIFIC_HEAT, roughness=DEFAULT_ROUGHNESS,
                    provenance={"all": trace(ABSENT, note)})


def _default_window() -> WindowConstruction:
    return WindowConstruction(name=DEFAULT_WINDOW_NAME, u_factor=DEFAULT_GLAZING_U, shgc=DEFAULT_GLAZING_SHGC,
                              provenance={"source": trace(ABSENT, "default FALLBACK_WINDOW "
                                                                  "(no window construction in CityGML)")})


class WarningLog:
    """Warnings filed under the building being read, each message once with its count
    (the converter's warnings.txt)."""

    def __init__(self) -> None:
        self.by_building: dict[str, dict[str, int]] = {}
        self.current: str | None = None

    def reading(self, building_id: str) -> None:
        self.current = building_id

    def warn(self, message: str) -> None:
        bucket = self.by_building.setdefault(self.current or "", {})
        bucket[message] = bucket.get(message, 0) + 1

    def lines(self, building_id: str) -> list[str]:
        return [message if count == 1 else f"{message} ({count} times)"
                for message, count in self.by_building.get(building_id, {}).items()]


@dataclass
class _Record:
    """One polygon read as one surface (the converter's raw record)."""

    type_name: str | None  # None = a LoD1 face, typed by its direction
    sid: str
    ring: list
    contexts: list[str]
    piece_name: str | None
    zone: str | None = None  # the zone that lists it (thermal boundaries)
    rewound: bool = False


def _unique(*ids: str | None) -> list[str]:
    out: list[str] = []
    for value in ids:
        if value and value not in out:
            out.append(value)
    return out


def _lod1_faces(polygons: Sequence[StoredPolygon], prefix: str) -> list[tuple[str, list]]:
    """(name, ring) of LoD1 polygons; a polygon without gml:id gets `<prefix>_Polygon_<n>`."""
    faces = []
    for number, polygon in enumerate(polygons, start=1):
        faces.append((polygon.gmlid or f"{prefix}_Polygon_{number}", [list(point) for point in polygon.ring]))
    return faces


class _Builder:
    """One page of buildings -> one Model (every building plus the pools they use)."""

    def __init__(self, stored: dict[int, StoredBuilding], constructions: dict[int, StoredConstruction],
                 crs: dict[str, Any], detailed_interior: bool, log: WarningLog) -> None:
        self.stored = stored
        self.constructions = constructions
        self.detailed_interior = detailed_interior
        self.log = log
        self.model = Model(crs=crs, buildings=[])
        self.by_gmlid: dict[str, StoredBuilding] = {}
        self.surface_rows: dict[str, dict[str, StoredSurface]] = {}
        self.block_ids: dict[str, list[str]] = {}
        self.rewound: dict[str, set[str]] = {}

    def warn(self, message: str) -> None:
        self.log.warn(message)

    # ---- 1. surfaces -----------------------------------------------------------------------
    @staticmethod
    def select_lod(building: StoredBuilding) -> int | None:
        for lod in (3, 2):
            for zone in building.zones:
                if (zone.coincides_lod3 if lod == 3 else zone.coincides_lod2):
                    return lod
        boundaries = [building.surfaces[sid] for zone in building.zones for sid in zone.boundary_ids
                      if sid in building.surfaces]
        if boundaries:
            for lod in (3, 2):
                if all(lod in surface.lod_roots for surface in boundaries):
                    return lod
            return None
        if building.lod1_root:
            return 1
        return None

    def _polygon_records(self, surfaces: list[StoredSurface], lod: int, contexts: list[str],
                         zone: str | None) -> list[_Record]:
        """One record per polygon; a polygon is read once, by the surface it is written in."""
        written: dict[str, int] = {}
        for surface in surfaces:
            for polygon in surface.polygons.get(lod, ()):
                if polygon.gmlid and not polygon.is_xlink:
                    written.setdefault(polygon.gmlid, surface.id)
        records: list[_Record] = []
        seen: set[str] = set()
        for surface in surfaces:
            if lod not in surface.lod_roots or not surface.polygons.get(lod):
                self.warn(f"surface {surface.gmlid}: no readable lod{lod}MultiSurface polygon; skipped")
                continue
            kept = []
            for polygon in surface.polygons[lod]:
                if polygon.gmlid:
                    home = written.get(polygon.gmlid)
                    if home is not None and home != surface.id:
                        continue
                    if polygon.gmlid in seen:
                        continue
                    seen.add(polygon.gmlid)
                kept.append([list(point) for point in polygon.ring])
            for number, ring in enumerate(kept, start=1):
                piece = f"{surface.gmlid}_part{number}" if len(kept) > 1 else None
                type_name = TYPE_NAMES.get(surface.objectclass_id, f"objectclass_{surface.objectclass_id}")
                records.append(_Record(type_name, surface.gmlid, ring, _unique(surface.gmlid, *contexts), piece, zone))
        return records

    def _surface_records(self, building: StoredBuilding, lod: int | None) -> tuple[str, list[_Record]]:
        zones = building.zones
        sole_zone = zones[0].gmlid if len(zones) == 1 else None
        if lod == 1:
            block = _lod1_faces(building.lod1_polygons, building.lod1_root_gmlid or building.gmlid)
            self.block_ids[building.gmlid] = [name for name, _ in block]
            if not block:
                return PATH_NONE, []
            zone_records: list[_Record] = []
            seen: set[str] = set()
            for zone in zones:
                for name, ring in _lod1_faces(zone.lod1_polygons, zone.gmlid):
                    if name in seen:
                        continue
                    seen.add(name)
                    zone_records.append(_Record(None, name, ring, _unique(zone.gmlid, building.gmlid), None))
            if zone_records:
                return PATH_LOD1, zone_records
            contexts = _unique(sole_zone, building.gmlid)
            return PATH_LOD1, [_Record(None, name, ring, list(contexts), None) for name, ring in block]
        if lod in (2, 3):
            records: list[_Record] = []
            seen_ids: set[int] = set()
            for zone in zones:
                if zone.coincides_lod2 or zone.coincides_lod3:
                    continue
                listed = []
                for sid in zone.boundary_ids:
                    if sid in seen_ids or sid not in building.surfaces:
                        continue
                    seen_ids.add(sid)
                    listed.append(building.surfaces[sid])
                records.extend(self._polygon_records(listed, lod, _unique(zone.gmlid, building.gmlid), zone.gmlid))
            if records:
                return PATH_BOUNDARIES, records
            shell = [building.surfaces[sid] for sid in building.shell_ids if sid in building.surfaces]
            records = self._polygon_records(shell, lod, _unique(sole_zone, building.gmlid), None)
            if records:
                return PATH_SHELL, records
        return PATH_NONE, []

    def _orient_between_zones(self, records: list[_Record]) -> None:
        """Re-wind a face between zones whose winding points into its own zone.

        On a closed shell wound outward the area vectors add up to zero, so a face's own vector
        is minus the sum of the others; one that agrees with that sum points inward."""
        by_zone: dict[str, list[_Record]] = {}
        for record in records:
            if record.zone is not None:
                by_zone.setdefault(record.zone, []).append(record)
        for zone, members in by_zone.items():
            vectors = [rings.normal_vector(rings.drop_closing_point(m.ring)) for m in members]
            for index, record in enumerate(members):
                if not surface_types.is_interior(record.type_name):
                    continue
                own = vectors[index]
                others = sum((v for i, v in enumerate(vectors) if i != index), np.zeros(3))
                own_size, others_size = float(np.linalg.norm(own)), float(np.linalg.norm(others))
                if own_size == 0 or others_size < 0.5 * own_size:
                    continue  # the zone is not closed enough to tell
                if float(np.dot(own, others)) > 0:
                    record.ring = list(reversed(record.ring))
                    record.rewound = True
                    vectors[index] = -own
                    self.warn(f"surface {record.piece_name or record.sid}: stored winding points into zone {zone}; "
                              f"re-wound to point out of it (INPUT_GUIDE A7)")

    def _process(self, records: list[_Record]) -> list[Surface]:
        """The converter's process_surfaces: the stored winding gives the normal, the role
        of a LoD1 face and Floor versus Ceiling."""
        surfaces = []
        for record in records:
            points = rings.drop_closing_point(record.ring)
            if len(points) < 3:
                self.warn(f"surface {record.sid}: fewer than 3 points; skipped")
                continue
            normal = rings.unit_normal(points)
            if record.type_name is None:
                rule = surface_types.rule_for_role(classify.classify_by_normal(normal))
            else:
                rule = surface_types.rule_for_type(record.type_name)
                if rule is None:
                    rule = surface_types.rule_for_role(classify.classify_by_normal(normal))
                    self.warn(f"surface {record.sid}: type '{record.type_name}' not mapped; "
                              f"classified by geometry as '{rule.role if rule else 'unknown'}'")
            if rule is None:
                self.warn(f"surface {record.sid}: could not resolve type '{record.type_name}'; skipped")
                continue
            surface_type = surface_types.resolve_floor_ceiling(rule.surface_type, normal[2])
            rule_source = "CityGML/ADE surface type" if record.type_name else "geometry normal classification"
            surfaces.append(Surface(
                source_id=record.sid, piece_name=record.piece_name, type_name=record.type_name or "classified",
                role=rule.role, surface_type=surface_type, boundary=rule.boundary,
                points=[list(p) for p in points], construction_context_ids=record.contexts,
                provenance={
                    "role": f"{rule.role} ({rule_source}" + (f" '{record.type_name}'" if record.type_name else "") + ")",
                    "surface_type": f"{surface_type} ({'re-wound' if record.rewound else 'stored'} winding, "
                                    f"normal z={normal[2]:.3f})",
                    "boundary": rule.boundary,
                },
            ))
        return surfaces

    def read_surfaces(self, building: StoredBuilding) -> Building:
        self.log.reading(building.gmlid)
        lod = self.select_lod(building)
        path, records = self._surface_records(building, lod)
        if path == PATH_BOUNDARIES:
            self._orient_between_zones(records)
        self.rewound[building.gmlid] = {r.piece_name or r.sid for r in records if r.rewound}
        self.surface_rows[building.gmlid] = {s.gmlid: s for s in building.surfaces.values()}
        return Building(id=building.gmlid, lod=lod, surface_path=path, surfaces=self._process(records))

    # ---- 2. ground ------------------------------------------------------------------------------
    def lower(self, building: Building) -> None:
        surface_rings = building.surface_rings()
        if not surface_rings:
            return
        ground_height = rings.lowest_z(surface_rings)
        rewound = self.rewound.get(building.id, set())
        for surface in building.surfaces:
            surface.points = rings.shift_z(surface.points, -ground_height)
            surface.area = round(rings.polygon_area(surface.points), 3)
            winding = "re-wound to point out of its zone" if surface.name in rewound else "stored winding kept"
            surface.provenance["points"] = (f"3DCityDB surface_geometry (EPSG:{self.model.crs.get('epsg')}, metres) "
                                            f"-> {winding} -> lowered by the ground height {round(ground_height, 3)} m")
            surface.provenance["area"] = f"{surface.area} m2 (derived from the points)"
        building.ground_height = ground_height

    # ---- 3. constructions ------------------------------------------------------------------------
    def _measure(self, value: float | None, uom: str | None, tag: str, default: float, unit: str, name: str,
                 minimum: float = 0.0, inclusive: bool = False) -> tuple[float, dict]:
        if value is None:
            return default, trace(ABSENT, f"{tag} not in 3DCityDB -> default {default} {unit}")
        converted = to_reference(tag, value, uom, context=f"material '{name}' {tag}", warn=self.warn)
        if converted is None:
            return default, trace(INVALID, f"3DCityDB {tag} {value} '{uom}' unit not accepted -> default {default} {unit}")
        too_low = converted < minimum if inclusive else converted <= minimum
        if too_low:
            rule = f">= {minimum:g}" if inclusive else f"> {minimum:g}"
            self.warn(f"material '{name}' {tag}: {converted} {unit} breaks the EnergyPlus minimum ({rule}); "
                      f"using default {default}")
            return default, trace(INVALID, f"3DCityDB {tag} {value}{(' ' + uom) if uom else ''} -> {converted} "
                                           f"breaks the E+ minimum ({rule}) -> default {default} {unit}")
        return converted, trace(OK, f"3DCityDB {value}{(' ' + uom) if uom else ''} -> {converted} {unit}")

    def _material(self, construction: StoredConstruction, layer: StoredLayer, number: int) -> Material:
        layer_id = layer.gmlid or f"{construction.gmlid}_Layer_{number}"
        stored = layer.material
        material_id = (stored.gmlid or f"material_{stored.id}") if stored is not None else "citygml_material"
        name = f"{layer_id}_{material_id}"
        if stored is None:
            self.warn(f"layer '{layer_id}' of construction '{construction.gmlid}': no material; "
                      f"default material used for the whole layer")
            return _default_material(name, "project default material (no material referenced by the layer)")
        if stored.objectclass_id == GAS_CLASS:
            r_value = to_reference("rValue", stored.r_value, stored.r_value_uom,
                                   context=f"gas material '{name}' rValue", warn=self.warn)
            if r_value is not None and r_value > 0:
                note = trace(OK, f"3DCityDB {stored.r_value}{(' ' + stored.r_value_uom) if stored.r_value_uom else ''} "
                                 f"-> {r_value} m2-K/W")
            elif stored.r_value is not None:
                why = (f"unit '{stored.r_value_uom}' not accepted" if r_value is None
                       else f"-> {r_value} is <= 0 (IDD Material:AirGap N1 requires > 0)")
                self.warn(f"gas material '{name}': rValue {stored.r_value} {why}; "
                          f"using default {DEFAULT_AIRGAP_RESISTANCE} m2-K/W")
                r_value = DEFAULT_AIRGAP_RESISTANCE
                note = trace(INVALID, f"3DCityDB rValue {stored.r_value} {why} -> default {DEFAULT_AIRGAP_RESISTANCE} m2-K/W")
            elif stored.is_ventilated:
                self.warn(f"gas material '{name}': no rValue and nrg3:isVentilated=true — "
                          f"{DEFAULT_AIRGAP_RESISTANCE} m2-K/W is an UNVENTILATED-cavity value and does not "
                          f"describe a ventilated gap; using it anyway for lack of any stated resistance")
                r_value = DEFAULT_AIRGAP_RESISTANCE
                note = trace(INVALID, f"no rValue and isVentilated=true; the unventilated default "
                                      f"{DEFAULT_AIRGAP_RESISTANCE} m2-K/W does not apply to a ventilated cavity")
            else:
                r_value = DEFAULT_AIRGAP_RESISTANCE
                note = trace(ABSENT, f"rValue not in 3DCityDB; isVentilated=false -> unventilated default "
                                     f"{DEFAULT_AIRGAP_RESISTANCE} m2-K/W")
            return Material(name=name, eplus="Material:AirGap", thermal_resistance=r_value,
                            provenance={"thermal_resistance": note})
        conductivity, conductivity_note = self._measure(stored.conductivity, stored.conductivity_uom,
                                                        "thermalConductivity", DEFAULT_CONDUCTIVITY, "W/m-K", name)
        density, density_note = self._measure(stored.density, stored.density_uom, "density",
                                              DEFAULT_DENSITY, "kg/m3", name)
        specific_heat, specific_heat_note = self._measure(stored.specific_heat, stored.specific_heat_uom,
                                                          "specificHeatCapacity", DEFAULT_SPECIFIC_HEAT, "J/kg-K",
                                                          name, minimum=MIN_SPECIFIC_HEAT, inclusive=True)
        thickness, thickness_note = self._measure(layer.thickness, layer.thickness_uom, "thickness",
                                                  DEFAULT_THICKNESS, "m", name)
        return Material(name=name, eplus="Material", thickness=thickness, conductivity=conductivity,
                        density=density, specific_heat=specific_heat, roughness=DEFAULT_ROUGHNESS,
                        provenance={"conductivity": conductivity_note, "density": density_note,
                                    "specific_heat": specific_heat_note, "thickness": thickness_note})

    def _from_db(self, construction: StoredConstruction) -> Construction:
        """Tier 1 (layers), else Tier 2 (U-value -> Material:NoMass); empty layers = unusable."""
        materials = self.model.materials
        if construction.objectclass_id == REVERSE_CONSTRUCTION_CLASS:
            base = self.constructions.get(construction.base_id) if construction.base_id else None
            if base is None:
                self.warn(f"reverse construction '{construction.gmlid}': missing baseLayeredConstruction")
                return Construction(name="", source="citygml_reverse_missing_base")
            resolved = self._from_db(base)
            reversed_layers = list(reversed(resolved.layers))
            return Construction(name="", layers=reversed_layers, source=resolved.source or "citygml", provenance={
                "reversed_of": base.gmlid,
                "layer_order": (f"ReverseLayeredConstruction of {base.gmlid}: base layers {resolved.layers} "
                                f"(ADE inside->outside, from the base's zone) reversed -> {reversed_layers} "
                                f"(ADE inside->outside, from THIS zone). The writer flips every construction "
                                f"-> E+ outside->inside."),
            })
        if len(construction.layers) > MAX_LAYERS:
            self.warn(f"construction '{construction.gmlid}': {len(construction.layers)} layers, above the "
                      f"EnergyPlus maximum of {MAX_LAYERS}; this construction is not used")
            return Construction(name="", source="citygml")
        names = []
        for number, layer in enumerate(construction.layers, start=1):
            material = self._material(construction, layer, number)
            materials.setdefault(material.name, material)
            names.append(material.name)
        if names:
            return Construction(name="", layers=names, source="citygml_layers")
        u_value = to_reference("uValue", construction.u_value, construction.u_value_uom,
                               context=f"construction '{construction.gmlid}' uValue", warn=self.warn)
        u_text = (f"3DCityDB uValue {construction.u_value}"
                  f"{(' ' + construction.u_value_uom) if construction.u_value_uom else ''}")
        if u_value and u_value > 0:
            resistance = 1.0 / u_value
            if resistance < MIN_NOMASS_RESISTANCE:
                self.warn(f"construction '{construction.gmlid}': {u_text} -> R = 1/U = {resistance} m2-K/W, below "
                          f"the EnergyPlus Material:NoMass minimum ({MIN_NOMASS_RESISTANCE}); unusable (wrong uom?), "
                          f"using the default construction")
            else:
                materials.setdefault(construction.gmlid, Material(
                    name=construction.gmlid, eplus="Material:NoMass", roughness=DEFAULT_ROUGHNESS,
                    thermal_resistance=resistance,
                    provenance={"thermal_resistance": trace(OK, f"{u_text} -> R = 1/U = {resistance} m2-K/W")}))
                return Construction(name="", layers=[construction.gmlid], source="citygml_uvalue",
                                    provenance={"u_value": trace(OK, f"{u_text} -> {u_value} W/m2-K")})
        self.warn(f"construction '{construction.gmlid}': no layers or uValue; using default")
        return Construction(name="", source="citygml")

    def resolve_constructions(self, building: Building, stored: StoredBuilding) -> None:
        owner_construction: dict[str, int | None] = {stored.gmlid: stored.construction_id}
        for zone in stored.zones:
            owner_construction[zone.gmlid] = zone.construction_id
        city_object_surfaces = building.lod != 1  # a LoD1 face is a gml:Polygon, not a CityObject
        for row in stored.surfaces.values():
            owner_construction[row.gmlid] = row.construction_id
        for surface in building.surfaces:
            owners = ([surface.source_id] if city_object_surfaces else []) + list(surface.construction_context_ids)
            name, resolved = DEFAULT_NAME, None
            seen: set[int] = set()
            for owner in owners:
                if owner == surface.source_id and not city_object_surfaces:
                    continue
                construction_id = owner_construction.get(owner)
                if construction_id is None or construction_id in seen:
                    continue
                seen.add(construction_id)
                construction = self.constructions.get(construction_id)
                if construction is None:
                    continue
                candidate = self._from_db(construction)
                if candidate.layers:
                    candidate.name = construction.gmlid
                    candidate.source_context_id = owner
                    name, resolved = construction.gmlid, candidate
                    break
            if resolved is None:
                self.model.materials.setdefault("DEFAULT_OPAQUE", _default_material(
                    "DEFAULT_OPAQUE", "project default (no CityGML material)"))
                resolved = Construction(name=DEFAULT_NAME, layers=["DEFAULT_OPAQUE"], source="default")
                line = ("default construction — no CityGML detailed layers (T1) or uValue (T2); "
                        "archetype (T3) deferred")
            else:
                line = f"{resolved.source} from construction '{resolved.name}' (owner {resolved.source_context_id})"
            surface.construction = name
            surface.provenance["construction"] = line
            self.model.constructions.setdefault(name, resolved)

    # ---- 4. adjacency ----------------------------------------------------------------------------
    def attach_facts(self, building: Building) -> None:
        rows = self.surface_rows.get(building.id, {})
        for surface in building.surfaces:
            row = rows.get(surface.source_id) if building.lod != 1 else None
            if row is None:
                continue
            surface.is_adiabatic = row.is_adiabatic
            surface.adjacent_ids = list(row.adjacent_gmlids)
            if surface.is_adiabatic is not None:
                surface.provenance["is_adiabatic"] = (
                    f"3DCityDB bdgBdrySurfIsAdiabatic = {str(surface.is_adiabatic).lower()}")
            if surface.adjacent_ids:
                surface.provenance["adjacent_ids"] = (
                    f"3DCityDB relatedTo/CityObjectRelation[relationType='adjacentTo'] -> "
                    f"{', '.join(surface.adjacent_ids)}")

    # ---- 5. zones -----------------------------------------------------------------------------
    @staticmethod
    def _drop(building: Building, reason: str) -> None:
        building.surfaces = []
        building.provenance["skipped"] = reason

    def _between_zones(self, surface: Surface, lod: int | None, block_ids: list[str]) -> bool:
        if lod == 1:
            return surface.source_id not in block_ids
        return surface_types.is_interior(surface.type_name)

    def _pairs(self, surfaces: list[Surface], lod: int | None, block_ids: list[str]) -> dict[str, tuple[str, str]]:
        pairs: dict[str, tuple[str, str]] = {}
        for surface in surfaces:
            if surface.is_adiabatic or surface.name in pairs:
                continue
            candidates = [other for other in surfaces
                          if other.zone != surface.zone and not other.is_adiabatic and other.name not in pairs]
            partner, how = None, ""
            for other in candidates:
                if (surface.piece_name is None and other.piece_name is None
                        and other.source_id in surface.adjacent_ids):
                    partner, how = other, "relatedTo adjacentTo"
                    break
            if partner is None and lod != 1 and self._between_zones(surface, lod, block_ids):
                for other in candidates:
                    if rings.same_corners(surface.points, other.points):
                        partner, how = other, "same corner points"
                        break
            if partner is not None:
                pairs[surface.name] = (partner.name, how)
                pairs[partner.name] = (surface.name, how)
        return pairs

    def assign_zones(self, building: Building, stored: StoredBuilding) -> None:
        surfaces = building.surfaces
        if not surfaces:
            return
        if not stored.zones:
            self._drop(building, "declares no nrg3:ThermalZone (Energy ADE Table 1: thermal zones must be modelled)")
            return
        building_surface_ids = {surface.source_id for surface in surfaces}
        zones = []
        for zone in stored.zones:
            solid_ids = [name for name, _ in _lod1_faces(zone.lod1_polygons, zone.gmlid)] if building.lod == 1 else []
            if zone.coincides_lod2 or zone.coincides_lod3:
                owned, source = set(building_surface_ids), "coincidesWithLodXHull"
            elif (len(stored.zones) == 1 and building.surface_path == PATH_LOD1 and not zone.boundary_ids):
                owned = set(building_surface_ids)
                source = "LoD1 whole-hull assignment (sole ThermalZone, no thermalBoundary, raw LoD1 solid faces)"
            elif solid_ids:
                owned, source = {sid for sid in solid_ids if sid in building_surface_ids}, "the zone's own nrg3:lod1Solid"
            else:
                referenced = [stored.surfaces[sid].gmlid for sid in zone.boundary_ids if sid in stored.surfaces]
                owned, source = {sid for sid in referenced if sid in building_surface_ids}, "nrg3:thermalBoundary"
            zones.append({"name": zone.gmlid, "ids": owned, "provenance": {
                "name": f"{zone.gmlid} (from ThermalZone gml:id)",
                "ownership": f"{source}: owns {len(owned)} surface(s)"}})
        all_owned = set().union(*(zone["ids"] for zone in zones))
        unowned = [surface.source_id for surface in surfaces if surface.source_id not in all_owned]
        if unowned:
            self._drop(building, f"{len(unowned)} surface(s) owned by no ThermalZone: {unowned}")
            return
        building.zones = [Zone(name=zone["name"], provenance=zone["provenance"]) for zone in zones]
        for surface in surfaces:
            owners = [zone for zone in zones if surface.source_id in zone["ids"]]
            surface.zone = owners[0]["name"]
            surface.provenance["zone"] = f"assigned to {owners[0]['name']} ({len(owners)} owning zone(s))"

        block_ids = self.block_ids.get(building.id, []) if building.lod == 1 else []
        zone_of = {surface.name: surface.zone for surface in surfaces}
        pairs = self._pairs(surfaces, building.lod, block_ids)
        for surface in surfaces:
            between = self._between_zones(surface, building.lod, block_ids)
            surface.boundary_object = ""
            if between and surface.surface_type == "Roof":
                surface.surface_type = "Ceiling"
                surface.provenance["surface_type"] = "Ceiling (LoD1 slab seen from the zone below)"
            if between and not self.detailed_interior:
                surface.boundary = "Adiabatic"
                note = "Adiabatic (fast workflow; pass mode=detailed for heat transfer)"
            elif surface.is_adiabatic:
                surface.boundary = "Adiabatic"
                note = "Adiabatic (3DCityDB bdgBdrySurfIsAdiabatic=true)"
            elif surface.name in pairs:
                partner, how = pairs[surface.name]
                surface.boundary = "Surface"
                surface.boundary_object = partner
                note = f"Surface -> {partner} ({how}; partner surface is in this IDF, zone {zone_of[partner]})"
            elif between or surface.adjacent_ids:
                surface.boundary = "Adiabatic"
                note = "Adiabatic (no surface of another zone in this IDF to pair with)"
            else:
                note = f"{surface.boundary} (surface-type default)"
            surface.provenance["boundary"] = note

    # ---- 6. zone physics -------------------------------------------------------------------------
    def attach_zone_physics(self, building: Building, stored: StoredBuilding) -> None:
        rows = {zone.gmlid: zone for zone in stored.zones}
        for zone in building.zones:
            row = rows[zone.name]
            if row.infiltration_rate is None:
                zone.infiltration_ach = None
                zone.provenance["infiltration_ach"] = trace(
                    ABSENT, "no nrg3:infiltrationRate; no ZoneInfiltration object emitted")
                continue
            air_changes = to_reference("infiltrationRate", row.infiltration_rate, row.infiltration_uom,
                                       context=f"zone '{zone.name}' nrg3:infiltrationRate", warn=self.warn)
            if air_changes is None or air_changes < 0:
                zone.infiltration_ach = None
                zone.provenance["infiltration_ach"] = trace(
                    INVALID, f"nrg3:infiltrationRate {row.infiltration_rate} '{row.infiltration_uom}' unusable "
                             f"(bad unit or negative); no ZoneInfiltration object emitted")
                continue
            zone.infiltration_ach = air_changes
            zone.provenance["infiltration_ach"] = trace(
                OK, f"nrg3:infiltrationRate {row.infiltration_rate} {row.infiltration_uom or '1/h'} -> "
                    f"{round(air_changes, 4)} 1/h (E+ AirChanges/Hour)")

    # ---- 7. convex pieces --------------------------------------------------------------------
    def cut_dented_faces(self, building: Building) -> None:
        new_surfaces = []
        for surface in building.surfaces:
            if surface.boundary != "Outdoors" or rings.is_convex(surface.points):
                new_surfaces.append(surface)
                continue
            pieces, why = convex.convex_pieces(surface.points)
            how = ""
            if why is not None:
                how = f" (triangulated and merged: {why})"
                self.warn(f"surface {surface.name}: {why}; cut into {len(pieces)} convex pieces by triangulation instead")
            for number, points in enumerate(pieces, start=1):
                area = round(rings.polygon_area(points), 3)
                provenance = dict(surface.provenance)
                provenance["points"] = surface.provenance["points"] + f"; convex piece {number} of {len(pieces)}{how}"
                provenance["area"] = f"{area} m2 (derived from the points)"
                new_surfaces.append(replace(surface, piece_name=f"{surface.name}_part{number}",
                                            points=points, area=area, provenance=provenance))
        building.surfaces = new_surfaces

    # ---- 8. windows ---------------------------------------------------------------------------
    def _register(self, glazing: WindowConstruction) -> str:
        self.model.window_constructions.setdefault(glazing.name, glazing)
        return glazing.name

    def _valid_fraction(self, value: float | None, context: str) -> float | None:
        if value is None:
            return None
        if 0.0 < value < 1.0:
            return float(value)
        self.warn(f"{context}: value {value} is outside the open interval (0,1) (wrong uom?); "
                  f"not usable, using the default")
        return None

    def _glazing(self, construction: StoredConstruction) -> WindowConstruction:
        name = construction.gmlid
        provenance: dict[str, Any] = {}
        u_value = to_reference("uValue", construction.u_value, construction.u_value_uom,
                               context=f"glazing '{name}' uValue", warn=self.warn)
        if u_value and u_value > 0:
            u_factor = u_value
            provenance["u_factor"] = trace(OK, f"3DCityDB uValue {construction.u_value}"
                                               f"{(' ' + construction.u_value_uom) if construction.u_value_uom else ''}"
                                               f" -> {u_factor} W/m2-K")
        else:
            u_factor = DEFAULT_GLAZING_U
            provenance["u_factor"] = trace(ABSENT if construction.u_value is None else INVALID,
                                           f"no usable uValue -> default {DEFAULT_GLAZING_U} W/m2-K")
        bands = []
        for wavelength, fraction, uom in construction.transmittances:
            converted = to_reference("fraction", fraction, uom,
                                     context=f"glazing '{name}' {wavelength or 'unknown-band'} transmittance",
                                     warn=self.warn)
            if converted is not None:
                bands.append((wavelength, converted))
        g_value = to_reference("gValue", construction.g_value, construction.g_value_uom,
                               context=f"glazing '{name}' gValue", warn=self.warn)
        shgc = self._valid_fraction(g_value, f"glazing '{name}' gValue")
        if shgc is not None:
            provenance["shgc"] = trace(OK, f"3DCityDB gValue {construction.g_value} -> SHGC {shgc}")
        else:
            solar_hits = [fraction for band, fraction in bands if band == "solar"]
            solar = solar_hits[0] if solar_hits else None
            solar_shgc = self._valid_fraction(solar, f"glazing '{name}' solar transmittance")
            if solar_shgc is not None:
                if len(solar_hits) > 1:
                    self.warn(f"glazing '{name}': {len(solar_hits)} solar transmittances; using the first ({solar})")
                shgc = solar_shgc
                provenance["shgc"] = trace(OK, f"solar transmittance {solar} -> SHGC {shgc} (lower-bound approximation)")
            else:
                shgc = DEFAULT_GLAZING_SHGC
                had_source = construction.g_value is not None or solar is not None
                provenance["shgc"] = trace(INVALID if had_source else ABSENT,
                                           f"no usable gValue or solar transmittance -> default {DEFAULT_GLAZING_SHGC}")
        visible_hits = [fraction for band, fraction in bands if band == "visible"]
        visible = visible_hits[0] if visible_hits else None
        visible_transmittance = self._valid_fraction(visible, f"glazing '{name}' visible transmittance")
        if visible_transmittance is not None:
            provenance["visible_transmittance"] = trace(OK, f"3DCityDB visible transmittance {visible} "
                                                            f"-> {visible_transmittance}")
        else:
            provenance["visible_transmittance"] = trace(INVALID if visible is not None else ABSENT,
                                                        "no usable visible transmittance; omitted (E+ N3 optional)")
        return WindowConstruction(name=name, u_factor=u_factor, shgc=shgc,
                                  visible_transmittance=visible_transmittance, provenance=provenance)

    def _explicit_windows(self, row: StoredSurface, surface_points: list, ground_height: float) -> list[Window]:
        surface_normal = rings.unit_normal(rings.drop_closing_point(surface_points))
        found = []
        for window in row.windows:
            polygons = [p for p in window.polygons if p.ring]
            if len(polygons) > 1:
                self.warn(f"window {window.gmlid}: {len(polygons)} polygons; only the first is read "
                          f"(one polygon per window)")
            ring = rings.drop_closing_point([list(p) for p in polygons[0].ring]) if polygons else []
            if len(ring) < 3:
                self.warn(f"window {window.gmlid}: its LoD3 geometry cannot be read (not supported yet); no window")
                continue
            quad = rings.same_area_quad(ring)
            lowered = rings.shift_z(quad, -ground_height)
            aligned, _normal = rings.face_like(lowered, surface_normal)
            was_reversed = [list(p) for p in aligned] != lowered
            if was_reversed:
                self.warn(f"window {window.gmlid}: vertices ran opposite to wall {row.gmlid}; "
                          f"re-wound to face the same way")
            points = [[float(x), float(y), float(z)] for (x, y, z) in aligned]
            area = round(rings.polygon_area(points), 3)
            stored_glazing = self.constructions.get(window.construction_id) if window.construction_id else None
            glazing = self._glazing(stored_glazing) if stored_glazing is not None else _default_window()
            construction_name = self._register(glazing)
            note = "explicit LoD3 bldg:Window polygon"
            if len(ring) > 4:
                note += f", simplified {len(ring)}->4 vertices (same-area quad)"
            if was_reversed:
                note += ", re-wound to match the wall's outward normal"
            found.append(Window(source_id=window.gmlid, points=points, area=area, source="explicit",
                                construction=construction_name,
                                provenance={"geometry": note, "area": f"{area} m2 (from window vertices)",
                                            "glazing": f"{construction_name} (U={glazing.u_factor}, SHGC={glazing.shgc})"}))
        return found

    def _ratio(self, row: StoredSurface) -> tuple[float | None, str]:
        ratio = to_reference("bdgBdrySurfOpeningToSurfaceRatio", row.opening_ratio, row.opening_ratio_uom,
                             context=f"surface '{row.gmlid}' bdgBdrySurfOpeningToSurfaceRatio", warn=self.warn)
        if ratio is not None:
            source = (f"bdgBdrySurfOpeningToSurfaceRatio = {row.opening_ratio}"
                      f"{(' ' + row.opening_ratio_uom) if row.opening_ratio_uom else ''}")
            return ratio, f"3DCityDB {source} -> {round(ratio, 4)}"
        if row.total_area is not None and row.opaque_area is not None and row.total_area > 0:
            total = to_reference("bdgBdrySurfTotalSurfaceArea", row.total_area, row.total_area_uom,
                                 context=f"surface '{row.gmlid}' bdgBdrySurfTotalSurfaceArea", warn=self.warn)
            opaque = to_reference("bdgBdrySurfOpaqueSurfaceArea", row.opaque_area, row.opaque_area_uom,
                                  context=f"surface '{row.gmlid}' bdgBdrySurfOpaqueSurfaceArea", warn=self.warn)
            if total is None or opaque is None or total <= 0:
                return None, (f"total ('{row.total_area_uom}') / opaque ('{row.opaque_area_uom}') areas are not in an "
                              f"accepted area unit; unusable")
            ratio = (total - opaque) / total
            return ratio, (f"3DCityDB (total {row.total_area} {row.total_area_uom} - opaque {row.opaque_area} "
                           f"{row.opaque_area_uom}) -> ({total} - {opaque}) m2 / total = {round(ratio, 3)}")
        return None, "no opening ratio or total/opaque areas on the surface"

    def _drawn_window(self, row: StoredSurface, surface: Surface) -> list[Window]:
        ratio, ratio_note = self._ratio(row)
        if ratio is None or ratio <= 0:
            return []
        used = ratio
        if used > MAX_WINDOW_TO_WALL_RATIO:
            self.warn(f"surface {surface.name}: opening ratio {round(ratio, 3)} is above "
                      f"{MAX_WINDOW_TO_WALL_RATIO}; window drawn with {MAX_WINDOW_TO_WALL_RATIO}")
            used = MAX_WINDOW_TO_WALL_RATIO
        corners = rings.drop_closing_point(surface.points)
        centre = [sum(corner[axis] for corner in corners) / len(corners) for axis in range(3)]
        scale = math.sqrt(used)
        points = [[centre[axis] + scale * (corner[axis] - centre[axis]) for axis in range(3)] for corner in corners]
        note = "surface polygon scaled about centre by sqrt(ratio)"
        if len(points) > 4:
            note += f", simplified {len(points)}->4 vertices (same-area quad)"
            points = [list(p) for p in rings.same_area_quad(points)]
        area = round(rings.polygon_area(points), 3)
        name = self._register(_default_window())
        return [Window(source_id=surface.name + "_win", points=points, area=area, source="wwr",
                       wwr=round(ratio, 3), construction=name,
                       provenance={"ratio": ratio_note, "geometry": note,
                                   "area": f"{area} m2 = surface area × {round(used, 3)}",
                                   "glazing": f"{name} (default)"})]

    def resolve_windows(self, building: Building) -> None:
        rows = self.surface_rows.get(building.id, {})
        ground_height = building.ground_height or 0.0
        on_parts: list[str] = []
        placed: list[str] = []
        for surface in building.surfaces:
            if surface.role not in ("wall", "roof") or surface.boundary != "Outdoors":
                continue
            row = rows.get(surface.source_id)
            if row is None:
                continue
            if building.lod == 3:
                windows = self._explicit_windows(row, surface.points, ground_height)
                if surface.piece_name is not None:
                    inside = []
                    for window in windows:
                        if window.source_id not in on_parts:
                            on_parts.append(window.source_id)
                        if rings.holds(surface.points, window.points):
                            inside.append(window)
                            placed.append(window.source_id)
                    windows = inside
            else:
                windows = self._drawn_window(row, surface)
            if windows:
                surface.windows = windows
        for window_id in on_parts:
            if window_id not in placed:
                self.warn(f"window {window_id}: lies inside no single part of its surface; no window")

    # ---- the whole run -------------------------------------------------------------------------
    def run(self, order: Iterable[int]) -> Model:
        for building_id in order:
            stored = self.stored.get(building_id)
            if stored is None:
                continue
            building = self.read_surfaces(stored)
            self.model.buildings.append(building)
            self.by_gmlid[building.id] = stored
        for building in self.model.buildings:
            self.log.reading(building.id)
            self.lower(building)
        for building in self.model.buildings:
            self.log.reading(building.id)
            self.resolve_constructions(building, self.by_gmlid[building.id])
        for building in self.model.buildings:
            self.log.reading(building.id)
            self.attach_facts(building)
            self.assign_zones(building, self.by_gmlid[building.id])
            self.attach_zone_physics(building, self.by_gmlid[building.id])
            self.cut_dented_faces(building)
            self.resolve_windows(building)
        for building in self.model.buildings:
            self.log.reading(building.id)
            if not building.surfaces:
                reason = building.provenance.setdefault(
                    "skipped", f"no readable surface (surface_path={building.surface_path})")
                self.warn(f"building {building.id}: no IDF written; {reason}")
        return self.model


def attach_neighbour_shading(model: Model, receivers: Sequence[str], limit: float) -> None:
    """The converter's model/neighbours.py, for the `receivers` only: each gets the Outdoors faces
    of every other building of the model with surfaces whose footprint box is within `limit` m."""
    boxes = {building.id: rings.footprint_box(building.surface_rings())
             for building in model.buildings if building.surfaces}
    by_id = {building.id: building for building in model.buildings}
    for receiver_id in receivers:
        building = by_id.get(receiver_id)
        if building is None or receiver_id not in boxes:
            continue
        building.shading = []
        for other_id, other_box in boxes.items():
            if other_id == receiver_id or rings.distance_between(boxes[receiver_id], other_box) > limit:
                continue
            neighbour = by_id[other_id]
            move_by = neighbour.ground_height - building.ground_height
            for surface in neighbour.surfaces:
                if surface.boundary != "Outdoors":
                    continue
                moved = rings.shift_z(surface.points, move_by)
                points = rings.above_ground(moved)
                if len(points) < 3:
                    continue
                note = f"outside face of {neighbour.id}; z moved by {round(move_by, 3)} m (its ground - ours)"
                if min(point[2] for point in moved) < 0:
                    note += "; the part below our ground (z < 0) cut off"
                building.shading.append(ShadingFace(source_id=surface.name, neighbour=neighbour.id,
                                                    points=points, provenance={"points": note}))
        building.provenance["neighbours"] = (
            f"{len(building.shading)} outside faces of the buildings within {limit:g} m (footprint box, edge to edge)")


def build_model(stored: dict[int, StoredBuilding], constructions: dict[int, StoredConstruction],
                crs: dict[str, Any], order: Iterable[int], detailed_interior: bool = False,
                receivers: Sequence[str] = (), neighbour_distance: float | None = None) -> tuple[Model, WarningLog]:
    """Every building of `order` as the converter's Model; with `neighbour_distance`, the
    `receivers` also get their neighbours' shading faces."""
    log = WarningLog()
    model = _Builder(stored, constructions, crs, detailed_interior, log).run(order)
    if neighbour_distance is not None:
        attach_neighbour_shading(model, receivers, neighbour_distance)
    return model, log


def contract(model: Model, building_id: str) -> dict[str, Any]:
    """One building's `middle_layer_<id>.json`: the converter's Model.subset_for_building."""
    return to_jsonable(model.subset_for_building(building_id))
