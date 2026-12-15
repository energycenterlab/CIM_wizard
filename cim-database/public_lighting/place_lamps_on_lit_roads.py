"""Estimate where Torino's street lamps stand: place lamps along the roads OpenStreetMap tags as lit.

OSM maps only ~830 of Torino's ~94,000-115,000 lamps (see osm_street_lamps.py), but 15,781 road
segments carry lit=yes (or a lighting time). This script puts lamps along those segments at the spacing
the real mapped lamps have, keeps the real ones, and writes one point layer:

  source=osm        a lamp mapped in OSM (its own tags are kept)
  source=estimated  a lamp placed by this script; every est_* value is an assumption, not data

How lamps are placed:
  1. Lit roads: highway ways with lit=* other than "no", inside the Comune di Torino. Left out:
     tunnels, covered and indoor ways (ceiling lights, not street lamps), railway and bus platforms
     (station lighting), crossings, traffic islands and sidewalks mapped as separate footways (the
     street's own lamps light them), and construction.
  2. Spacing per road class (CLASSES) is the median nearest-lamp distance of the real OSM lamps on that
     class (calibrate() prints it): about 27 m on primary and secondary roads, 20-25 m on residential
     streets, about 20 m on footways and cycleways.
  3. One row of lamps per way, on the right of the way's direction, at half the carriageway width +
     0.5 m from its centre line (width from width=*, else lanes x 3.25 m, else a class default; the
     real lamps sit a median 4.5 m from the centre line). Divided roads are two oneway ways in OSM, so
     they get a row on each side. Squares mapped as areas (area=yes) get lamps on their outline.
  4. Lamps are spread evenly along each way, half a spacing from its ends. Ways are processed from
     the most important class down; a lamp is dropped when another lamp, placed or real, is closer than
     0.6 x its class spacing (so a path beside a road does not get a second row).
  5. Height, power, luminous flux and mount are class defaults for LED road lighting (est_*), to give
     a 3D model or an energy estimate something to start from.

  python cim-database/public_lighting/place_lamps_on_lit_roads.py [--refresh] [--preview]

Inputs (in data/; fetched when missing or with --refresh): overpass_lit_roads_geom.json (city boundary
+ lit ways with geometry), overpass_raw.json (the real lamps, from osm_street_lamps.py).
Outputs in data/: torino_lamps_estimated.geojson / .csv, estimated_report.md, and with --preview
two PNG maps (a close-up and the whole city).
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union
from shapely.prepared import prep

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import osm_street_lamps as osl  # noqa: E402

DATA = HERE / "data"
GEOM_FILE = DATA / "overpass_lit_roads_geom.json"
LAMPS_FILE = DATA / "overpass_raw.json"
CRS = 32632   # metres, the CityGML / 3DCityDB CRS of the project

GEOM_QUERY = """[out:json][timeout:600];
area["boundary"="administrative"]["admin_level"="8"]["ref:ISTAT"="{istat}"]->.city;
rel["boundary"="administrative"]["admin_level"="8"]["ref:ISTAT"="{istat}"];
out geom;
way["highway"]["lit"]["lit"!="no"](area.city);
out geom;
"""

# class: (priority, spacing m, default carriageway width m, est height m, est LED power W,
#         est luminous flux lm, est mount). Spacing = median nearest-lamp distance of the real OSM lamps
#         on that class, rounded (30 Nov 2026); classes with few real lamps take the nearest class's value.
C = collections.namedtuple("C", "prio spacing width height power flux mount")
ROAD = "bent_mast"
PATH = "straight_mast"
CLASSES = {
    "motorway":      C(0, 33, 7.0, 12, 120, 15000, ROAD),
    "motorway_link": C(0, 33, 6.5, 12, 120, 15000, ROAD),
    "trunk":         C(1, 28, 7.0, 10, 90, 11000, ROAD),
    "trunk_link":    C(1, 28, 6.5, 10, 90, 11000, ROAD),
    "primary":       C(1, 28, 10.0, 10, 90, 11000, ROAD),
    "primary_link":  C(1, 28, 6.5, 10, 90, 11000, ROAD),
    "secondary":     C(2, 26, 9.0, 9, 70, 8500, ROAD),
    "secondary_link": C(2, 26, 6.5, 9, 70, 8500, ROAD),
    "busway":        C(2, 26, 4.0, 9, 70, 8500, ROAD),
    "tertiary":      C(3, 24, 8.0, 8, 55, 6500, ROAD),
    "tertiary_link": C(3, 24, 6.0, 8, 55, 6500, ROAD),
    "unclassified":  C(4, 24, 6.0, 7, 40, 4800, ROAD),
    "residential":   C(4, 21, 7.0, 7, 40, 4800, ROAD),
    "living_street": C(4, 21, 5.0, 7, 40, 4800, ROAD),
    "service":       C(5, 25, 4.0, 7, 40, 4800, ROAD),
    "pedestrian":    C(6, 20, 4.0, 5, 30, 3500, PATH),
    "cycleway":      C(7, 22, 2.5, 4.5, 25, 2800, PATH),
    "footway":       C(7, 18, 2.5, 4.5, 25, 2800, PATH),
    "path":          C(7, 20, 2.0, 4.5, 25, 2800, PATH),
    "bridleway":     C(7, 20, 2.0, 4.5, 25, 2800, PATH),
    "steps":         C(8, 18, 2.0, 4.5, 25, 2800, PATH),
    "track":         C(8, 25, 3.0, 4.5, 25, 2800, PATH),
}
SKIP_HIGHWAY = {"construction", "proposed", "platform", "bus_stop", "corridor", "elevator", "raceway", "abandoned"}
SKIP_FOOTWAY = {"sidewalk", "crossing", "traffic_island"}
DEDUP = 0.6   # drop a lamp closer than this x spacing to an accepted lamp
LANE_W = 3.25


# ---------------------------------------------------------------------------- inputs
def load_inputs(refresh: bool, istat: str) -> tuple[dict, dict]:
    DATA.mkdir(parents=True, exist_ok=True)
    if refresh or not GEOM_FILE.exists():
        GEOM_FILE.write_text(json.dumps(osl.fetch(GEOM_QUERY.format(istat=istat), osl.ENDPOINTS)))
    if refresh or not LAMPS_FILE.exists():
        raw = osl.fetch(osl.QUERY.format(istat=istat), osl.ENDPOINTS)
        for el in raw.get("elements", []):
            for k in ("user", "uid", "changeset"):
                el.pop(k, None)
        LAMPS_FILE.write_text(json.dumps(raw))
    return json.loads(GEOM_FILE.read_text()), json.loads(LAMPS_FILE.read_text())


def boundary(geom: dict, tr: Transformer):
    rel = next(e for e in geom["elements"] if e["type"] == "relation")
    lines = []
    for m in rel["members"]:
        if m.get("type") == "way" and m.get("role") == "outer" and m.get("geometry"):
            xs, ys = tr.transform([p["lon"] for p in m["geometry"]], [p["lat"] for p in m["geometry"]])
            lines.append(LineString(zip(xs, ys)))
    polys = list(polygonize(unary_union(lines)))
    if not polys:
        raise SystemExit("could not build the city boundary polygon")
    return unary_union(polys)


def number(v: str | None) -> float | None:
    m = re.match(r"^\s*([0-9]+(?:[.,][0-9]+)?)\s*(m)?\s*$", v or "")
    return float(m.group(1).replace(",", ".")) if m else None


def carriageway_width(tags: dict, c: C) -> float:
    w = number(tags.get("width"))
    if w and 1 <= w <= 40:
        return w
    lanes = number(tags.get("lanes"))
    if lanes and 1 <= lanes <= 8:
        return lanes * LANE_W
    return c.width


def why_skipped(tags: dict) -> str | None:
    hw = tags.get("highway")
    if hw in SKIP_HIGHWAY:
        return f"highway={hw}"
    if tags.get("tunnel") not in (None, "no") or tags.get("covered") not in (None, "no") or tags.get("indoor") not in (None, "no"):
        return "tunnel / covered / indoor"
    if tags.get("railway") == "platform" or tags.get("public_transport") == "platform":
        return "railway / bus platforms (station lighting)"
    if tags.get("footway") in SKIP_FOOTWAY or tags.get("cycleway") == "crossing":
        return f"footway={tags.get('footway') or 'crossing'} (lit by the street lamps)"
    if hw not in CLASSES:
        return f"highway={hw} (no class)"
    return None


# ---------------------------------------------------------------------------- calibration
def calibrate(ways, real_xy: np.ndarray) -> dict[str, tuple[int, float]]:
    """Median distance from each real lamp to its nearest real neighbour, by the class of the lit way
    it stands next to (within 25 m): {class: (lamps, median m)}."""
    from shapely.strtree import STRtree
    lines = [w["line"] for w in ways]
    tree = STRtree(lines)
    out = collections.defaultdict(list)
    for i, (x, y) in enumerate(real_xy):
        p = Point(x, y)
        j = tree.nearest(p)
        if lines[j].distance(p) > 25:
            continue
        d = np.hypot(real_xy[:, 0] - x, real_xy[:, 1] - y)
        d[i] = np.inf
        if d.min() < 80:
            out[ways[j]["tags"]["highway"]].append(float(d.min()))
    return {k: (len(v), float(np.median(v))) for k, v in out.items()}


# ---------------------------------------------------------------------------- placement
class Grid:
    """Points in 10 m cells, for 'is there a lamp within r'."""

    def __init__(self, cell: float = 10.0):
        self.cell, self.cells = cell, collections.defaultdict(list)

    def near(self, x: float, y: float, r: float) -> bool:
        c, k = self.cell, int(math.ceil(r / self.cell))
        cx, cy = int(x // c), int(y // c)
        for i in range(cx - k, cx + k + 1):
            for j in range(cy - k, cy + k + 1):
                for px, py in self.cells.get((i, j), ()):
                    if (px - x) ** 2 + (py - y) ** 2 < r * r:
                        return True
        return False

    def add(self, x: float, y: float) -> None:
        self.cells[(int(x // self.cell), int(y // self.cell))].append((x, y))


def positions(line: LineString, spacing: float) -> list[float]:
    n = round(line.length / spacing)
    if n == 0 and line.length >= 0.4 * spacing:
        n = 1
    return [(i + 0.5) * line.length / n for i in range(n)]


def place(ways, real_xy: np.ndarray, city) -> tuple[list[dict], collections.Counter]:
    grid = Grid()
    for x, y in real_xy:
        grid.add(x, y)
    inside = prep(city)
    lamps, dropped = [], collections.Counter()
    for w in sorted(ways, key=lambda w: (CLASSES[w["tags"]["highway"]].prio, w["id"])):
        tags, line = w["tags"], w["line"]
        c = CLASSES[tags["highway"]]
        area = tags.get("area") == "yes" and line.is_closed
        offset = 0.0 if area else carriageway_width(tags, c) / 2 + 0.5
        for k, s in enumerate(positions(line, c.spacing)):
            p = line.interpolate(s)
            a, b = line.interpolate(max(0.0, s - 1.0)), line.interpolate(min(line.length, s + 1.0))
            tx, ty = b.x - a.x, b.y - a.y
            norm = math.hypot(tx, ty) or 1.0
            rx, ry = ty / norm, -tx / norm   # right-hand normal of the way's direction
            x, y = p.x + rx * offset, p.y + ry * offset
            if not inside.contains(Point(x, y)):
                dropped["outside the city"] += 1
                continue
            if grid.near(x, y, DEDUP * c.spacing):
                dropped["another lamp too close"] += 1
                continue
            grid.add(x, y)
            # the arm points from the lamp back to the road centre line
            arm = (math.degrees(math.atan2(-rx, -ry)) + 360) % 360 if offset else None
            lamps.append({"lamp_id": f"est_w{w['id']}_{k}", "source": "estimated", "x": x, "y": y,
                          "osm_way_id": w["id"], "highway": tags["highway"], "lit": tags.get("lit"),
                          "road_name": tags.get("name", ""), "side": "outline" if area else "right",
                          "offset_m": round(offset, 1), "arm_azimuth_deg": None if arm is None else round(arm),
                          "est_spacing_m": c.spacing, "est_height_m": c.height, "est_power_W": c.power,
                          "est_flux_lm": c.flux, "est_mount": c.mount, "est_technology": "LED"})
    return lamps, dropped


# ---------------------------------------------------------------------------- outputs
def write(lamps: list[dict], real: list[dict], to_wgs: Transformer, meta: dict) -> None:
    rows = []
    for r in real:
        rows.append({"lamp_id": f"osm_n{r['id']}", "source": "osm", "x": r["x"], "y": r["y"], "osm_node_id": r["id"],
                     **{f"osm_{k}": v for k, v in r["tags"].items()}})
    rows += lamps
    lon, lat = to_wgs.transform([r["x"] for r in rows], [r["y"] for r in rows])
    feats = []
    for r, lo, la in zip(rows, lon, lat):
        props = {k: v for k, v in r.items() if v is not None and v != ""}
        props["x_32632"], props["y_32632"] = round(props.pop("x"), 2), round(props.pop("y"), 2)
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lo, 7), round(la, 7)]},
                      "properties": props})
    (DATA / "torino_lamps_estimated.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "name": "torino_lamps_estimated", "metadata": meta, "features": feats},
        ensure_ascii=False))
    cols = ["lamp_id", "source", "lon", "lat", "x_32632", "y_32632", "highway", "road_name", "osm_way_id",
            "osm_node_id", "side", "offset_m", "arm_azimuth_deg", "est_spacing_m", "est_height_m", "est_power_W",
            "est_flux_lm", "est_mount", "est_technology", "osm_lamp_mount", "osm_lamp_type", "osm_height", "osm_support"]
    with open(DATA / "torino_lamps_estimated.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for ft in feats:
            p = ft["properties"]
            p = {**p, "lon": ft["geometry"]["coordinates"][0], "lat": ft["geometry"]["coordinates"][1]}
            w.writerow([p.get(k, "") for k in cols])


def report(lamps, real, ways, skipped, dropped, calib, km_by_class) -> str:
    by_cls = collections.Counter(l["highway"] for l in lamps)
    power = sum(l["est_power_W"] for l in lamps) / 1e6
    lines = [
        "# Torino street lamps placed along lit roads",
        "",
        f"Written {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by `place_lamps_on_lit_roads.py` from OpenStreetMap "
        "(© OpenStreetMap contributors, ODbL).",
        "",
        f"- **{len(lamps) + len(real):,} lamps**: {len(real):,} mapped in OSM + {len(lamps):,} estimated.",
        f"- Lit roads used: {len(ways):,} ways, {sum(km_by_class.values()):,.0f} km. Left out: "
        + ", ".join(f"{v:,} {k}" for k, v in skipped.most_common()) + ".",
        f"- Estimated lamps dropped: " + ", ".join(f"{v:,} ({k})" for k, v in dropped.most_common()) + ".",
        f"- Estimated installed power of the placed lamps, at the class defaults: {power:.2f} MW.",
        "- For scale: the real network is about 94,000–115,000 light points, and only 44% of the city's "
        "road segments say whether they are lit, so this is a lower bound.",
        "",
        "| Road class | Lit km | Estimated lamps | Spacing (m) | Real lamps used to calibrate (median spacing) |",
        "|---|---:|---:|---:|---|",
    ]
    for cls, c in sorted(CLASSES.items(), key=lambda kv: (kv[1].prio, kv[0])):
        if not by_cls.get(cls) and not km_by_class.get(cls):
            continue
        cal = calib.get(cls)
        lines.append(f"| `{cls}` | {km_by_class.get(cls, 0):,.1f} | {by_cls.get(cls, 0):,} | {c.spacing} | "
                     + (f"{cal[0]} ({cal[1]:.1f} m)" if cal else "—") + " |")
    lines += ["", "Every `est_*` value (height, power, flux, mount, technology) is a class default, not data."]
    return "\n".join(lines) + "\n"


def preview(lamps, real, ways, city, path_close: Path, path_city: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ex = np.array([[l["x"], l["y"]] for l in lamps])
    rx = np.array([[r["x"], r["y"]] for r in real]) if real else np.empty((0, 2))
    # close-up: 1.2 km around the real lamps' densest spot near the centre (Porta Palazzo area)
    cx, cy = Transformer.from_crs(4326, CRS, always_xy=True).transform(7.6835, 45.0720)
    half = 600
    fig, ax = plt.subplots(figsize=(10, 10), dpi=110)
    for w in ways:
        b = w["line"].bounds
        if b[2] < cx - half or b[0] > cx + half or b[3] < cy - half or b[1] > cy + half:
            continue
        xs, ys = w["line"].xy
        ax.plot(xs, ys, color="#9aa4ad", lw=0.8 if w["tags"]["highway"] in ("footway", "cycleway", "path", "steps") else 1.6,
                zorder=1)
    m = (abs(ex[:, 0] - cx) < half) & (abs(ex[:, 1] - cy) < half)
    ax.scatter(ex[m, 0], ex[m, 1], s=9, c="#f2a516", edgecolors="#7a5200", linewidths=0.3, zorder=3, label=f"estimated ({m.sum()})")
    if len(rx):
        mr = (abs(rx[:, 0] - cx) < half) & (abs(rx[:, 1] - cy) < half)
        ax.scatter(rx[mr, 0], rx[mr, 1], s=14, c="#1f6fd1", edgecolors="white", linewidths=0.4, zorder=4, label=f"mapped in OSM ({mr.sum()})")
    ax.set_xlim(cx - half, cx + half)
    ax.set_ylim(cy - half, cy + half)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.legend(loc="upper right")
    ax.set_title("Street lamps along lit roads, 1.2 km around Porta Palazzo (grey: roads tagged lit)")
    fig.text(0.01, 0.01, "© OpenStreetMap contributors (ODbL); orange lamps are estimates", fontsize=8, color="#555")
    fig.savefig(path_close, bbox_inches="tight")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(10, 10), dpi=110)
    for poly in getattr(city, "geoms", [city]):
        xs, ys = poly.exterior.xy
        ax.plot(xs, ys, color="#444", lw=1)
    hb = ax.hexbin(np.r_[ex[:, 0], rx[:, 0]], np.r_[ex[:, 1], rx[:, 1]], gridsize=70, mincnt=1, cmap="magma_r")
    fig.colorbar(hb, ax=ax, shrink=0.7, label="lamps per cell (~200 m)")
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(f"Torino: {len(ex) + len(rx):,} lamps (OSM + estimated along lit roads)")
    fig.text(0.01, 0.01, "© OpenStreetMap contributors (ODbL); gaps = roads without a lit tag in OSM", fontsize=8, color="#555")
    fig.savefig(path_city, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="download the OSM inputs again")
    ap.add_argument("--istat", default=osl.TORINO_ISTAT)
    ap.add_argument("--preview", action="store_true", help="also draw two PNG maps")
    a = ap.parse_args()

    geom, raw = load_inputs(a.refresh, a.istat)
    to_utm = Transformer.from_crs(4326, CRS, always_xy=True)
    to_wgs = Transformer.from_crs(CRS, 4326, always_xy=True)
    city = boundary(geom, to_utm)

    ways, skipped = [], collections.Counter()
    for e in geom["elements"]:
        if e["type"] != "way" or len(e.get("geometry", [])) < 2:
            continue
        reason = why_skipped(e.get("tags", {}))
        if reason:
            skipped[reason] += 1
            continue
        xs, ys = to_utm.transform([p["lon"] for p in e["geometry"]], [p["lat"] for p in e["geometry"]])
        line = LineString(zip(xs, ys))
        if line.length > 0:
            ways.append({"id": e["id"], "tags": e["tags"], "line": line})
    km = collections.Counter()
    for w in ways:
        km[w["tags"]["highway"]] += w["line"].length / 1000

    real = []
    for el in raw.get("elements", []):
        if el.get("type") == "node":
            x, y = to_utm.transform(el["lon"], el["lat"])
            real.append({"id": el["id"], "x": x, "y": y, "tags": el.get("tags", {})})
    real_xy = np.array([[r["x"], r["y"]] for r in real]) if real else np.empty((0, 2))

    calib = calibrate(ways, real_xy)
    lamps, dropped = place(ways, real_xy, city)
    meta = {"source": "OpenStreetMap contributors, ODbL 1.0", "osm_base": geom.get("osm3s", {}).get("timestamp_osm_base"),
            "method": "place_lamps_on_lit_roads.py: lamps along lit=* roads at calibrated spacing; est_* are class defaults",
            "crs_xy": f"EPSG:{CRS}"}
    write(lamps, real, to_wgs, meta)
    text = report(lamps, real, ways, skipped, dropped, calib, km)
    (DATA / "estimated_report.md").write_text(text, encoding="utf-8")
    print(text)
    if a.preview:
        preview(lamps, real, ways, city, DATA / "lamps_closeup.png", DATA / "lamps_city.png")
        print(f"maps: {DATA / 'lamps_closeup.png'}, {DATA / 'lamps_city.png'}")


if __name__ == "__main__":
    main()
