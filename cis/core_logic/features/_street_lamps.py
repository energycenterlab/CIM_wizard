"""Street lamp tables and prototypes.

From cim-database/public_lighting/place_lamps_on_lit_roads.py (road classes, spacing calibrated on
the real OSM lamps) and load_street_lamps.py (mounts, prototypes, materials): the
torino_street_lamps layer on 3DCityDB 65432.
"""
from __future__ import annotations

import collections
import math

# road class: (priority, spacing m, default carriageway width m, est height m, est LED power W,
#              est luminous flux lm, est mount). Spacing = median nearest-lamp distance of the real
#              OSM lamps on that class (30 Nov 2026); classes with few real lamps take the nearest one.
RoadClass = collections.namedtuple("RoadClass", "prio spacing width height power flux mount")
ROAD, PATH = "bent_mast", "straight_mast"
CLASSES = {
    "motorway":       RoadClass(0, 33, 7.0, 12, 120, 15000, ROAD),
    "motorway_link":  RoadClass(0, 33, 6.5, 12, 120, 15000, ROAD),
    "trunk":          RoadClass(1, 28, 7.0, 10, 90, 11000, ROAD),
    "trunk_link":     RoadClass(1, 28, 6.5, 10, 90, 11000, ROAD),
    "primary":        RoadClass(1, 28, 10.0, 10, 90, 11000, ROAD),
    "primary_link":   RoadClass(1, 28, 6.5, 10, 90, 11000, ROAD),
    "secondary":      RoadClass(2, 26, 9.0, 9, 70, 8500, ROAD),
    "secondary_link": RoadClass(2, 26, 6.5, 9, 70, 8500, ROAD),
    "busway":         RoadClass(2, 26, 4.0, 9, 70, 8500, ROAD),
    "tertiary":       RoadClass(3, 24, 8.0, 8, 55, 6500, ROAD),
    "tertiary_link":  RoadClass(3, 24, 6.0, 8, 55, 6500, ROAD),
    "unclassified":   RoadClass(4, 24, 6.0, 7, 40, 4800, ROAD),
    "residential":    RoadClass(4, 21, 7.0, 7, 40, 4800, ROAD),
    "living_street":  RoadClass(4, 21, 5.0, 7, 40, 4800, ROAD),
    "service":        RoadClass(5, 25, 4.0, 7, 40, 4800, ROAD),
    "pedestrian":     RoadClass(6, 20, 4.0, 5, 30, 3500, PATH),
    "cycleway":       RoadClass(7, 22, 2.5, 4.5, 25, 2800, PATH),
    "footway":        RoadClass(7, 18, 2.5, 4.5, 25, 2800, PATH),
    "path":           RoadClass(7, 20, 2.0, 4.5, 25, 2800, PATH),
    "bridleway":      RoadClass(7, 20, 2.0, 4.5, 25, 2800, PATH),
    "steps":          RoadClass(8, 18, 2.0, 4.5, 25, 2800, PATH),
    "track":          RoadClass(8, 25, 3.0, 4.5, 25, 2800, PATH),
}
SKIP_HIGHWAY = {"construction", "proposed", "platform", "bus_stop", "corridor", "elevator", "raceway", "abandoned"}
SKIP_FOOTWAY = {"sidewalk", "crossing", "traffic_island"}
DEDUP = 0.6     # drop a lamp closer than this x spacing to an accepted lamp
LANE_W = 3.25

# mount -> heights a prototype exists for, default height, estimated power W, flux lm
MOUNTS = {
    "bent_mast": ((7, 8, 9, 10, 12), 8, 55, 6500),
    "straight_mast": ((2, 4, 4.5, 5), 5, 30, 3500),
    "bollard": ((1,), 1, 15, 1200),
    "suspended": ((7,), 7, 60, 7000),
}
OSM_MOUNT = {"bent_mast": "bent_mast", "straight_mast": "straight_mast", "pole": "straight_mast",
             "mast": "straight_mast", "bollard": "bollard", "suspended": "suspended", "wall": "straight_mast"}

