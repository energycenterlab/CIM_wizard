"""
OSM ingestor — downloads power infrastructure from OpenStreetMap via osmnx/Overpass.

Fetches all power=* features for a named region, splits by entity type,
and normalizes OSM tags to the raw.* table schema.

Downloads are cached in cache/osm/ as GeoPackage files to avoid
hitting the Overpass API on repeated runs. Delete the cache file to force
a fresh download.
"""
from __future__ import annotations

import os
import re
import sys
import warnings
from pathlib import Path
from typing import Optional

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import MultiLineString, MultiPolygon, Point, Polygon

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from scripts.ingest.base_ingestor import BaseIngestor

CACHE_DIR = Path(__file__).parent.parent.parent / "cache" / "osm"

# ── OSM power tag buckets ──────────────────────────────────────────────────────
_LINE_TAGS       = {"line", "minor_line", "cable"}
_SUBSTATION_TAGS = {"substation", "sub_station"}
_GENERATION_TAGS = {"generator", "plant"}
_SUPPORT_TAGS    = {"tower", "pole"}
_TRAFO_TAGS      = {"transformer"}

# ── Type mappings (aligned with powergrid/constants.py) ───────────────────────

# OSM power tag → line_type (LINE_TYPES: 0=Overhead, 1=Underground)
_LINE_TYPE = {"line": 0, "minor_line": 0, "cable": 1}

# OSM power tag → power_line_type (POWER_LINE_TYPES: 0=Transmission, 1=Distribution, 2=Service)
_POWER_LINE_TYPE = {"line": 0, "minor_line": 1, "cable": 1}

# OSM substation tag → substation_type (SUBSTATION_TYPES: 1=Transmission,2=Industrial,3=Traction,4=Distribution)
_SUBSTATION_TYPE = {
    "transmission": 1, "industrial": 2, "traction": 3,
    "distribution": 4, "minor_distribution": 4,
}

# OSM generator:source → power_plant_type (PLANT_TYPES: 0=Thermal,1=Solar,2=Wind,3=Hydro,4=Nuclear,5=Biomass)
_PLANT_TYPE = {
    "coal": 0, "gas": 0, "oil": 0, "diesel": 0, "geothermal": 0,
    "nuclear": 4,
    "solar": 1, "photovoltaic": 1,
    "wind": 2,
    "hydro": 3, "water": 3,
    "biomass": 5, "biogas": 5, "waste": 5,
}

# OSM power tag → support_type (SUPPORT_TYPES: 0=Pylon/Tower, 1=Pole)
_SUPPORT_TYPE = {"tower": 0, "pole": 1}


# ── Tag parsing helpers ────────────────────────────────────────────────────────

def _str(val) -> Optional[str]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    s = str(val).strip()
    return s or None


def _int(val) -> Optional[int]:
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None


def _voltage_kv(raw) -> Optional[float]:
    """Parse OSM voltage (volts, possibly 'A;B;C') → max value in kV."""
    s = _str(raw)
    if not s:
        return None
    vals = []
    for part in re.split(r"[;,|/]", s):
        m = re.match(r"^([\d.]+)\s*(?:kV|kv|KV)?$", part.strip())
        if m:
            v = float(m.group(1))
            vals.append(v / 1000.0 if v > 1000 else v)
    return max(vals) if vals else None


def _power_kw(raw) -> Optional[float]:
    """Parse generator:output:electricity (e.g. '20 MW', '500 kW', '500000') → kW."""
    s = _str(raw)
    if not s:
        return None
    m = re.match(r"^([\d.,]+)\s*(MW|GW|KW|W)?$", s.upper())
    if not m:
        return None
    val = float(m.group(1).replace(",", "."))
    unit = m.group(2) or "W"
    return {"W": val / 1000, "KW": val, "MW": val * 1_000, "GW": val * 1_000_000}.get(unit)


def _to_multiline(geom) -> Optional[MultiLineString]:
    if geom is None or geom.is_empty:
        return None
    t = geom.geom_type
    if t == "MultiLineString":
        return geom
    if t == "LineString":
        return MultiLineString([geom])
    # Closed way (polygon digitised as a line) — treat boundary as a ring
    if t in ("Polygon", "MultiPolygon"):
        return MultiLineString([geom.exterior])
    return None


def _to_point(geom) -> Optional[Point]:
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type == "Point":
        return geom
    return geom.centroid


# ── Ingestor ──────────────────────────────────────────────────────────────────

