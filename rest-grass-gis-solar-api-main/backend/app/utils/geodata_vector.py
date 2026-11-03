from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

# Check for GDAL, Fiona
try:
    from osgeo import gdal, ogr, osr  # type: ignore
    _HAS_GDAL = True
except Exception:
    _HAS_GDAL = False

try:
    import fiona  # type: ignore
    _HAS_FIONA = True
except Exception:
    _HAS_FIONA = False


class GeodataVectorService:
    def __init__(self, *, has_gdal: bool = _HAS_GDAL, has_fiona: bool = _HAS_FIONA) -> None:
        self.has_gdal = has_gdal
        self.has_fiona = has_fiona

    def list_gpkg_vector_layers(self, host_path: str) -> List[str]:
        """
        Return vector layer names from a GeoPackage using OGR.
        """
        layers: List[str] = []
        if not self.has_gdal:
            return layers
        try:
            vds = ogr.Open(host_path)
            if vds:
                for idx in range(vds.GetLayerCount()):
                    lyr = vds.GetLayerByIndex(idx)
                    if lyr:
                        name = lyr.GetName()
                        if name:
                            layers.append(name)
        except Exception:
            pass
        return layers

    def detect_vector_info(self, host_path: str) -> Dict[str, Any]:
        """
        Detect kind (vector), format, and EPSG for vector data.
        """
        ext = os.path.splitext(host_path)[1].lower()
        info: Dict[str, Any] = {"warnings": []}

        # Prefer GDAL/OGR for vector
        if self.has_gdal:
            try:
                vds = ogr.Open(host_path)
            except Exception:
                vds = None

            if vds:
                info["data_kind"] = "vector"
                drv_name = vds.GetDriver().GetName() if vds.GetDriver() else "OGR"
                drv_name_l = drv_name.lower()

                if drv_name_l == "gpkg" or ext == ".gpkg":
                    info["format"] = "gpkg"
                elif ext in (".geojson", ".json") or drv_name_l in ("geojson",):
                    info["format"] = "geojson"
                elif ext == ".shp" or "shapefile" in drv_name_l:
                    info["format"] = "shapefile"
                else:
                    info["format"] = drv_name_l

                if info["format"] == "gpkg":
                    info["gpkg_layers"] = self.list_gpkg_vector_layers(host_path)

                epsg: Optional[int] = None
                for idx in range(vds.GetLayerCount()):
                    try:
                        layer = vds.GetLayerByIndex(idx)
                        if not layer:
                            continue
                        sref = layer.GetSpatialRef()
                        if sref:
                            epsg = self._epsg_from_spatial_ref(sref)
                            if epsg is None:
                                try:
                                    epsg = self._epsg_from_wkt(sref.ExportToWkt())
                                except Exception:
                                    epsg = None
                            if epsg and epsg > 0:
                                break
                    except Exception:
                        continue

                info["epsg"] = epsg
                return info

        if self.has_fiona:
            try:
                with fiona.open(host_path) as src:
                    info["data_kind"] = "vector"
                    drv = (src.driver or "").lower()
                    info["format"] = "gpkg" if drv == "gpkg" else ("geojson" if drv == "geojson" else drv or "vector")

                    epsg = None
                    try:
                        if src.crs:
                            if "epsg" in src.crs and src.crs["epsg"]:
                                epsg = int(src.crs["epsg"])
                            elif "init" in src.crs:
                                code = src.crs.get("init", "").split(":")[1]
                                epsg = int(code) if code else None
                    except Exception:
                        pass

                    info["epsg"] = epsg
                    return info
            except Exception:
                pass

        raise HTTPException(
            status_code=415,
            detail={"error": "unsupported_format", "message": f"Unsupported or unreadable vector dataset: {os.path.basename(host_path)}"},
        )

    def _code_from_nodes(self, sr: Any) -> Optional[int]:
        """
        Try both WKT1 and WKT2 authority nodes to retrieve EPSG code.
        """
        for node in ("PROJCS", "GEOGCS", "PROJCRS", "GEODCRS"):
            try:
                code = sr.GetAuthorityCode(node)
                if code:
                    return int(code)
            except Exception:
                continue
        return None

    def _epsg_from_spatial_ref(self, sref: Any) -> Optional[int]:
        """
        Resolve EPSG from an OSR SpatialReference. Attempts: AutoIdentifyEPSG, ESRI morph, and re-import.
        """
        if not sref:
            return None

        try:
            sref.AutoIdentifyEPSG()
        except Exception:
            pass
        code = self._code_from_nodes(sref)
        if code:
            return code

        try:
            tmp = osr.SpatialReference()
            tmp.ImportFromWkt(sref.ExportToWkt())
            tmp.MorphFromESRI()
            tmp.AutoIdentifyEPSG()
            code = self._code_from_nodes(tmp)
            if code:
                return code
        except Exception:
            pass

        try:
            wkt = sref.ExportToWkt()
            tmp2 = osr.SpatialReference()
            tmp2.ImportFromWkt(wkt)
            tmp2.AutoIdentifyEPSG()
            code = self._code_from_nodes(tmp2)
            if code:
                return code
        except Exception:
            pass

        return None

    def _heuristic_epsg_from_wkt_text(self, wkt: str) -> Optional[int]:
        """
        Lightweight and conservative heuristics for common cases.
        """
        lw = wkt.lower()
        # WGS 84
        if "wgs_1984" in lw or "wgs 84" in lw or "gcs_wgs_1984" in lw:
            return 4326
        # Web Mercator
        if "web_mercator" in lw or "pseudo_mercator" in lw or "popular_visualisation_crs" in lw:
            return 3857
        return None

    def _epsg_from_wkt(self, wkt: Optional[str]) -> Optional[int]:
        """
        Parse WKT text to EPSG using GDAL/OSR when available, fallback to heuristics.
        """
        if not wkt or not self.has_gdal:
            return None
        try:
            sref = osr.SpatialReference()
            sref.ImportFromWkt(wkt)
            code = self._epsg_from_spatial_ref(sref)
            if code:
                return code
        except Exception:
            pass
        try:
            return self._heuristic_epsg_from_wkt_text(wkt or "")
        except Exception:
            return None
