"""Download Torino's public lights from OpenStreetMap (Overpass API) and report which attributes they have.

What it fetches: every OSM node inside the Comune di Torino (boundary admin_level 8, ref:ISTAT 001272)
tagged as a street light (highway=street_lamp, or the rare man_made=street_lamp / highway=street_light),
plus other mapped light fixtures (light_source=*: floodlights, wall lights, ...). OSM is community data,
not the city's inventory: coverage and tags vary street by street.

What it writes to OUT_DIR (default: data/ next to this script, git-ignored):
  overpass_raw.json          the Overpass answer as received (mapper names removed)
  torino_street_lamps.geojson  one Point per light, all its OSM tags as properties (EPSG:4326)
  torino_street_lamps.csv    the same as a table: id, lon, lat, category, last edit, then one column per tag
  tag_coverage.csv           every tag key: how many lights have it, share, distinct values, top values
  report.md                  the summary: counts, and per attribute group (height, lamp type and
                             technology, power, luminous flux, pole and mount, ...) which keys exist
                             and how many lights carry them
  overpass_lit_roads.json, lit_roads.csv   with --lit-roads: the lit=* tag of the city's roads

  python cim-database/public_lighting/osm_street_lamps.py [OUT_DIR] [--endpoint URL] [--istat 001272] [--lit-roads]
  python cim-database/public_lighting/osm_street_lamps.py --from-raw data/overpass_raw.json   # re-report only

Standard library only. Overpass etiquette: one query, a descriptive User-Agent, retries with back-off
on 429/5xx, and a fallback instance.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENDPOINTS = ["https://overpass-api.de/api/interpreter",
             "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
USER_AGENT = "cim-osm-street-lamps/1.0 (research script; Overpass, one query per run)"
TORINO_ISTAT = "001272"
TORINO_AREA_KM2 = 130.06   # Comune di Torino

QUERY = """[out:json][timeout:300];
area["boundary"="administrative"]["admin_level"="8"]["ref:ISTAT"="{istat}"]->.city;
(
  node["highway"="street_lamp"](area.city);
  node["man_made"="street_lamp"](area.city);
  node["highway"="street_light"](area.city);
  node["light_source"](area.city);
);
out meta;
"""
# Roads say whether they are lit (lit=yes/no/...) far more often than lamps are mapped one by one.
LIT_QUERY = """[out:json][timeout:300];
area["boundary"="administrative"]["admin_level"="8"]["ref:ISTAT"="{istat}"]->.city;
way["highway"]["lit"](area.city);
out tags;
way["highway"](area.city);
out count;
"""

# Attribute groups the report looks for. Keys are the documented OSM ones
# (https://wiki.openstreetmap.org/wiki/Tag:highway=street_lamp) plus common variants; any other key that
# matches the group's pattern is listed too, so nothing mapped is missed.
GROUPS = [
    ("Height", ["height", "light:height", "lamp:height", "mast:height", "lamp_height"],
     r"height"),
    ("Lamp type and technology", ["lamp_type", "light:method", "light_source", "light:colour", "light:count",
                                  "light:shape", "lamp", "lamp_flame", "gas", "model", "manufacturer", "design"],
     r"(^lamp(?!_mount)|light:(method|colour|count|shape|type)|manufacturer|^model|^design)"),
    ("Power (W)", ["light:power", "power", "wattage", "light:wattage", "lamp:power", "power_output"],
     r"(power|watt)"),
    ("Luminous flux (lm)", ["light:lumen", "lumen", "luminous_flux", "light:flux", "light:luminous_flux"],
     r"(lumen|flux)"),
    ("Pole, mount and shape", ["lamp_mount", "support", "pole", "mast", "material", "colour",
                               "light:mount", "mount"],
     r"(mount|mast|pole|support|material|colour|color)"),
    ("Direction and operation", ["light:direction", "direction", "light:lit", "lit", "light:tilt",
                                 "light:characteristic"],
     r"(direction|tilt|light:lit|^lit$|characteristic)"),
    ("Identity", ["ref", "operator", "owner", "start_date", "check_date", "survey:date", "source", "note"],
     r"(^ref|operator|owner|date|^source|^note)"),
]
NUMERIC_KEYS = re.compile(r"(height|power|watt|lumen|flux|count)")


# ---------------------------------------------------------------------------- download
def fetch(query: str, endpoints: list[str]) -> dict:
    body = urllib.parse.urlencode({"data": query}).encode()
    last = None
    for ep in endpoints:
        for attempt in range(4):
            req = urllib.request.Request(ep, data=body, headers={
                "User-Agent": USER_AGENT, "Accept": "application/json",
                "Content-Type": "application/x-www-form-urlencoded"})
            try:
                t0 = time.time()
                with urllib.request.urlopen(req, timeout=360) as r:
                    data = json.load(r)
                print(f"{ep}: {len(data.get('elements', []))} elements in {time.time() - t0:.0f} s", file=sys.stderr)
                return data
            except urllib.error.HTTPError as e:
                last = f"{ep}: HTTP {e.code} {e.reason}"
                if e.code not in (429, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
                last = f"{ep}: {e}"
            wait = 15 * (attempt + 1)
            print(f"{last}; retrying in {wait} s", file=sys.stderr)
            time.sleep(wait)
    raise SystemExit(f"Overpass failed: {last}")


def category(tags: dict) -> str:
    if tags.get("highway") in ("street_lamp", "street_light") or tags.get("man_made") == "street_lamp":
        return "street_lamp"
    return "other_light"  # light_source=* only: floodlights, wall lights, ...


# ---------------------------------------------------------------------------- write
def write_outputs(raw: dict, out: Path) -> list[dict]:
    lights = []
    for el in raw.get("elements", []):
        if el.get("type") != "node":
            continue
        tags = el.get("tags", {})
        lights.append({"id": el["id"], "lon": el["lon"], "lat": el["lat"], "version": el.get("version"),
                       "timestamp": el.get("timestamp"), "category": category(tags), "tags": tags})
    lights.sort(key=lambda r: r["id"])

    features = [{"type": "Feature", "id": f"node/{r['id']}",
                 "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                 "properties": {"osm_id": r["id"], "osm_version": r["version"], "osm_timestamp": r["timestamp"],
                                "category": r["category"], **r["tags"]}} for r in lights]
    (out / "torino_street_lamps.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "name": "torino_street_lamps",
         "metadata": {"source": "OpenStreetMap contributors, ODbL 1.0 (https://www.openstreetmap.org/copyright)",
                      "osm_base": raw.get("osm3s", {}).get("timestamp_osm_base")},
         "features": features}, ensure_ascii=False))

    keys = collections.Counter(k for r in lights for k in r["tags"])
    cols = [k for k, _ in keys.most_common()]
    with open(out / "torino_street_lamps.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["osm_id", "lon", "lat", "category", "osm_timestamp"] + cols)
        for r in lights:
            w.writerow([r["id"], r["lon"], r["lat"], r["category"], r["timestamp"]] + [r["tags"].get(k, "") for k in cols])
    return lights


def coverage(lights: list[dict]) -> list[dict]:
    n = len(lights) or 1
    vals = collections.defaultdict(collections.Counter)
    for r in lights:
        for k, v in r["tags"].items():
            vals[k][v] += 1
    rows = []
    for k, c in sorted(vals.items(), key=lambda kv: -sum(kv[1].values())):
        count = sum(c.values())
        rows.append({"key": k, "lights": count, "share_pct": round(100 * count / n, 2), "distinct_values": len(c),
                     "top_values": "; ".join(f"{v} ({m})" for v, m in c.most_common(8))})
    return rows


def numeric_summary(values: list[str]) -> str:
    nums = []
    for v in values:
        m = re.match(r"^\s*([0-9]+(?:[.,][0-9]+)?)", v)
        if m:
            nums.append(float(m.group(1).replace(",", ".")))
    if not nums:
        return ""
    nums.sort()
    return (f"{len(nums)} numeric, min {nums[0]:g}, median {nums[len(nums) // 2]:g}, max {nums[-1]:g}")


def report(lights: list[dict], raw: dict, out: Path) -> str:
    cov = coverage(lights)
    by_key = {r["key"]: r for r in cov}
    with open(out / "tag_coverage.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cov[0]) if cov else ["key"])
        w.writeheader()
        w.writerows(cov)

    lamps = [r for r in lights if r["category"] == "street_lamp"]
    others = [r for r in lights if r["category"] == "other_light"]
    years = collections.Counter((r["timestamp"] or "")[:4] for r in lamps)
    untagged = sum(1 for r in lamps if set(r["tags"]) <= {"highway", "man_made"})
    base = raw.get("osm3s", {}).get("timestamp_osm_base", "?")
    lines = [
        "# Torino public lights in OpenStreetMap",
        "",
        f"Data: OpenStreetMap contributors (ODbL), Overpass snapshot {base}; Comune di Torino (ISTAT {TORINO_ISTAT}).",
        f"Report written {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by `osm_street_lamps.py`.",
        "",
        "## Counts",
        "",
        f"- **Street lamps** (`highway=street_lamp` and variants): **{len(lamps):,}**, "
        f"about {len(lamps) / TORINO_AREA_KM2:.0f} per km².",
        f"- **Other mapped light fixtures** (`light_source=*` only): {len(others):,}.",
        f"- Street lamps with no tag beyond `highway=street_lamp`: {untagged:,} "
        f"({100 * untagged / (len(lamps) or 1):.0f}%).",
        "- For scale: the city network has roughly 94,000–115,000 light points (Wikipedia and MuseoTorino).",
        "- Last edit of the street lamps, by year: " + ", ".join(f"{y} {n}" for y, n in sorted(years.items()) if y) + ".",
        "",
        "## Attributes by group (share of street lamps)",
        "",
    ]
    lamp_vals = collections.defaultdict(list)
    for r in lamps:
        for k, v in r["tags"].items():
            lamp_vals[k].append(v)
    n = len(lamps) or 1
    for title, known, pattern in GROUPS:
        found = [k for k in known if k in lamp_vals]
        found += sorted(k for k in lamp_vals if re.search(pattern, k) and k not in found
                        and k not in ("highway", "man_made"))
        lines.append(f"### {title}")
        lines.append("")
        if not found:
            lines.append(f"No street lamp has any of: {', '.join('`' + k + '`' for k in known)}.")
            lines.append("")
            continue
        lines.append("| Key | Lamps | Share | Values |")
        lines.append("|---|---:|---:|---|")
        for k in found:
            c = collections.Counter(lamp_vals[k])
            top = "; ".join(f"{v} ({m})" for v, m in c.most_common(6))
            if NUMERIC_KEYS.search(k):
                s = numeric_summary(lamp_vals[k])
                top = (s + " · " if s else "") + top
            lines.append(f"| `{k}` | {len(lamp_vals[k]):,} | {100 * len(lamp_vals[k]) / n:.1f}% | {top} |")
        missing = [k for k in known if k not in lamp_vals]
        if missing:
            lines.append("")
            lines.append("Not used on any street lamp: " + ", ".join(f"`{k}`" for k in missing) + ".")
        lines.append("")
    lines += ["## All keys on street lamps", "", "| Key | Lamps | Share |", "|---|---:|---:|"]
    for k, vs in sorted(lamp_vals.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| `{k}` | {len(vs):,} | {100 * len(vs) / n:.1f}% |")
    lines.append("")
    if others:
        oc = collections.Counter(r["tags"].get("light_source", "?") for r in others)
        lines += ["## Other light fixtures (`light_source=*`)", "",
                  ", ".join(f"{v} {m}" for v, m in oc.most_common()) + ".", ""]
    lines += lit_roads_section(out)
    text = "\n".join(lines)
    (out / "report.md").write_text(text, encoding="utf-8")
    return text


def lit_roads_section(out: Path) -> list[str]:
    """Report section from overpass_lit_roads.json, if --lit-roads saved one."""
    path = out / "overpass_lit_roads.json"
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    ways = [e for e in raw.get("elements", []) if e.get("type") == "way"]
    total = next((int(e["tags"]["ways"]) for e in raw["elements"] if e.get("type") == "count"), 0)
    lit = collections.Counter(w["tags"].get("lit") for w in ways)
    by_class = collections.defaultdict(collections.Counter)
    for w in ways:
        by_class[w["tags"].get("highway")][w["tags"].get("lit")] += 1
    with open(out / "lit_roads.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["highway", "lit", "ways"])
        for hw, c in sorted(by_class.items(), key=lambda kv: -sum(kv[1].values())):
            for v, m in c.most_common():
                w.writerow([hw, v, m])
    lines = ["## Roads tagged `lit=*`", "",
             f"{len(ways):,} of {total:,} highway ways ({100 * len(ways) / (total or 1):.0f}%) say whether they are lit: "
             + ", ".join(f"`{v}` {m:,}" for v, m in lit.most_common()) + ".", "",
             "| Road class | Ways with `lit` | `lit=yes` |", "|---|---:|---:|"]
    for hw, c in sorted(by_class.items(), key=lambda kv: -sum(kv[1].values()))[:12]:
        lines.append(f"| `{hw}` | {sum(c.values()):,} | {c.get('yes', 0):,} |")
    return lines + [""]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", type=Path, default=HERE / "data", help="output folder (default: data/)")
    ap.add_argument("--endpoint", help="Overpass interpreter URL (default: overpass-api.de, then a mirror)")
    ap.add_argument("--istat", default=TORINO_ISTAT, help="ISTAT code of the comune (default Torino 001272)")
    ap.add_argument("--from-raw", type=Path, help="skip the download: re-read a saved overpass_raw.json")
    ap.add_argument("--lit-roads", action="store_true",
                    help="also fetch the roads' lit=* tags (a second query) and add them to the report")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    endpoints = [a.endpoint] if a.endpoint else ENDPOINTS
    if a.from_raw:
        raw = json.loads(a.from_raw.read_text(encoding="utf-8"))
    else:
        raw = fetch(QUERY.format(istat=a.istat), endpoints)
        for el in raw.get("elements", []):   # keep edit dates, drop mapper names and ids
            el.pop("user", None)
            el.pop("uid", None)
            el.pop("changeset", None)
        (a.out / "overpass_raw.json").write_text(json.dumps(raw, ensure_ascii=False))
    if a.lit_roads:
        time.sleep(5)  # be gentle with the shared instance between the two queries
        lit = fetch(LIT_QUERY.format(istat=a.istat), endpoints)
        (a.out / "overpass_lit_roads.json").write_text(json.dumps(lit, ensure_ascii=False))
    if not raw.get("elements"):
        raise SystemExit(f"no lights found for ISTAT {a.istat} (remark: {raw.get('remark', '-')})")
    lights = write_outputs(raw, a.out)
    print(report(lights, raw, a.out))
    print(f"\nwritten to {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
