from __future__ import annotations

from typing import Any, Dict, Optional
import math
import os

import pandas as pd


class WeatherQueryPointError(ValueError):
    def __init__(self, detail: Dict[str, Any]) -> None:
        super().__init__(str(detail.get("message") or detail.get("error") or "weather query point resolution failed"))
        self.detail = detail


class WeatherQueryPointResolver:
    def __init__(self) -> None:
        pass

    def resolve(
        self,
        *,
        suitable_areas_parquet_path: str,
        user_latitude: Optional[float],
        user_longitude: Optional[float],
    ) -> Dict[str, Any]:
        """
        Resolve Open-Meteo query coordinates in degrees (WGS84) without dataset reprojection.

        Decision order:
          1) user-provided coordinates
          2) degree-like latitude/longitude columns in suitable_areas.parquet
          3) centroid in native CRS transformed as a single point via pyproj
        """
        if not os.path.isfile(suitable_areas_parquet_path):
            self._raise_query_point_error(
                "suitable_areas_not_found",
                "Suitable areas parquet file not found on disk.",
                parquet_path=suitable_areas_parquet_path,
            )

        has_user_lat = user_latitude is not None
        has_user_lon = user_longitude is not None
        if has_user_lat != has_user_lon:
            self._raise_query_point_error(
                "invalid_weather_query_coordinates",
                "Provide both latitude and longitude, or neither.",
                latitude=user_latitude,
                longitude=user_longitude,
            )
        if has_user_lat and has_user_lon:
            lat, lon = self._validate_lat_lon_or_raise(latitude=user_latitude, longitude=user_longitude)
            return {"lat": lat, "lon": lon, "source": "user_input"}

        from_degree_cols = self._try_resolve_from_degree_columns(suitable_areas_parquet_path)
        if from_degree_cols is not None:
            lat_deg, lon_deg = from_degree_cols
            lat_deg, lon_deg = self._validate_lat_lon_or_raise(latitude=lat_deg, longitude=lon_deg)
            return {"lat": lat_deg, "lon": lon_deg, "source": "auto_degree_columns"}

        lat_t, lon_t = self._resolve_from_native_centroid_transform(suitable_areas_parquet_path)
        return {"lat": lat_t, "lon": lon_t, "source": "auto_transformed_point"}

    def _try_resolve_from_degree_columns(self, suitable_areas_parquet_path: str) -> Optional[tuple[float, float]]:
        try:
            df = pd.read_parquet(suitable_areas_parquet_path, columns=["latitude", "longitude"])
        except Exception:
            return None

        if "latitude" not in df.columns or "longitude" not in df.columns:
            return None

        lat = pd.to_numeric(df["latitude"], errors="coerce")
        lon = pd.to_numeric(df["longitude"], errors="coerce")
        valid = lat.notna() & lon.notna()
        if not valid.any():
            return None

        lat_valid = lat[valid]
        lon_valid = lon[valid]

        degree_like = (
            lat_valid.between(-90.0, 90.0, inclusive="both")
            & lon_valid.between(-180.0, 180.0, inclusive="both")
        )
        if not bool(degree_like.all()):
            return None

        return float(lat_valid.mean()), float(lon_valid.mean())

    def _resolve_from_native_centroid_transform(self, suitable_areas_parquet_path: str) -> tuple[float, float]:
        try:
            import geopandas as gpd
        except Exception as exc:
            self._raise_query_point_error(
                "missing_geometry_dependencies",
                "geopandas is required to resolve weather query point from geometry.",
                details=str(exc),
            )

        gdf = gpd.read_parquet(suitable_areas_parquet_path)
        if "geometry" not in gdf.columns:
            self._raise_query_point_error(
                "missing_geometry_for_transform",
                "suitable_areas.parquet has no geometry column. Provide latitude/longitude explicitly.",
                parquet_path=suitable_areas_parquet_path,
            )

        if getattr(gdf, "geometry", None) is None:
            self._raise_query_point_error(
                "missing_geometry_for_transform",
                "Geometry is not active in suitable_areas.parquet. Provide latitude/longitude explicitly.",
                parquet_path=suitable_areas_parquet_path,
            )

        geom_series = gdf.geometry.dropna()
        if geom_series.empty:
            self._raise_query_point_error(
                "missing_geometry_for_transform",
                "No valid geometries found in suitable_areas.parquet. Provide latitude/longitude explicitly.",
                parquet_path=suitable_areas_parquet_path,
            )

        if hasattr(geom_series, "union_all"):
            union_geom = geom_series.union_all()
        else:
            union_geom = geom_series.unary_union

        if union_geom is None or getattr(union_geom, "is_empty", True):
            self._raise_query_point_error(
                "missing_geometry_for_transform",
                "Could not compute centroid from suitable area geometry. Provide latitude/longitude explicitly.",
                parquet_path=suitable_areas_parquet_path,
            )

        centroid = union_geom.centroid
        x_native = float(centroid.x)
        y_native = float(centroid.y)

        src_crs = getattr(gdf, "crs", None)
        if src_crs is None:
            self._raise_query_point_error(
                "missing_crs_for_transform",
                "CRS is missing in suitable_areas.parquet. Provide latitude/longitude explicitly.",
                parquet_path=suitable_areas_parquet_path,
            )

        try:
            from pyproj import Transformer
        except Exception as exc:
            self._raise_query_point_error(
                "missing_transform_dependencies",
                "pyproj is required to transform native centroid coordinates to WGS84.",
                details=str(exc),
            )

        try:
            transformer = Transformer.from_crs(src_crs, "EPSG:4326", always_xy=True)
            lon_wgs84, lat_wgs84 = transformer.transform(x_native, y_native)
        except Exception as exc:
            self._raise_query_point_error(
                "weather_query_point_transform_failed",
                "Failed to transform native centroid to WGS84 for Open-Meteo query.",
                details=str(exc),
            )

        return self._validate_lat_lon_or_raise(latitude=lat_wgs84, longitude=lon_wgs84)

    def _validate_lat_lon_or_raise(self, *, latitude: Any, longitude: Any) -> tuple[float, float]:
        if not self._is_finite_number(latitude) or not self._is_finite_number(longitude):
            self._raise_query_point_error(
                "invalid_weather_query_coordinates",
                "Invalid weather query coordinates. latitude/longitude must be finite numeric values.",
                latitude=latitude,
                longitude=longitude,
            )

        lat = float(latitude)
        lon = float(longitude)
        if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0:
            self._raise_query_point_error(
                "invalid_weather_query_coordinates",
                "Invalid weather query coordinates. latitude must be in [-90, 90] and longitude in [-180, 180].",
                latitude=lat,
                longitude=lon,
            )
        return lat, lon

    @staticmethod
    def _is_finite_number(value: Any) -> bool:
        try:
            v = float(value)
        except Exception:
            return False
        return math.isfinite(v)

    @staticmethod
    def _raise_query_point_error(error: str, message: str, **extra: Any) -> None:
        payload: Dict[str, Any] = {"error": error, "message": message}
        payload.update(extra)
        raise WeatherQueryPointError(payload)
