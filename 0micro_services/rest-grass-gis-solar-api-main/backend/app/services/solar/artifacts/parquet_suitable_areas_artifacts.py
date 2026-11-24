from __future__ import annotations

import os
from typing import Any, Dict, Optional

import pandas as pd


class SuitableAreasParquetArtifacts:
    """Host-side artifact/materialization logic for suitable-areas parquet workflow."""

    @staticmethod
    def build_geo_parquet_from_geojson_with_latlon(
        *,
        geojson_host_path: str,
        parquet_host_path: str,
        suitable_area_id_column: Optional[str],
        effective_area_column: Optional[str],
        include_geometry: bool,
    ) -> Dict[str, Any]:
        import geopandas as gpd

        gdf = gpd.read_file(geojson_host_path)

        required = ["slope_mean", "aspect_mean", "building_id"]
        missing = [c for c in required if c not in gdf.columns]
        if missing:
            raise RuntimeError(f"missing required columns for parquet: {missing}")

        area_src = (effective_area_column or "").strip()
        if area_src:
            if area_src not in gdf.columns:
                raise RuntimeError(
                    f"provided effective_area_column='{area_src}' not found in suitable areas attributes."
                )
            gdf["effective_area_m2"] = pd.to_numeric(gdf[area_src], errors="coerce")
        else:
            if "effective_area_m2" in gdf.columns:
                gdf["effective_area_m2"] = pd.to_numeric(gdf["effective_area_m2"], errors="coerce")
            elif "slp_number" in gdf.columns and "cell_area_m2" in gdf.columns:
                gdf["effective_area_m2"] = (
                    pd.to_numeric(gdf["slp_number"], errors="coerce")
                    * pd.to_numeric(gdf["cell_area_m2"], errors="coerce")
                )
            else:
                raise RuntimeError(
                    "cannot derive effective_area_m2 (missing effective_area_m2 and missing slp_number/cell_area_m2)."
                )

        if gdf["effective_area_m2"].isna().any():
            bad = int(gdf["effective_area_m2"].isna().sum())
            raise RuntimeError(
                f"effective_area_m2 has {bad} invalid/NULL values after normalization."
            )

        if suitable_area_id_column and suitable_area_id_column in gdf.columns:
            gdf["suitable_area_id"] = gdf[suitable_area_id_column]
        else:
            if "cat" in gdf.columns:
                gdf = gdf.sort_values("cat").reset_index(drop=True)
            else:
                gdf = gdf.reset_index(drop=True)
            gdf["suitable_area_id"] = range(1, len(gdf) + 1)

        cent = gdf.geometry.centroid
        gdf["longitude"] = cent.x
        gdf["latitude"] = cent.y

        if gdf["building_id"].isna().any():
            bad = int(gdf["building_id"].isna().sum())
            raise RuntimeError(
                f"building_id join failed for {bad} suitable areas (NULL building_id)."
            )

        # pitched / flat for computed areas, empty for uploaded ones
        if "roof_type" not in gdf.columns:
            gdf["roof_type"] = None
        gdf["roof_type"] = gdf["roof_type"].astype("object").where(gdf["roof_type"].notna(), None)

        base_cols = [
            "suitable_area_id",
            "building_id",
            "roof_type",
            "effective_area_m2",
            "slope_mean",
            "aspect_mean",
            "latitude",
            "longitude",
        ]
        out_cols = base_cols + (["geometry"] if include_geometry else [])
        gdf = gdf[out_cols]

        os.makedirs(os.path.dirname(parquet_host_path), exist_ok=True)
        gdf.to_parquet(parquet_host_path, index=False)

        roof_type_counts = {str(k): int(v) for k, v in gdf["roof_type"].value_counts().items()}
        return {"suitable_areas_count": int(len(gdf)), "roof_type_counts": roof_type_counts}