POLE_RGB = (0.22, 0.24, 0.26)
HEAD_RGB = (0.85, 0.85, 0.82)
LIGHT_ON = (1.0, 0.86, 0.6)      # warm white emissive colour of a lit head
LIGHT_OFF = (0.0, 0.0, 0.0)
ROAD_LIFT = 0.30                 # roads are draped 0.30 m above the relief


def why_skipped(tags: dict) -> str | None:
    """Why a lit OSM way gets no lamps (None = it gets lamps)."""
    highway = tags.get("highway")
    if highway in SKIP_HIGHWAY:
        return f"highway={highway}"
    if any(tags.get(k) not in (None, "no") for k in ("tunnel", "covered", "indoor")):
        return "tunnel / covered / indoor"
    if tags.get("railway") == "platform" or tags.get("public_transport") == "platform":
        return "railway / bus platform (station lighting)"
    if tags.get("footway") in SKIP_FOOTWAY or tags.get("cycleway") == "crossing":
        return "sidewalk / crossing (lit by the street lamps)"
    if highway not in CLASSES:
        return f"highway={highway} (no class)"
    return None


def number(value) -> float | None:
    import re
    match = re.match(r"^\s*([0-9]+(?:[.,][0-9]+)?)", str(value or ""))
    return float(match.group(1).replace(",", ".")) if match else None


def snap_height(mount: str, height: float | None) -> float:
    heights, default, _, _ = MOUNTS[mount]
    return default if height is None else min(heights, key=lambda h: abs(h - height))


def proto_id(mount: str, height: float) -> str:
    return f"proto_lamp_{mount}_{f'{height:g}'.replace('.', '_')}"


def _box(x0, x1, y0, y1, z0, z1) -> list[list[tuple]]:
    """Six quads, counter-clockwise seen from outside (outward normals)."""
    v = lambda x, y, z: (round(x, 4), round(y, 4), round(z, 4))
    return [
        [v(x0, y0, z0), v(x0, y1, z0), v(x1, y1, z0), v(x1, y0, z0)],
        [v(x0, y0, z1), v(x1, y0, z1), v(x1, y1, z1), v(x0, y1, z1)],
        [v(x0, y0, z0), v(x1, y0, z0), v(x1, y0, z1), v(x0, y0, z1)],
        [v(x1, y1, z0), v(x0, y1, z0), v(x0, y1, z1), v(x1, y1, z1)],
        [v(x0, y1, z0), v(x0, y0, z0), v(x0, y0, z1), v(x0, y1, z1)],
        [v(x1, y0, z0), v(x1, y1, z0), v(x1, y1, z1), v(x1, y0, z1)],
    ]


def prototype(mount: str, height: float) -> dict[str, list]:
    """{'pole': polygons, 'head': polygons} in metres, z up, origin at the foot, the arm along +x."""
    h = height
    if mount == "bent_mast":
        return {"pole": _box(-0.09, 0.09, -0.09, 0.09, 0, h) + _box(0, 1.8, -0.05, 0.05, h - 0.12, h),
                "head": _box(1.25, 2.05, -0.2, 0.2, h - 0.3, h - 0.1)}
    if mount == "straight_mast":
        return {"pole": _box(-0.07, 0.07, -0.07, 0.07, 0, h - 0.5), "head": _box(-0.22, 0.22, -0.22, 0.22, h - 0.5, h)}
    if mount == "bollard":
        return {"pole": _box(-0.1, 0.1, -0.1, 0.1, 0, 0.8), "head": _box(-0.12, 0.12, -0.12, 0.12, 0.8, 1.05)}
    if mount == "suspended":
        return {"pole": [], "head": _box(-0.3, 0.3, -0.3, 0.3, h - 0.3, h)}
    raise ValueError(mount)


def rotation_matrix(azimuth_deg: float | None) -> list[float]:
    """Row-major 4x4 matrix turning the prototype's +x (the arm) to the azimuth (degrees from north)."""
    t = math.radians(90.0 - (90.0 if azimuth_deg is None or azimuth_deg != azimuth_deg else azimuth_deg))
    c, s = math.cos(t), math.sin(t)
    return [c, -s, 0, 0, s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