class OsmIngestor(BaseIngestor):

    @property
    def source_name(self) -> str:
        return "osm"

    # ── fetch ──────────────────────────────────────────────────────────────────

    def fetch(self, region_name: str) -> dict[str, gpd.GeoDataFrame]:
        """
        Download all power=* features for region_name via Overpass API.
        Results cached as GeoPackage in cache/osm/; delete to force re-download.
        """
        import osmnx as ox

        cache_key = re.sub(r"[^a-z0-9]+", "_", region_name.lower()).strip("_")
        cache_path = CACHE_DIR / f"{cache_key}_power.gpkg"
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

        if cache_path.exists():
            print(f"  Cache hit: {cache_path.name}")
            gdf = gpd.read_file(cache_path)
            return {"raw": gdf}

        print(f"  Querying Overpass for '{region_name}' (timeout=300s) …")
        ox.settings.timeout = 300
        ox.settings.log_console = False

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            gdf = ox.features_from_place(region_name, tags={"power": True})

        gdf = gdf.reset_index().to_crs("EPSG:4326")
        gdf.to_file(cache_path, driver="GPKG")
        print(f"  Downloaded {len(gdf):,} features → cached to {cache_path.name}")
        return {"raw": gdf}

    # ── normalize ──────────────────────────────────────────────────────────────

    def normalize(
        self,
        raw: dict[str, gpd.GeoDataFrame],
        region_name: str,
    ) -> dict[str, gpd.GeoDataFrame]:
        gdf = raw["raw"].copy()

        if "power" not in gdf.columns:
            print("  WARN: no 'power' column — cannot normalize OSM data")
            return {}

        lines, subs, gen, sup, trafo = [], [], [], [], []

        for _, row in gdf.iterrows():
            pv = _str(row.get("power"))
            if not pv:
                continue
            geom = row.get("geometry")
            if geom is None or (hasattr(geom, "is_empty") and geom.is_empty):
                continue

            src_id = str(row.get("osmid", row.get("id", "")))

            # ── Lines ──────────────────────────────────────────────────────
            if pv in _LINE_TAGS:
                ml = _to_multiline(geom)
                if ml is None:
                    continue
                lines.append({
                    "source":          "osm",
                    "source_id":       src_id,
                    "area_fetched":    region_name,
                    "name":            _str(row.get("name")),
                    "operator":        _str(row.get("operator")),
                    "voltage":         _voltage_kv(row.get("voltage")),
                    "line_type":       _LINE_TYPE.get(pv, -100),
                    "power_line_type": _POWER_LINE_TYPE.get(pv, -100),
                    "circuits":        _int(row.get("circuits")),
                    "cables":          _int(row.get("cables")),
                    "geometry":        ml,
                })

            # ── Substations ────────────────────────────────────────────────
            elif pv in _SUBSTATION_TAGS:
                pt = _to_point(geom)
                if pt is None:
                    continue
                sub_tag = _str(row.get("substation")) or ""
                subs.append({
                    "source":         "osm",
                    "source_id":      src_id,
                    "area_fetched":   region_name,
                    "name":           _str(row.get("name")),
                    "operator":       _str(row.get("operator")),
                    "voltage":        _voltage_kv(row.get("voltage")),
                    "substation_type": _SUBSTATION_TYPE.get(sub_tag.lower(), -100),
                    "node_type":      sub_tag or None,
                    "geometry":       pt,
                })

            # ── Generation ─────────────────────────────────────────────────
            elif pv in _GENERATION_TAGS:
                pt = _to_point(geom)
                if pt is None:
                    continue
                gen_src = _str(row.get("generator:source")) or ""
                gen.append({
                    "source":           "osm",
                    "source_id":        src_id,
                    "area_fetched":     region_name,
                    "name":             _str(row.get("name")),
                    "operator":         _str(row.get("operator")),
                    "power_plant_type": _PLANT_TYPE.get(gen_src.lower(), -100),
                    "power_kw":         _power_kw(row.get("generator:output:electricity")),
                    "geometry":         pt,
                })

            # ── Supports ───────────────────────────────────────────────────
            elif pv in _SUPPORT_TAGS:
                if geom.geom_type != "Point":
                    continue
                sup.append({
                    "source":       "osm",
                    "source_id":    src_id,
                    "area_fetched": region_name,
                    "support_type": _SUPPORT_TYPE.get(pv, -100),
                    "material":     _str(row.get("material")),
                    "height":       _int(row.get("height")),
                    "geometry":     geom,
                })

            # ── Transformers ───────────────────────────────────────────────
            elif pv in _TRAFO_TAGS:
                pt = _to_point(geom)
                if pt is None:
                    continue
                voltages = [
                    _voltage_kv(row.get("voltage")),
                    _voltage_kv(row.get("primary_voltage")),
                    _voltage_kv(row.get("secondary_voltage")),
                ]
                voltages = [v for v in voltages if v is not None]
                trafo.append({
                    "source":            "osm",
                    "source_id":         src_id,
                    "area_fetched":      region_name,
                    "operator":          _str(row.get("operator")),
                    "primary_voltage":   max(voltages) if voltages else None,
                    "secondary_voltage": min(voltages) if len(voltages) >= 2 else None,
                    "geometry":          pt,
                })

        def _gdf(rows) -> gpd.GeoDataFrame:
            if not rows:
                return gpd.GeoDataFrame(crs="EPSG:4326")
            return gpd.GeoDataFrame(rows, crs="EPSG:4326")

        result = {
            "power_lines":        _gdf(lines),
            "power_substations":  _gdf(subs),
            "power_generation":   _gdf(gen),
            "power_supports":     _gdf(sup),
            "power_transformers": _gdf(trafo),
        }

        for k, v in result.items():
            print(f"  normalized {k}: {len(v):,} features")

        return result
