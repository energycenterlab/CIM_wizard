"""
Study area assembly for a target Italian comune.

get_study_area() is the single entry point for both case studies.
It assembles all spatial inputs and logs quality records for each source.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Optional

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from powergrid.db import get_engine, run_query
from powergrid.quality import QualityRecord, QualityTag, log_quality_bulk

EXTERNAL_DATA_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "data", "external"
)


@dataclass
class StudyArea:
    comune_name: str
    istat_code: str           # 6-digit ISTAT comune code
    area_id: str              # e.g. 'ITA_001_TORINO' or 'ITA_003_BERGAMO'
    bbox: tuple               # (min_lon, min_lat, max_lon, max_lat)

    boundary: Optional[object] = None          # Shapely Polygon
    census_sections: Optional[gpd.GeoDataFrame] = None
    hv_substations: Optional[gpd.GeoDataFrame] = None
    hv_lines: Optional[gpd.GeoDataFrame] = None
    buildings: Optional[gpd.GeoDataFrame] = None

    total_population: int = 0
    total_dwellings: int = 0

    # Quality metadata for the HV backbone
    hv_backbone_source: str = ""
    hv_backbone_tag: str = ""
    hv_backbone_confidence: float = 0.0

    quality_records: list = field(default_factory=list)


# ── Pre-defined case study areas ─────────────────────────────────────────────
CASE_STUDIES = {
    "torino": {
        "comune_name": "Torino",
        "istat_code":  "001272",
        "area_id":     "ITA_001_TORINO",
        "bbox":        (7.55, 44.96, 7.80, 45.15),
    },
    "bergamo": {
        "comune_name": "Bergamo",
        "istat_code":  "016024",
        "area_id":     "ITA_003_BERGAMO",
        "bbox":        (9.62, 45.66, 9.78, 45.74),
    },
}


def get_study_area(
    case_study_key: str,
    conn=None,
    fetch_buildings: bool = True,
    fetch_lines: bool = True,
) -> StudyArea:
    """
    Assemble a StudyArea for a pre-defined case study.

    Fetches in order:
    1. Census sections from local ISTAT file (data/external/istat/)
    2. HV substations from PostGIS DB (bbox query)
    3. HV lines from PostGIS DB (bbox query)
    4. OSM buildings from local file (data/external/osm/)
    Falls back gracefully if any source is unavailable.
    """
    if case_study_key.lower() not in CASE_STUDIES:
        raise ValueError(
            f"Unknown case study '{case_study_key}'. "
            f"Available: {list(CASE_STUDIES.keys())}"
        )

    cfg = CASE_STUDIES[case_study_key.lower()]
    area = StudyArea(
        comune_name=cfg["comune_name"],
        istat_code=cfg["istat_code"],
        area_id=cfg["area_id"],
        bbox=cfg["bbox"],
    )

    qr: list[QualityRecord] = []

    # 1. Census sections
    area.census_sections, pop_records = _load_census_sections(area)
    qr.extend(pop_records)

    # 2. HV substations (from DB, with PyPSA fallback)
    area.hv_substations, sub_records = _load_hv_substations(area, conn)
    qr.extend(sub_records)

    # 3. HV lines
    if fetch_lines:
        area.hv_lines, line_records = _load_hv_lines(area, conn)
        qr.extend(line_records)

    # 4. Buildings
    if fetch_buildings:
        area.buildings, bld_records = _load_buildings(area)
        qr.extend(bld_records)

    # Totals from census
    if area.census_sections is not None and not area.census_sections.empty:
        area.total_population = int(area.census_sections["popolazione"].sum())
        area.total_dwellings  = int(area.census_sections["abitazioni"].sum())

    area.quality_records = qr

    if conn:
        log_quality_bulk(conn, qr)

    _print_summary(area)
    return area


# ── Private loaders ───────────────────────────────────────────────────────────

def _load_census_sections(area: StudyArea) -> tuple[Optional[gpd.GeoDataFrame], list]:
    """Load ISTAT census sections from data/external/istat/."""
    istat_dir = os.path.join(EXTERNAL_DATA_DIR, "istat")
    candidates = []
    if os.path.isdir(istat_dir):
        candidates = [
            f for f in os.listdir(istat_dir)
            if area.istat_code[:3] in f or area.comune_name.lower() in f.lower()
        ]

    if not candidates:
        print(f"  WARN [{area.comune_name}]: no ISTAT census file found in {istat_dir}")
        print("  Run: python scripts/fetch_external_data.py to download.")
        return None, []

    path = os.path.join(istat_dir, candidates[0])
    gdf = gpd.read_file(path).to_crs("EPSG:4326")
    bbox_geom = box(*area.bbox)
    gdf = gdf[gdf.intersects(bbox_geom)].copy()

    # Normalise column names
    col_map = {}
    for col in gdf.columns:
        lc = col.lower()
        if lc in ("p1", "pop", "popolazione", "tot_res"): col_map[col] = "popolazione"
        elif lc in ("a1", "abi", "abitazioni", "abitaz"):  col_map[col] = "abitazioni"
        elif lc in ("sez2011", "sez_id", "sezione_id", "sez"):  col_map[col] = "sezione_id"
        elif lc in ("sup_km2", "area_km2", "area_ha"):     col_map[col] = "area_ha"
    gdf = gdf.rename(columns=col_map)

    if "sezione_id" not in gdf.columns:
        gdf["sezione_id"] = [f"{area.istat_code}_{i:04d}" for i in range(len(gdf))]
    if "land_use_code" not in gdf.columns:
        gdf["land_use_code"] = 1   # default to urban

    records = [QualityRecord(
        field_name="census_sections", entity_type="census_section",
        entity_id=area.area_id, tag=QualityTag.MEASURED, confidence_pct=95.0,
        source=f"ISTAT Basi Territoriali 2021: {os.path.basename(path)}",
        area_id=area.area_id,
    )]
    print(f"  Census: {len(gdf)} sections loaded from ISTAT")
    return gdf, records


def _load_hv_substations(
    area: StudyArea, conn
) -> tuple[gpd.GeoDataFrame, list]:
    """
    Load HV substations from DB. Falls back to PyPSA-Eur if empty,
    then to synthetic centroids if PyPSA also yields nothing.
    """
    min_lon, min_lat, max_lon, max_lat = area.bbox
    records = []

    # DB query
    sql = """
        SELECT id, node_type, voltage, substation_type, source_type,
               ST_AsText(wkb_geometry) AS geom_wkt
        FROM power_substations
        WHERE ST_Within(
            wkb_geometry,
            ST_MakeEnvelope(%(min_lon)s, %(min_lat)s, %(max_lon)s, %(max_lat)s, 4326)
        )
        AND substation_type != -100
    """
    if conn:
        rows = run_query(sql, {
            "min_lon": min_lon, "min_lat": min_lat,
            "max_lon": max_lon, "max_lat": max_lat,
        })
    else:
        rows = []

    if rows:
        from shapely import wkt as shapely_wkt
        df = pd.DataFrame(rows)
        df["geometry"] = df["geom_wkt"].apply(shapely_wkt.loads)
        gdf = gpd.GeoDataFrame(df.drop(columns=["geom_wkt"]), crs="EPSG:4326")
        records.append(QualityRecord(
            field_name="hv_substations", entity_type="substation",
            entity_id=area.area_id, tag=QualityTag.MEASURED, confidence_pct=85.0,
            source=f"power_substations table: {len(gdf)} records from DB",
            area_id=area.area_id,
        ))
        area.hv_backbone_source = "power_substations DB"
        area.hv_backbone_tag    = "MEASURED"
        area.hv_backbone_confidence = 85.0
        print(f"  Substations: {len(gdf)} from DB")
        return gdf, records

    # PyPSA-Eur fallback
    gdf, records = _load_pypsa_substations(area, records)
    if gdf is not None and not gdf.empty:
        return gdf, records

    # Synthetic centroid fallback (last resort — Turin scenario)
    gdf, records = _synthetic_substation_fallback(area, records)
    return gdf, records


def _load_pypsa_substations(
    area: StudyArea, existing_records: list
) -> tuple[Optional[gpd.GeoDataFrame], list]:
    pypsa_file = os.path.join(EXTERNAL_DATA_DIR, "pypsa_eur", "italy_buses.gpkg")
    if not os.path.exists(pypsa_file):
        print(f"  WARN: PyPSA-Eur buses file not found. Run fetch_external_data.py first.")
        return None, existing_records

    buses = gpd.read_file(pypsa_file).to_crs("EPSG:4326")
    bbox_geom = box(*area.bbox)
    buses = buses[buses.intersects(bbox_geom)].copy()

    if buses.empty:
        return None, existing_records

    existing_records.append(QualityRecord(
        field_name="hv_substations", entity_type="substation",
        entity_id=area.area_id, tag=QualityTag.ESTIMATED, confidence_pct=75.0,
        source="PyPSA-Eur Italy buses (reconstructed European HV network)",
        notes="No direct measurement; modelled from ENTSO-E and OSM",
        area_id=area.area_id,
    ))
    area.hv_backbone_source = "PyPSA-Eur"
    area.hv_backbone_tag    = "ESTIMATED"
    area.hv_backbone_confidence = 75.0
    print(f"  Substations: {len(buses)} from PyPSA-Eur fallback")
    return buses, existing_records


def _synthetic_substation_fallback(
    area: StudyArea, existing_records: list
) -> tuple[gpd.GeoDataFrame, list]:
    """
    Place 2 synthetic HV/MV nodes at bbox corners as absolute last resort.
    SYNTHETIC tag — confidence 10%.
    """
    from shapely.geometry import Point
    min_lon, min_lat, max_lon, max_lat = area.bbox
    mid_lon = (min_lon + max_lon) / 2
    mid_lat = (min_lat + max_lat) / 2
    offset  = 0.05

    synthetic = gpd.GeoDataFrame(
        {
            "id":              [-1, -2],
            "node_type":       ["synthetic_hv_mv", "synthetic_hv_mv"],
            "voltage":         [132.0, 132.0],
            "substation_type": [1, 1],
            "source_type":     [-1, -1],
        },
        geometry=[
            Point(mid_lon - offset, mid_lat),
            Point(mid_lon + offset, mid_lat),
        ],
        crs="EPSG:4326",
    )
    existing_records.append(QualityRecord(
        field_name="hv_substations", entity_type="substation",
        entity_id=area.area_id, tag=QualityTag.SYNTHETIC, confidence_pct=10.0,
        source="Synthetic fallback: 2 nodes placed at study area centroid offsets",
        notes="No real substation data available for this area",
        area_id=area.area_id,
    ))
    area.hv_backbone_source = "synthetic_fallback"
    area.hv_backbone_tag    = "SYNTHETIC"
    area.hv_backbone_confidence = 10.0
    print(f"  Substations: 2 SYNTHETIC nodes (last resort — no DB or PyPSA data)")
    return synthetic, existing_records


def _load_hv_lines(
    area: StudyArea, conn
) -> tuple[Optional[gpd.GeoDataFrame], list]:
    if not conn:
        return None, []
    min_lon, min_lat, max_lon, max_lat = area.bbox
    sql = """
        SELECT id, voltage, line_type, power_line_type, source_type,
               imputation_method,
               ST_AsText(wkb_geometry) AS geom_wkt
        FROM power_lines
        WHERE ST_Within(
            wkb_geometry,
            ST_MakeEnvelope(%(min_lon)s, %(min_lat)s, %(max_lon)s, %(max_lat)s, 4326)
        )
        AND voltage IS NOT NULL
        AND voltage != -100
        AND voltage >= 10
    """
    rows = run_query(sql, {
        "min_lon": min_lon, "min_lat": min_lat,
        "max_lon": max_lon, "max_lat": max_lat,
    })
    if not rows:
        return None, []

    from shapely import wkt as shapely_wkt
    df = pd.DataFrame(rows)
    df["geometry"] = df["geom_wkt"].apply(shapely_wkt.loads)
    gdf = gpd.GeoDataFrame(df.drop(columns=["geom_wkt"]), crs="EPSG:4326")

    # Confidence varies: original > pypsa_eur > spatial_neighbor > assumed
    measured = (gdf["source_type"] == 1) & (gdf["imputation_method"].isna())
    avg_conf = 85.0 if measured.mean() > 0.5 else 55.0

    records = [QualityRecord(
        field_name="hv_lines", entity_type="hv_line",
        entity_id=area.area_id, tag=QualityTag.MEASURED if measured.mean() > 0.5 else QualityTag.ESTIMATED,
        confidence_pct=avg_conf,
        source=f"power_lines table: {len(gdf)} lines with voltage in bbox",
        area_id=area.area_id,
    )]
    print(f"  HV/MV lines: {len(gdf)} from DB ({measured.sum()} directly measured)")
    return gdf, records


def _load_buildings(area: StudyArea) -> tuple[Optional[gpd.GeoDataFrame], list]:
    osm_dir = os.path.join(EXTERNAL_DATA_DIR, "osm")
    fname = f"{area.istat_code}_{area.comune_name.lower()}_buildings.gpkg"
    path = os.path.join(osm_dir, fname)
    if not os.path.exists(path):
        print(f"  WARN: OSM buildings file not found at {path}")
        print("  Run: python scripts/fetch_external_data.py to download.")
        return None, []

    gdf = gpd.read_file(path).to_crs("EPSG:4326")
    records = [QualityRecord(
        field_name="buildings", entity_type="building",
        entity_id=area.area_id, tag=QualityTag.MEASURED, confidence_pct=70.0,
        source=f"OpenStreetMap buildings via Overpass API: {len(gdf)} features",
        notes="OSM completeness varies; urban areas typically 80-90% coverage",
        area_id=area.area_id,
    )]
    print(f"  Buildings: {len(gdf)} from OSM")
    return gdf, records


def _print_summary(area: StudyArea) -> None:
    print(f"\nStudyArea: {area.comune_name} ({area.area_id})")
    print(f"  BBox:       {area.bbox}")
    print(f"  Population: {area.total_population:,}")
    print(f"  Dwellings:  {area.total_dwellings:,}")
    subs = len(area.hv_substations) if area.hv_substations is not None else 0
    lines = len(area.hv_lines) if area.hv_lines is not None else 0
    blds  = len(area.buildings) if area.buildings is not None else 0
    print(f"  Substations:{subs:>6}  (source: {area.hv_backbone_source}, "
          f"tag: {area.hv_backbone_tag}, conf: {area.hv_backbone_confidence:.0f}%)")
    print(f"  HV/MV lines:{lines:>6}")
    print(f"  Buildings:  {blds:>6}")
