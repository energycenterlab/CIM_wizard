"""
Abstract base class for all data-source ingestors.

To add a new source
-------------------
1. Create scripts/ingest/<source>_ingestor.py
2. Subclass BaseIngestor and implement source_name, fetch(), normalize()
3. Register the class in scripts/ingest/run_ingest.py REGISTRY

The ingest() method is fully provided here: it calls fetch → normalize →
write to raw schema → enrich with admin codes via PostGIS.
"""
from __future__ import annotations

import os
import sys
from abc import ABC, abstractmethod
from typing import Optional

import geopandas as gpd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


class BaseIngestor(ABC):

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Unique lowercase identifier, e.g. 'osm', 'terna'."""
        ...

    @abstractmethod
    def fetch(self, region_name: str) -> dict[str, gpd.GeoDataFrame]:
        """
        Download / read raw data for a geographic region.

        Parameters
        ----------
        region_name : str
            Human-readable region, e.g. "Piemonte, Italy".

        Returns
        -------
        dict  entity_type → raw GeoDataFrame (arbitrary columns, any CRS).
        Keys should be a subset of: power_lines, power_substations,
        power_generation, power_supports, power_transformers.
        """
        ...

    @abstractmethod
    def normalize(
        self,
        raw: dict[str, gpd.GeoDataFrame],
        region_name: str,
    ) -> dict[str, gpd.GeoDataFrame]:
        """
        Map source-specific fields to the raw.* table schema.

        Each output GeoDataFrame must contain at minimum:
          source, source_id, area_fetched, geometry (EPSG:4326, named 'geometry')
        plus whatever normalized attribute columns apply to the entity type.
        """
        ...

    # ── Concrete pipeline ──────────────────────────────────────────────────────

    def ingest(self, region_name: str, engine, conn) -> dict[str, int]:
        """
        Full pipeline: fetch → normalize → write to raw.* → enrich admin codes.
        Returns {entity_type: rows_inserted}.
        """
        print(f"\n[{self.source_name.upper()}] Fetching: {region_name}")
        raw = self.fetch(region_name)

        print(f"[{self.source_name.upper()}] Normalizing …")
        normalized = self.normalize(raw, region_name)

        counts: dict[str, int] = {}
        inserted_tables: list[str] = []

        for entity_type, gdf in normalized.items():
            if gdf is None or gdf.empty:
                print(f"  {entity_type}: 0 rows — skipping")
                counts[entity_type] = 0
                continue

            gdf = gdf.to_crs("EPSG:4326")
            gdf = gdf.rename_geometry("wkb_geometry")
            gdf = gdf[gdf["wkb_geometry"].notna() & ~gdf["wkb_geometry"].is_empty]

            if gdf.empty:
                counts[entity_type] = 0
                continue

            try:
                gdf.to_postgis(
                    entity_type,
                    engine,
                    schema="raw",
                    if_exists="append",
                    index=False,
                )
                counts[entity_type] = len(gdf)
                inserted_tables.append(entity_type)
                print(f"  {entity_type}: {len(gdf):,} rows → raw.{entity_type}")
            except Exception as exc:
                print(f"  {entity_type}: ERROR writing to DB — {exc}")
                counts[entity_type] = 0

        if inserted_tables:
            print(f"[{self.source_name.upper()}] Enriching admin codes …")
            _enrich_admin_codes(conn, inserted_tables, region_name)

        return counts


# ── Admin-code enrichment helper ───────────────────────────────────────────────

_ENRICH_SQL = """
UPDATE raw.{table} r
SET
    cod_rip  = a.cod_rip,
    cod_reg  = a.cod_reg,
    cod_prov = a.cod_prov,
    cod_cm   = a.cod_cm,
    cod_uts  = a.cod_uts,
    comune   = a.comune
FROM reference.admin_comuni a
WHERE ST_Within(ST_PointOnSurface(r.wkb_geometry), a.wkb_geometry)
  AND r.area_fetched = %s
  AND r.cod_reg IS NULL;
"""


def _enrich_admin_codes(conn, tables: list[str], area_fetched: str) -> None:
    with conn.cursor() as cur:
        for table in tables:
            cur.execute(_ENRICH_SQL.format(table=table), (area_fetched,))
            print(f"  {table}: {cur.rowcount} rows enriched with admin codes")
    conn.commit()
