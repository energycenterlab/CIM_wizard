from pathlib import Path
from xml.sax.saxutils import escape

import geopandas as gpd
import numpy as np

from .build_terrain_mesh import DEFAULT_BDTRE_GPKG, TerrainMesh, read_bdtre_polygons
from .drape_polygons import drape_polygons
from .write_relief_citygml import NS, SRS, _attr, _material, _pos

ROAD_RGB = (0.27, 0.27, 0.29)
PEDESTRIAN_RGB = (0.60, 0.58, 0.55)
DEFAULT_SOURCE = "BDTRE 2026 - Regione Piemonte (CC BY 4.0)"


def _polygons(prefix: str, polys: list) -> tuple[str, list[str]]:
    ids, parts = [], []
    for k, rings in enumerate(polys):
        pid = f"{prefix}_p{k}"
        ids.append(pid)
        inner = "".join(
            f'<gml:interior><gml:LinearRing><gml:posList srsDimension="3">{_pos(r)}</gml:posList>'
            "</gml:LinearRing></gml:interior>"
            for r in rings[1:]
        )
        parts.append(
            f'<gml:surfaceMember><gml:Polygon gml:id="{pid}"><gml:exterior><gml:LinearRing>'
            f'<gml:posList srsDimension="3">{_pos(rings[0])}</gml:posList></gml:LinearRing>'
            f"</gml:exterior>{inner}</gml:Polygon></gml:surfaceMember>"
        )
    return "".join(parts), ids


def load_bdtre_roads(gpkg_path: str | Path = DEFAULT_BDTRE_GPKG, bbox=None) -> gpd.GeoDataFrame:
    """Load BDTRE vehicular (excluding tunnels) and pedestrian road polygons."""
    v = read_bdtre_polygons(gpkg_path, "v_ac_vei", bbox)
    v = v[v.ac_vei_sed != "in galleria"]
    v = v.assign(kind="vei", zone=v.ac_vei_zon, surface=v.ac_vei_fon, seat=v.ac_vei_sed)
    p = read_bdtre_polygons(gpkg_path, "v_ac_ped", bbox)
    p = p.assign(kind="ped", zone=p.ac_ped_zon, surface=p.ac_ped_fon, seat=p.ac_ped_sed)
    cols = ["oid", "uuid", "kind", "zone", "surface", "seat", "geometry"]
    return gpd.GeoDataFrame(
        np.vstack([v[cols].values, p[cols].values]), columns=cols, geometry="geometry", crs=v.crs
    )


def write_roads_citygml(
    mesh: TerrainMesh,
    roads: gpd.GeoDataFrame,
    path: str | Path,
    lift_m: float = 0.30,
    lod: int = 2,
    model_name: str = "torino_v2_roads",
    source: str = DEFAULT_SOURCE,
) -> int:
    """Drape road polygons onto `mesh` and stream `tran:Road` + `TrafficArea` to CityGML 2.0."""
    output = Path(path)
    n_objects = 0
    with output.open("w", encoding="utf-8") as handle:
        handle.write(f'<?xml version="1.0" encoding="utf-8"?>\n<core:CityModel {NS}><gml:name>{model_name}</gml:name>\n')
        for src, (tx, ty), polys in drape_polygons(mesh, roads.geometry.values, lift_m):
            r = roads.iloc[src]
            rid = f"road_{r.kind}_{src}_{tx}_{ty}"
            members, ids = _polygons(rid, polys)
            ped = r.kind == "ped"
            fn = "pedestrian area" if ped else str(r.zone)
            handle.write(
                f'<core:cityObjectMember><tran:Road gml:id="{rid}"><gml:name>{escape(fn)}</gml:name>'
                f"{_attr('bdtre_oid', r.oid)}{_attr('bdtre_uuid', r.uuid)}{_attr('bdtre_class', 'AC_PED' if ped else 'AC_VEI')}"
                f"{_attr('position', r.seat)}{_attr('source', source)}"
                f"{_material(rid + '_mat', PEDESTRIAN_RGB if ped else ROAD_RGB, ids)}"
                f"<tran:function>{escape(fn)}</tran:function>"
                f'<tran:trafficArea><tran:TrafficArea gml:id="{rid}_ta"><tran:function>{escape(fn)}</tran:function>'
                f"<tran:surfaceMaterial>{escape(str(r.surface))}</tran:surfaceMaterial>"
                f'<tran:lod{lod}MultiSurface><gml:MultiSurface gml:id="{rid}_ms" srsName="{SRS}" srsDimension="3">'
                f"{members}</gml:MultiSurface></tran:lod{lod}MultiSurface></tran:TrafficArea></tran:trafficArea>"
                "</tran:Road></core:cityObjectMember>\n"
            )
            n_objects += 1
        handle.write("</core:CityModel>\n")
    return n_objects
