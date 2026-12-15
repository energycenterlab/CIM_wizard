"""Download Torino's tram tracks, metro line 1 and stop details from OpenStreetMap (Overpass API).

GTFS gives the lines, stops and route shapes, but not the physical tracks, the metro entrances or which stops have
a shelter. This fetches them in one Overpass query:
  - railway=tram ways in the Comune (running tracks; depot yards and sidings are kept but flagged by `service`),
  - railway=subway ways, metro stations and subway entrances in a box around line 1 (it reaches Collegno),
  - bus and tram stops (highway=bus_stop, railway=tram_stop, public_transport=platform) with their shelter,
    bench and ref tags, to match GTT stop codes.

  python cim-database/transit/osm_transit.py [OUT_DIR]          # default data/osm/ next to this script

Writes overpass_transit.json (the raw answer, mapper names removed) and a summary on stdout.
Licence: OSM data is ODbL; credit "© OpenStreetMap contributors".
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "public_lighting"))
import osm_street_lamps as O  # noqa: E402  (fetch with retries, endpoints)

O.USER_AGENT = "cim-osm-transit/1.0 (research script; Overpass, one query per run)"
TORINO_ISTAT = "001272"
METRO_BBOX = "45.00,7.55,45.12,7.72"   # south, west, north, east: Fermi (Collegno) to Bengasi

QUERY = """[out:json][timeout:300];
area["boundary"="administrative"]["admin_level"="8"]["ref:ISTAT"="{istat}"]->.city;
(
  way["railway"="tram"](area.city);
  way["railway"="subway"]({bbox});
  node["railway"="subway_entrance"]({bbox});
  node["station"="subway"]({bbox});
  node["railway"="station"]["subway"="yes"]({bbox});
  node["highway"="bus_stop"](area.city);
  node["railway"="tram_stop"](area.city);
  node["public_transport"="platform"](area.city);
);
out body geom;
"""


def kind(e: dict) -> str:
    t = e.get("tags", {})
    if e["type"] == "way":
        return f"way railway={t.get('railway')}" + (f" service={t['service']}" if t.get("service") else "")
    if t.get("railway") == "subway_entrance":
        return "subway_entrance"
    if t.get("station") == "subway" or t.get("subway") == "yes":
        return "metro station"
    return "stop"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "data/osm"
    out.mkdir(parents=True, exist_ok=True)
    raw = O.fetch(QUERY.format(istat=TORINO_ISTAT, bbox=METRO_BBOX), O.ENDPOINTS)
    for e in raw.get("elements", []):
        for k in ("user", "uid", "changeset"):
            e.pop(k, None)
    (out / "overpass_transit.json").write_text(json.dumps(raw))
    els = raw["elements"]
    print(f"{len(els)} elements -> {out / 'overpass_transit.json'}")
    for k, n in collections.Counter(kind(e) for e in els).most_common():
        print(f"  {n:6d}  {k}")
    stops = [e for e in els if kind(e) == "stop"]
    keys = collections.Counter(k for e in stops for k in e.get("tags", {}))
    print("stop tags (top):", ", ".join(f"{k} {n}" for k, n in keys.most_common(30)))
    for key in ("shelter", "bench", "tactile_paving", "bin"):
        print(f"  {key}:", dict(collections.Counter(e.get("tags", {}).get(key, "-") for e in stops).most_common(5)))


if __name__ == "__main__":
    main()
