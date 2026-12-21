import collections
import math

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Point
from shapely.prepared import prep

from ._street_lamps import CLASSES, DEDUP, LANE_W, MOUNTS, OSM_MOUNT, number, proto_id, snap_height


class _Grid:
    """Points in 10 m cells, for 'is there a lamp within r'."""

    def __init__(self, cell: float = 10.0):
        self.cell, self.cells = cell, collections.defaultdict(list)

    def near(self, x: float, y: float, r: float) -> bool:
        k = int(math.ceil(r / self.cell))
        cx, cy = int(x // self.cell), int(y // self.cell)
        for i in range(cx - k, cx + k + 1):
            for j in range(cy - k, cy + k + 1):
                for px, py in self.cells.get((i, j), ()):
                    if (px - x) ** 2 + (py - y) ** 2 < r * r:
                        return True
        return False

    def add(self, x: float, y: float) -> None:
        self.cells[(int(x // self.cell), int(y // self.cell))].append((x, y))


def _carriageway_width(road, road_class) -> float:
    width = number(road.width)
    if width and 1 <= width <= 40:
        return width
    lanes = number(road.lanes)
    if lanes and 1 <= lanes <= 8:
        return lanes * LANE_W
    return road_class.width


def _positions(line, spacing: float) -> list[float]:
    n = round(line.length / spacing)
    if n == 0 and line.length >= 0.4 * spacing:
        n = 1
    return [(i + 0.5) * line.length / n for i in range(n)]


def _osm_row(lamp, lines, tree) -> dict:
    mount_tag = lamp.osm_lamp_mount or ""
    mount = OSM_MOUNT.get(mount_tag, "suspended" if lamp.osm_support == "wire" else "straight_mast")
    height = number(lamp.osm_height)
    estimated = ["power_W", "luminous_flux_lm"] + ([] if height else ["height_m"]) + ([] if mount_tag else ["mount"])
    azimuth = None
    if len(lines):
        point = Point(lamp.x_32632, lamp.y_32632)
        line = lines[tree.nearest(point)]
        if line.distance(point) <= 30:
            foot = line.interpolate(line.project(point))
            if foot.distance(point) > 0.3:   # the arm points to the nearest lit road
                azimuth = (math.degrees(math.atan2(foot.x - point.x, foot.y - point.y)) + 360) % 360
    _, _, power, flux = MOUNTS[mount]
    return {"lamp_id": f"osm_n{lamp.osm_node_id}", "source": "osm", "x_32632": lamp.x_32632, "y_32632": lamp.y_32632,
            "osm_ref": f"node/{lamp.osm_node_id}", "highway": "", "road_name": "", "mount": mount,
            "height_m": snap_height(mount, height), "power_W": float(power), "luminous_flux_lm": float(flux),
            "azimuth_deg": azimuth, "offset_m": np.nan, "estimated": ",".join(estimated)}


def place_street_lamps(
    lit_roads: gpd.GeoDataFrame,
    osm_lamps: gpd.GeoDataFrame,
    boundary=None,
    bbox_32632: tuple[float, float, float, float] | None = None,
) -> gpd.GeoDataFrame:
    """Street lamps: the ones mapped in OSM plus estimated ones along every lit road.

    Each lit way gets one row of lamps on the right of its direction, at half the carriageway width
    + 0.5 m from its centre line (width tag, else lanes x 3.25 m, else the class default), evenly
    spaced at its road class's spacing, half a spacing from its ends. Squares mapped as areas get
    lamps on their outline. Ways go from the most important class down; a lamp is dropped when another
    (placed or real) is closer than 0.6 x its spacing. Estimated lamps carry class defaults for
    height, mount, LED power and luminous flux (`estimated` lists what is assumed). The arm points
    back to the road (`azimuth_deg`); a real lamp's arm points to the nearest lit road.
    `boundary` drops lamps outside the city; `bbox_32632` keeps only the lamps inside the box.
    Columns: lamp_id, source (osm | estimated), x_32632, y_32632, osm_ref, highway, road_name, mount,
    height_m, power_W, luminous_flux_lm, azimuth_deg, offset_m, estimated, proto_id, geometry.
    """
    grid = _Grid()
    for x, y in zip(osm_lamps["x_32632"], osm_lamps["y_32632"]):
        grid.add(x, y)
    inside = prep(boundary) if boundary is not None else None

    rows = []
    order = sorted(lit_roads.itertuples(index=False), key=lambda r: (CLASSES[r.highway].prio, r.osm_way_id))
    for road in order:
        road_class = CLASSES[road.highway]
        line = road.geometry
        area = bool(road.area) and line.is_closed
        offset = 0.0 if area else _carriageway_width(road, road_class) / 2 + 0.5
        for k, s in enumerate(_positions(line, road_class.spacing)):
            p = line.interpolate(s)
            a, b = line.interpolate(max(0.0, s - 1.0)), line.interpolate(min(line.length, s + 1.0))
            tx, ty = b.x - a.x, b.y - a.y
            norm = math.hypot(tx, ty) or 1.0
            rx, ry = ty / norm, -tx / norm          # right-hand normal of the way's direction
            x, y = p.x + rx * offset, p.y + ry * offset
            if inside is not None and not inside.contains(Point(x, y)):
                continue
            if grid.near(x, y, DEDUP * road_class.spacing):
                continue
            grid.add(x, y)
            arm = (math.degrees(math.atan2(-rx, -ry)) + 360) % 360 if offset else None
            rows.append({"lamp_id": f"est_w{road.osm_way_id}_{k}", "source": "estimated", "x_32632": x, "y_32632": y,
                         "osm_ref": f"way/{road.osm_way_id}", "highway": road.highway, "road_name": road.road_name,
                         "mount": road_class.mount, "height_m": snap_height(road_class.mount, road_class.height),
                         "power_W": float(road_class.power), "luminous_flux_lm": float(road_class.flux),
                         "azimuth_deg": arm, "offset_m": round(offset, 1),
                         "estimated": "position,mount,height_m,power_W,luminous_flux_lm"})

    lines = lit_roads.geometry.to_numpy()
    tree = shapely.STRtree(lines)
    rows += [_osm_row(lamp, lines, tree) for lamp in osm_lamps.itertuples(index=False)]
    lamps = pd.DataFrame(rows)
    lamps["proto_id"] = [proto_id(m, h) for m, h in zip(lamps["mount"], lamps["height_m"])]
    lamps = gpd.GeoDataFrame(lamps, geometry=gpd.points_from_xy(lamps["x_32632"], lamps["y_32632"]), crs="EPSG:32632")
    if bbox_32632 is not None:
        x0, y0, x1, y1 = bbox_32632
        lamps = lamps.cx[x0:x1, y0:y1]
    return lamps.reset_index(drop=True)
