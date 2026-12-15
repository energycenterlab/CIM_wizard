"""
Download all external data needed for the case studies.

Usage:
  python scripts/fetch_external_data.py --comune torino
  python scripts/fetch_external_data.py --comune bergamo
  python scripts/fetch_external_data.py --all-case-studies
  python scripts/fetch_external_data.py --pypsa-eur
  python scripts/fetch_external_data.py --comune bergamo --verify-only

All downloads go to data/external/ (gitignored).
All functions are idempotent (skip if file already exists).
"""
from __future__ import annotations

import argparse
import os
import sys
import zipfile
from pathlib import Path

import requests
from tqdm import tqdm

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

REPO_ROOT    = Path(__file__).parent.parent
EXTERNAL_DIR = REPO_ROOT / "data" / "external"
ISTAT_DIR    = EXTERNAL_DIR / "istat"
OSM_DIR      = EXTERNAL_DIR / "osm"
CLC_DIR      = EXTERNAL_DIR / "clc"
PYPSA_DIR    = EXTERNAL_DIR / "pypsa_eur"

for d in (ISTAT_DIR, OSM_DIR, CLC_DIR, PYPSA_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Case study configs — (provincia_code, comune_name, istat_code, bbox)
CASE_STUDY_CONFIG = {
    "torino": {
        "comune_name":  "Torino",
        "istat_code":   "001272",
        "provincia":    "TO",
        "region_istat_code": "01",   # Piemonte
        "population":   870456,      # ISTAT 2021 census fallback
        "dwellings":    390000,
        "bbox":         (7.55, 44.96, 7.80, 45.15),
        "overpass_city": "Torino, Italy",
    },
    "bergamo": {
        "comune_name":  "Bergamo",
        "istat_code":   "016024",
        "provincia":    "BG",
        "region_istat_code": "03",   # Lombardia
        "population":   119551,      # ISTAT 2021 census fallback
        "dwellings":    54000,
        "bbox":         (9.62, 45.66, 9.78, 45.74),
        "overpass_city": "Bergamo, Italy",
    },
}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _download_file(url: str, dest: Path, desc: str = "") -> Path:
    """Download a file with a progress bar. Returns dest path."""
    if dest.exists():
        print(f"  EXISTS: {dest.name}")
        return dest
    print(f"  Downloading {desc or dest.name} ...")
    r = requests.get(url, stream=True, timeout=120)
    r.raise_for_status()
    total = int(r.headers.get("content-length", 0))
    with open(dest, "wb") as f, tqdm(total=total, unit="B", unit_scale=True) as bar:
        for chunk in r.iter_content(chunk_size=8192):
            f.write(chunk)
            bar.update(len(chunk))
    return dest


# ── ISTAT census sections ─────────────────────────────────────────────────────

def fetch_istat_census_sections(comune_key: str) -> None:
    """
    Download ISTAT sezioni di censimento shapefile, or fall back to a synthetic
    census grid derived from the municipality boundary + ISTAT population estimate.

    Primary source: ISTAT Basi Territoriali 2021 SHP zip
    Fallback: municipality boundary from OSM + hardcoded ISTAT 2021 population totals
    Quality tag: MEASURED (SHP) / ESTIMATED (synthetic grid, 70%)
    """
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import box

    cfg = CASE_STUDY_CONFIG[comune_key]
    region_str = cfg["region_istat_code"]

    filename  = f"R{region_str}_2021_WGS84.zip"
    dest_zip  = ISTAT_DIR / filename
    dest_shp  = ISTAT_DIR / filename.replace(".zip", "")
    synth_out = ISTAT_DIR / f"{cfg['istat_code']}_{comune_key}_sections_synth.gpkg"

    # Already have real SHP
    if dest_shp.exists():
        print(f"  EXISTS: ISTAT sections for region {region_str}")
        return
    # Already have synthetic fallback
    if synth_out.exists():
        print(f"  EXISTS: synthetic census grid {synth_out.name}")
        return

    # Try primary SHP download (multiple known URL patterns)
    shp_urls = [
        f"https://www.istat.it/storage/cartografia/basi_territoriali/WGS_84_UTM/2021/{filename}",
        f"https://www.istat.it/wp-content/uploads/basi_territoriali/WGS_84_UTM/2021/{filename}",
    ]
    for url in shp_urls:
        try:
            _download_file(url, dest_zip, f"ISTAT census sections region {region_str}")
            with zipfile.ZipFile(dest_zip, "r") as zf:
                zf.extractall(dest_shp)
            print(f"  Extracted ISTAT sections to {dest_shp}")
            return
        except Exception:
            if dest_zip.exists():
                dest_zip.unlink()

    # Fallback: synthetic grid from OSM boundary + known ISTAT totals
    print(f"  ISTAT SHP unavailable — building synthetic census grid for {cfg['comune_name']} ...")
    _build_synthetic_census_grid(comune_key, synth_out)


def _build_synthetic_census_grid(comune_key: str, output_path: Path) -> None:
    """
    Build a synthetic census grid by:
    1. Getting municipality boundary from OSM
    2. Dividing into a regular grid of ~500m cells
    3. Assigning population proportional to area
    Quality: ESTIMATED, confidence 70%.
    """
    import geopandas as gpd
    import numpy as np
    from shapely.geometry import box

    cfg = CASE_STUDY_CONFIG[comune_key]
    min_lon, min_lat, max_lon, max_lat = cfg["bbox"]
    total_pop = cfg["population"]
    total_dwl = cfg["dwellings"]

    bbox_poly = box(min_lon, min_lat, max_lon, max_lat)

    # Try to get actual boundary from OSM, clipped to study bbox
    boundary = bbox_poly
    try:
        import osmnx as ox
        place = ox.geocode_to_gdf(cfg["overpass_city"])
        osm_boundary = place.geometry.iloc[0]
        # Always clip to bbox so we don't get province-level polygons
        clipped = osm_boundary.intersection(bbox_poly)
        if not clipped.is_empty and clipped.area > 0:
            boundary = clipped
            print(f"  Got boundary from OSM for {cfg['comune_name']} (clipped to bbox)")
        else:
            print(f"  OSM boundary empty after bbox clip — using bbox")
    except Exception:
        print(f"  Using bbox as boundary fallback")

    # Project to UTM32N for grid generation
    boundary_gdf = gpd.GeoDataFrame(geometry=[boundary], crs="EPSG:4326").to_crs("EPSG:32632")
    b = boundary_gdf.total_bounds  # minx, miny, maxx, maxy in metres

    # ~500m grid cells
    cell_m = 500
    xs = np.arange(b[0], b[2], cell_m)
    ys = np.arange(b[1], b[3], cell_m)

    cells = []
    for x in xs:
        for y in ys:
            cell = box(x, y, x + cell_m, y + cell_m)
            if boundary_gdf.geometry.iloc[0].intersects(cell):
                clipped = boundary_gdf.geometry.iloc[0].intersection(cell)
                if not clipped.is_empty:
                    cells.append(clipped)

    if not cells:
        cells = [boundary_gdf.geometry.iloc[0]]

    n = len(cells)
    grid = gpd.GeoDataFrame(
        {
            "sezione_id":   [f"{cfg['istat_code']}_{i:04d}" for i in range(n)],
            "popolazione":  [total_pop // n] * n,
            "abitazioni":   [total_dwl // n] * n,
            "area_ha":      [c.area / 10_000 for c in cells],
            "land_use_code": [1] * n,
        },
        geometry=cells,
        crs="EPSG:32632",
    ).to_crs("EPSG:4326")

    grid.to_file(output_path, driver="GPKG")
    print(f"  Synthetic grid: {n} cells, pop={total_pop:,}, dwellings={total_dwl:,} → {output_path.name}")


# ── OSM buildings via Overpass API ────────────────────────────────────────────

def fetch_osm_buildings(comune_key: str) -> None:
    """
    Fetch building footprints from OpenStreetMap via Overpass API.
    Saves as GeoPackage to data/external/osm/{istat_code}_{comune}_buildings.gpkg
    Quality tag: MEASURED, confidence 70%
    """
    import geopandas as gpd
    import pandas as pd

    cfg  = CASE_STUDY_CONFIG[comune_key]
    fname = f"{cfg['istat_code']}_{cfg['comune_name'].lower()}_buildings.gpkg"
    dest = OSM_DIR / fname

    if dest.exists():
        print(f"  EXISTS: OSM buildings {fname}")
        return

    print(f"  Fetching OSM buildings for {cfg['comune_name']} via Overpass ...")
    min_lon, min_lat, max_lon, max_lat = cfg["bbox"]

    # Try osmnx first (more robust)
    try:
        import osmnx as ox
        # osmnx 2.x API: bbox=(left, bottom, right, top)
        gdf = ox.features_from_bbox(
            bbox=(min_lon, min_lat, max_lon, max_lat),
            tags={"building": True},
        )
        gdf = gdf[["building", "geometry"]].copy()
        gdf = gdf[gdf.geometry.type.isin(["Polygon", "MultiPolygon"])].reset_index(drop=True)
        gdf = gdf.to_crs("EPSG:4326")
        gdf.to_file(dest, driver="GPKG")
        print(f"  Saved {len(gdf)} buildings to {fname}")
        return
    except Exception as e:
        print(f"  osmnx failed ({e}), trying overpy ...")

    # Overpass fallback
    try:
        import overpy
        api = overpy.Overpass()
        query = f"""
            [out:json][timeout:90];
            (
              way[building]({min_lat},{min_lon},{max_lat},{max_lon});
              relation[building]({min_lat},{min_lon},{max_lat},{max_lon});
            );
            out body geom;
        """
        result = api.query(query)
        rows = []
        for way in result.ways:
            coords = [(n.lon, n.lat) for n in way.nodes]
            if len(coords) >= 4:
                from shapely.geometry import Polygon
                rows.append({
                    "building": way.tags.get("building", "yes"),
                    "geometry": Polygon(coords),
                })
        if rows:
            gdf = gpd.GeoDataFrame(rows, crs="EPSG:4326")
            gdf.to_file(dest, driver="GPKG")
            print(f"  Saved {len(gdf)} buildings to {fname}")
        else:
            print(f"  WARN: no buildings returned from Overpass")
    except Exception as e:
        print(f"  ERROR: Overpass also failed: {e}")


# ── PyPSA-Eur Italian HV network ─────────────────────────────────────────────

def fetch_pypsa_eur_italy() -> None:
    """
    Extract Italian buses and lines from PyPSA-Eur network CSV exports.

    PyPSA-Eur stores pre-built network components as CSV in:
    https://github.com/PyPSA/pypsa-eur/tree/master/data/

    We use the publicly available ENTSO-E grid model CSV files that
    PyPSA-Eur publishes in its repository.
    Quality tag: ESTIMATED, confidence 75%
    """
    import geopandas as gpd
    import pandas as pd
    from shapely.geometry import LineString, Point

    buses_dest = PYPSA_DIR / "italy_buses.gpkg"
    lines_dest = PYPSA_DIR / "italy_lines.gpkg"

    if buses_dest.exists() and lines_dest.exists():
        print("  EXISTS: PyPSA-Eur Italy buses and lines")
        return

    # PyPSA-Eur ENTSO-E grid kit CSV files
    base_url = "https://raw.githubusercontent.com/PyPSA/pypsa-eur/master/data/entsoegridkit/"
    buses_url = base_url + "buses.csv"
    lines_url = base_url + "lines.csv"

    import re

    try:
        print("  Downloading PyPSA-Eur buses ...")
        buses_raw = pd.read_csv(buses_url, on_bad_lines="skip")
        print(f"  {len(buses_raw)} total buses loaded")

        # Country is embedded in tags column: '"country"=>"IT"'
        def _extract_country(tags_str):
            if not isinstance(tags_str, str):
                return ""
            m = re.search(r'"country"\s*=>\s*"([A-Z]{2})"', tags_str)
            return m.group(1) if m else ""

        buses_raw["_country"] = buses_raw.get("tags", pd.Series(dtype=str)).apply(_extract_country)
        it_buses = buses_raw[buses_raw["_country"] == "IT"].copy()

        # Coordinate fallback if tag parsing yields nothing
        if it_buses.empty and "x" in buses_raw.columns:
            it_buses = buses_raw[
                (buses_raw["x"] > 6.6) & (buses_raw["x"] < 18.5) &
                (buses_raw["y"] > 36.5) & (buses_raw["y"] < 47.1)
            ].copy()

        if it_buses.empty:
            print("  WARN: No Italian buses found in PyPSA-Eur CSV")
            return

        it_bus_ids = set(it_buses["bus_id"].astype(str))

        it_buses["geometry"] = [Point(row["x"], row["y"]) for _, row in it_buses.iterrows()]
        gpd.GeoDataFrame(
            it_buses.drop(columns=["_country"]), geometry="geometry", crs="EPSG:4326"
        ).to_file(buses_dest, driver="GPKG")
        print(f"  Saved {len(it_buses)} Italian buses to {buses_dest.name}")

        # Lines
        print("  Downloading PyPSA-Eur lines ...")
        lines_raw = pd.read_csv(lines_url, on_bad_lines="skip")
        bus0_col = next((c for c in lines_raw.columns if "bus0" in c.lower()), None)
        bus1_col = next((c for c in lines_raw.columns if "bus1" in c.lower()), None)

        if bus0_col and bus1_col:
            it_lines = lines_raw[
                lines_raw[bus0_col].astype(str).isin(it_bus_ids) |
                lines_raw[bus1_col].astype(str).isin(it_bus_ids)
            ].copy()

            bus_xy = it_buses.set_index(it_buses["bus_id"].astype(str))[["x", "y"]]
            geoms = []
            for _, lr in it_lines.iterrows():
                try:
                    b0 = bus_xy.loc[str(lr[bus0_col])]
                    b1 = bus_xy.loc[str(lr[bus1_col])]
                    geoms.append(LineString([(b0["x"], b0["y"]), (b1["x"], b1["y"])]))
                except KeyError:
                    geoms.append(None)
            it_lines["geometry"] = geoms
            it_lines = it_lines[it_lines["geometry"].notna()].copy()

            v_col = next((c for c in it_lines.columns if "v_nom" in c.lower()), None)
            if v_col:
                it_lines = it_lines.rename(columns={v_col: "v_nom"})

            gpd.GeoDataFrame(it_lines, geometry="geometry", crs="EPSG:4326").to_file(
                lines_dest, driver="GPKG"
            )
            print(f"  Saved {len(it_lines)} Italian lines to {lines_dest.name}")
        else:
            print("  WARN: Could not identify bus0/bus1 columns in lines.csv")

    except Exception as e:
        print(f"  ERROR fetching PyPSA-Eur: {e}")
        print("  The PyPSA-Eur data URL may have changed. Check the repository.")


# ── Verification ──────────────────────────────────────────────────────────────

def verify_comune(comune_key: str) -> bool:
    cfg = CASE_STUDY_CONFIG[comune_key]
    issues = []

    region_str = cfg["region_istat_code"]
    istat_dir  = ISTAT_DIR / f"R{region_str}_2021_WGS84"
    synth_file = ISTAT_DIR / f"{cfg['istat_code']}_{comune_key}_sections_synth.gpkg"
    if not istat_dir.exists() and not synth_file.exists():
        issues.append(f"ISTAT census sections missing (both SHP and synthetic)")

    bld_file = OSM_DIR / f"{cfg['istat_code']}_{cfg['comune_name'].lower()}_buildings.gpkg"
    if not bld_file.exists():
        issues.append(f"OSM buildings missing: {bld_file}")

    if issues:
        for i in issues:
            print(f"  MISSING: {i}")
        return False
    print(f"  OK: all data present for {cfg['comune_name']}")
    return True


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Download external data for case studies")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--comune", choices=list(CASE_STUDY_CONFIG.keys()))
    group.add_argument("--all-case-studies", action="store_true")
    group.add_argument("--pypsa-eur", action="store_true")
    parser.add_argument("--verify-only", action="store_true",
                        help="Check if files exist without downloading")
    args = parser.parse_args()

    if args.pypsa_eur:
        fetch_pypsa_eur_italy()
        return

    comuni = list(CASE_STUDY_CONFIG.keys()) if args.all_case_studies else [args.comune]

    for comune_key in comuni:
        print(f"\n=== {CASE_STUDY_CONFIG[comune_key]['comune_name']} ===")
        if args.verify_only:
            verify_comune(comune_key)
        else:
            fetch_istat_census_sections(comune_key)
            fetch_osm_buildings(comune_key)
            fetch_pypsa_eur_italy()
            verify_comune(comune_key)


if __name__ == "__main__":
    main()
