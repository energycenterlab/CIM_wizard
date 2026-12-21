from pathlib import Path
from xml.sax.saxutils import escape

import geopandas as gpd
import numpy as np

from .build_terrain_mesh import DEFAULT_BDTRE_GPKG, TerrainMesh, read_bdtre_polygons
from .drape_polygons import drape_polygons
from .write_relief_citygml import NS, SRS, _attr, _material
from .write_roads_citygml import DEFAULT_SOURCE, _polygons

WATER_RGB = (0.20, 0.42, 0.62)


def load_bdtre_water(gpkg_path: str | Path = DEFAULT_BDTRE_GPKG, bbox=None) -> gpd.GeoDataFrame:
    """Load BDTRE watercourses, standing water and reservoirs."""
    parts = []
    for layer, kind, wcls, name_col in (
        ("v_ab_cda_vert", "river", "watercourse", "nome"),
        ("v_sp_acq_vert", "lake", "standing water", "sp_acq_nom"),
        ("v_invaso_vert", "basin", "reservoir", "invaso_nom"),
    ):
        g = read_bdtre_polygons(gpkg_path, layer, bbox)
        parts.append(
            g.assign(kind=kind, cls=wcls, name=g[name_col])[["oid", "uuid", "kind", "cls", "name", "geometry"]]
        )
    cols = parts[0].columns
    return gpd.GeoDataFrame(
        np.vstack([p.values for p in parts]), columns=cols, geometry="geometry", crs=parts[0].crs
    )


def write_water_citygml(
    mesh: TerrainMesh,
    water: gpd.GeoDataFrame,
    path: str | Path,
    lift_m: float = 0.15,
    lod: int = 2,
    model_name: str = "torino_v2_water",
    source: str = DEFAULT_SOURCE,
) -> int:
    """Drape water polygons onto `mesh` and stream `wtr:WaterBody` + `WaterSurface` to CityGML 2.0."""
    output = Path(path)
    n_objects = 0
    with output.open("w", encoding="utf-8") as handle:
        handle.write(f'<?xml version="1.0" encoding="utf-8"?>\n<core:CityModel {NS}><gml:name>{model_name}</gml:name>\n')
        for src, (tx, ty), polys in drape_polygons(mesh, water.geometry.values, lift_m):
            r = water.iloc[src]
            wid = f"water_{r.kind}_{src}_{tx}_{ty}"
            members, ids = _polygons(wid, polys)
            name = r["name"] if isinstance(r["name"], str) and r["name"] not in ("S.N.", "") else r.cls
            handle.write(
                f'<core:cityObjectMember><wtr:WaterBody gml:id="{wid}"><gml:name>{escape(name)}</gml:name>'
                f"{_attr('bdtre_oid', r.oid)}{_attr('bdtre_uuid', r.uuid)}{_attr('source', source)}"
                f"{_material(wid + '_mat', WATER_RGB, ids)}"
                f"<wtr:class>{r.cls}</wtr:class>"
                f'<wtr:boundedBy><wtr:WaterSurface gml:id="{wid}_ws"><wtr:lod{lod}Surface>'
                f'<gml:CompositeSurface gml:id="{wid}_cs" srsName="{SRS}" srsDimension="3">{members}'
                f"</gml:CompositeSurface></wtr:lod{lod}Surface></wtr:WaterSurface></wtr:boundedBy>"
                "</wtr:WaterBody></core:cityObjectMember>\n"
            )
            n_objects += 1
        handle.write("</core:CityModel>\n")
    return n_objects
