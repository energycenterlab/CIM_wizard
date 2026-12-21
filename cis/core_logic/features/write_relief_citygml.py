from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from .build_terrain_mesh import TerrainMesh

SRS = "EPSG:32632"
NS = (
    'xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:dem="http://www.opengis.net/citygml/relief/2.0" '
    'xmlns:tran="http://www.opengis.net/citygml/transportation/2.0" '
    'xmlns:wtr="http://www.opengis.net/citygml/waterbody/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" xmlns:xlink="http://www.w3.org/1999/xlink"'
)
GROUND_RGB = {
    "ground": (0.72, 0.70, 0.66),
    "green": (0.47, 0.63, 0.31),
    "forest": (0.25, 0.44, 0.22),
    "agriculture": (0.67, 0.68, 0.42),
}


def _pos(a: np.ndarray) -> str:
    return " ".join(f"{x:.2f} {y:.2f} {z:.2f}" for x, y, z in a)


def _attr(name: str, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _material(mid: str, rgb, targets: list[str]) -> str:
    tg = "".join(f"<app:target>#{t}</app:target>" for t in targets)
    return (
        f'<app:appearance><app:Appearance><app:surfaceDataMember><app:X3DMaterial gml:id="{mid}">'
        "<app:ambientIntensity>0.4</app:ambientIntensity>"
        f"<app:diffuseColor>{rgb[0]} {rgb[1]} {rgb[2]}</app:diffuseColor>"
        f"<app:specularColor>0 0 0</app:specularColor>{tg}"
        "</app:X3DMaterial></app:surfaceDataMember></app:Appearance></app:appearance>"
    )


def write_relief_citygml(
    mesh: TerrainMesh,
    ground_classes: np.ndarray,
    path: str | Path,
    model_name: str = "torino_v2_relief",
    lod: int = 2,
    dtm_source: str = "cim_raster.dtm",
) -> int:
    """Stream `dem:ReliefFeature` + `dem:TINRelief` tiles to CityGML 2.0. Returns object count."""
    output = Path(path)
    n_objects = 0
    order = np.lexsort((ground_classes.astype(str), mesh.tile[:, 1], mesh.tile[:, 0]))
    tiles = mesh.tile[order]
    starts = np.flatnonzero(np.r_[True, (tiles[1:] != tiles[:-1]).any(axis=1)])
    with output.open("w", encoding="utf-8") as handle:
        handle.write(f'<?xml version="1.0" encoding="utf-8"?>\n<core:CityModel {NS}><gml:name>{model_name}</gml:name>\n')
        for s, e in zip(starts, np.r_[starts[1:], len(order)]):
            idx = order[s:e]
            tx, ty = mesh.tile[idx[0]]
            rid = f"relief_{tx}_{ty}"
            comps, mats = [], []
            for c in sorted(set(ground_classes[idx])):
                tri = mesh.tri[idx[ground_classes[idx] == c]]
                sid = f"{rid}_{c}_tin"
                patches = "".join(
                    '<gml:Triangle><gml:exterior><gml:LinearRing><gml:posList srsDimension="3">'
                    f"{_pos(np.vstack([t, t[:1]]))}</gml:posList></gml:LinearRing></gml:exterior></gml:Triangle>"
                    for t in tri
                )
                comps.append(
                    f'<dem:reliefComponent><dem:TINRelief gml:id="{rid}_{c}"><gml:name>{c}</gml:name>'
                    f"{_attr('ground_class', c)}<dem:lod>{lod}</dem:lod><dem:tin>"
                    f'<gml:TriangulatedSurface gml:id="{sid}" srsName="{SRS}" srsDimension="3">'
                    f"<gml:trianglePatches>{patches}</gml:trianglePatches></gml:TriangulatedSurface>"
                    "</dem:tin></dem:TINRelief></dem:reliefComponent>"
                )
                mats.append((f"{rid}_{c}_mat", GROUND_RGB[c], sid))
            app = "".join(_material(m, rgb, [t]) for m, rgb, t in mats)
            handle.write(
                f'<core:cityObjectMember><dem:ReliefFeature gml:id="{rid}"><gml:name>terrain tile {tx} {ty}</gml:name>'
                f"{_attr('source', f'DTM {dtm_source}, {mesh.grid_m:g} m mesh')}{app}"
                f"<dem:lod>{lod}</dem:lod>{''.join(comps)}</dem:ReliefFeature></core:cityObjectMember>\n"
            )
            n_objects += 1
        handle.write("</core:CityModel>\n")
    return n_objects
