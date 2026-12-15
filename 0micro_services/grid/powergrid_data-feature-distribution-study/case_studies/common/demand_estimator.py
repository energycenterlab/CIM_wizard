"""
Demand estimation from ISTAT census data.

Translates Italian census sections (sezioni di censimento) into load areas
with peak_kw and annual_kwh estimates. Every numeric output is tagged with
a QualityRecord so the confidence report knows the provenance.

Source references:
  - ARERA 2022 "Relazione Annuale": residential consumption and peak factors
  - ARERA DSO sectoral statistics: commercial/industrial per-area consumption
  - ISTAT Censimento Permanente 2021: population and dwelling data
"""
from __future__ import annotations

import os
import sys
from typing import Optional

import geopandas as gpd
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from powergrid.quality import QualityRecord, QualityTag

# ── Italian consumption constants ─────────────────────────────────────────────
# Source: ARERA Relazione Annuale 2022 — MEASURED, confidence 85%
RESIDENTIAL_KWH_PER_DWELLING    = 2700.0   # kWh/year average household
RESIDENTIAL_PEAK_KW_PER_DWELLING = 0.55    # kW coincident peak (ARERA coincidence factor)

# Source: ARERA sectoral statistics — ESTIMATED, confidence 65%
COMMERCIAL_KWH_PER_HA_URBAN     = 450_000.0   # kWh/ha/year (CLC class 1: urban fabric)
INDUSTRIAL_KWH_PER_HA           = 1_200_000.0 # kWh/ha/year (CLC class 3: industrial)

# Load factor for non-residential (annual_kwh → peak_kw)
# Source: ARERA — ESTIMATED, confidence 60%
COMMERCIAL_LOAD_FACTOR   = 0.25   # peak = annual / (8760 * LF)
INDUSTRIAL_LOAD_FACTOR   = 0.60

# CLC land use codes mapped to load category
CLC_RESIDENTIAL  = {1, 11, 12}   # urban fabric (continuous + discontinuous)
CLC_COMMERCIAL   = {13, 14, 15, 21}  # industrial/commercial, leisure, transport
CLC_INDUSTRIAL   = {12, 13}      # industrial + discontinuous urban


def estimate_section_demand(
    population: int,
    dwellings: int,
    area_ha: float,
    land_use_code: int,
    building_count: int = 0,
) -> dict:
    """
    Estimate peak_kw and annual_kwh for a single census section.

    Returns a dict with:
      peak_kw, annual_kwh, load_type, quality_tag, confidence_pct, source
    """
    if land_use_code in CLC_INDUSTRIAL:
        annual_kwh = area_ha * INDUSTRIAL_KWH_PER_HA
        peak_kw = annual_kwh / (8760 * INDUSTRIAL_LOAD_FACTOR)
        load_type = "industrial"
        tag = QualityTag.ESTIMATED
        confidence = 55.0
        source = "ARERA industrial: 1.2 GWh/ha/year"

    elif land_use_code in CLC_COMMERCIAL:
        annual_kwh = area_ha * COMMERCIAL_KWH_PER_HA_URBAN
        peak_kw = annual_kwh / (8760 * COMMERCIAL_LOAD_FACTOR)
        load_type = "commercial"
        tag = QualityTag.ESTIMATED
        confidence = 60.0
        source = "ARERA commercial: 450 MWh/ha/year"

    else:
        # Residential — use dwellings if available, fall back to population
        if dwellings > 0:
            annual_kwh = dwellings * RESIDENTIAL_KWH_PER_DWELLING
            peak_kw    = dwellings * RESIDENTIAL_PEAK_KW_PER_DWELLING
            tag        = QualityTag.ESTIMATED
            confidence = 70.0
            source     = "ARERA 2022: 2700 kWh/dwelling, 0.55 kW coincident peak"
        elif population > 0:
            # Approximate: Italian avg 2.4 persons/household
            estimated_dwellings = population / 2.4
            annual_kwh = estimated_dwellings * RESIDENTIAL_KWH_PER_DWELLING
            peak_kw    = estimated_dwellings * RESIDENTIAL_PEAK_KW_PER_DWELLING
            tag        = QualityTag.ASSUMED
            confidence = 45.0
            source     = "ARERA 2022 + 2.4 persons/household assumption"
        else:
            annual_kwh = 0.0
            peak_kw    = 0.0
            tag        = QualityTag.SYNTHETIC
            confidence = 5.0
            source     = "No population or dwelling data — zero demand assigned"

        load_type = "residential"

    return {
        "peak_kw":        max(peak_kw, 0.0),
        "annual_kwh":     max(annual_kwh, 0.0),
        "load_type":      load_type,
        "quality_tag":    tag.value,
        "confidence_pct": confidence,
        "source":         source,
    }


def build_load_areas_gdf(
    census_sections: gpd.GeoDataFrame,
    conn=None,
    area_id: str = "",
) -> gpd.GeoDataFrame:
    """
    Convert census sections GeoDataFrame into a load areas GeoDataFrame.

    Input columns required in census_sections:
      sezione_id, popolazione, abitazioni, area_ha, land_use_code, geometry

    Output columns:
      sezione_id, centroid (Point geometry), peak_kw, annual_kwh,
      load_type, quality_tag, confidence_pct, source
    """
    rows = []
    quality_records: list[QualityRecord] = []

    for _, sec in census_sections.iterrows():
        est = estimate_section_demand(
            population=int(sec.get("popolazione", 0) or 0),
            dwellings=int(sec.get("abitazioni", 0) or 0),
            area_ha=float(sec.get("area_ha", 0.0) or 0.0),
            land_use_code=int(sec.get("land_use_code", 0) or 0),
        )
        centroid = sec.geometry.centroid
        rows.append({
            "sezione_id":     str(sec["sezione_id"]),
            "centroid_lon":   centroid.x,
            "centroid_lat":   centroid.y,
            "peak_kw":        est["peak_kw"],
            "annual_kwh":     est["annual_kwh"],
            "load_type":      est["load_type"],
            "quality_tag":    est["quality_tag"],
            "confidence_pct": est["confidence_pct"],
            "source":         est["source"],
            "geometry":       centroid,
        })
        quality_records.append(QualityRecord(
            field_name="peak_kw",
            entity_type="demand_area",
            entity_id=str(sec["sezione_id"]),
            tag=QualityTag(est["quality_tag"]),
            confidence_pct=est["confidence_pct"],
            source=est["source"],
            area_id=area_id,
        ))

    if conn and quality_records:
        from powergrid.quality import log_quality_bulk
        log_quality_bulk(conn, quality_records)

    df = pd.DataFrame(rows)
    if df.empty:
        return gpd.GeoDataFrame(columns=list(df.columns) + ["geometry"], crs="EPSG:4326")

    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")
