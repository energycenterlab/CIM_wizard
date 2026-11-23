"""Torino street trees (cim_vector.alberate) -> CityGML 2.0 SolitaryVegetationObject.

Each tree is an lod2 ImplicitGeometry: one low-poly prototype per shape group
(written once, then referenced by xlink) placed at the tree point and scaled by
its crown diameter (x, y) and height (z). Ground height comes from
cim_raster.dtm. Colours are flat X3DMaterial (no textures) in a global
appearance, so the 3DCityDB vis export stays light.

Run (webgis env):
    python trees_to_citygml.py [output.gml]

Same conventions as torino_express_v2_urbem_wrw.gml: CityGML 2.0, EPSG:32632,
absolute z. Import with the Importer/Exporter into the same 3DCityDB.
"""
from __future__ import annotations

import math
import os
import sys
from xml.sax.saxutils import escape

import numpy as np
import pandas as pd
import psycopg2

DB_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://cim_wizard_user:cim_wizard_password@130.192.238.11:15432/cim_wizard_integrated",
)
MODEL_NAME = "torino_v2_trees"
SRS = "EPSG:32632"
SIDES = 8          # crown segments around the axis
TRUNK_SIDES = 5
SINK = 0.02        # trunk starts this fraction of the height below ground
TRUNK_RGB = (0.36, 0.25, 0.15)

# Valid measured ranges; anything outside is treated as missing and estimated.
H_MIN, H_MAX = 1.5, 45.0
C_MIN, C_MAX = 0.5, 30.0

# ---------------------------------------------------------------------------
# Shape groups. profile = crown outline as (t, r): t = 0..1 from crown base to
# top, r = 0..1 of the crown radius. crown_base = fraction of the tree height.
# ---------------------------------------------------------------------------
ROUND = [(0, 0), (0.15, 0.70), (0.45, 1.0), (0.80, 0.70), (1, 0)]
GROUPS: dict[str, dict] = {
    "large_broadleaf":    dict(cls="deciduous tree", crown_base=0.25, trunk_r=0.035, rgb=(0.20, 0.47, 0.16), profile=ROUND),
    "medium_broadleaf":   dict(cls="deciduous tree", crown_base=0.30, trunk_r=0.035, rgb=(0.30, 0.56, 0.20), profile=[(0, 0), (0.20, 0.75), (0.50, 1.0), (0.80, 0.75), (1, 0)]),
    "pyramidal_broadleaf": dict(cls="deciduous tree", crown_base=0.22, trunk_r=0.040, rgb=(0.24, 0.52, 0.18), profile=[(0, 0), (0.10, 0.85), (0.32, 1.0), (0.70, 0.55), (1, 0)]),
    "columnar_broadleaf": dict(cls="deciduous tree", crown_base=0.12, trunk_r=0.060, rgb=(0.22, 0.45, 0.20), profile=[(0, 0), (0.08, 0.80), (0.50, 1.0), (0.85, 0.75), (1, 0)]),
    "small_ornamental":   dict(cls="deciduous tree", crown_base=0.35, trunk_r=0.035, rgb=(0.42, 0.62, 0.24), profile=[(0, 0), (0.20, 0.80), (0.50, 1.0), (0.82, 0.72), (1, 0)]),
    "globe_umbrella":     dict(cls="deciduous tree", crown_base=0.55, trunk_r=0.035, rgb=(0.28, 0.58, 0.22), profile=[(0, 0), (0.30, 0.90), (0.60, 1.0), (0.88, 0.60), (1, 0)]),
    "weeping":            dict(cls="deciduous tree", crown_base=0.12, trunk_r=0.035, rgb=(0.45, 0.63, 0.26), profile=[(0, 0), (0.05, 0.85), (0.40, 1.0), (0.80, 0.62), (1, 0)]),
    "conical_conifer":    dict(cls="coniferous tree", crown_base=0.10, trunk_r=0.040, rgb=(0.09, 0.30, 0.16), profile=[(0, 0), (0.08, 1.0), (1, 0)]),
    "broad_conifer":      dict(cls="coniferous tree", crown_base=0.42, trunk_r=0.035, rgb=(0.12, 0.34, 0.18), profile=ROUND),
    "columnar_conifer":   dict(cls="coniferous tree", crown_base=0.05, trunk_r=0.060, rgb=(0.08, 0.27, 0.15), profile=[(0, 0), (0.08, 0.80), (0.40, 1.0), (0.75, 0.70), (1, 0)]),
    "palm":               dict(cls="palm", crown_base=0.72, trunk_r=0.050, rgb=(0.26, 0.50, 0.18), profile=[(0, 0), (0.40, 1.0), (0.72, 0.80), (1, 0)]),
    "shrub":              dict(cls="shrub", crown_base=0.10, trunk_r=0.030, rgb=(0.36, 0.58, 0.24), profile=ROUND),
    "unknown":            dict(cls="tree", crown_base=0.28, trunk_r=0.035, rgb=(0.27, 0.52, 0.19), profile=ROUND),
}

# ---------------------------------------------------------------------------
# Species -> group. Order: exact species, cultivar keyword, genus.
# ---------------------------------------------------------------------------
SPECIES = {
    "betula pendula": "pyramidal_broadleaf",
    "salix babylonica": "weeping",
    "pinus pinea": "globe_umbrella",
    "pinus mugo": "shrub",
    "cedrus deodara": "conical_conifer",
    "magnolia grandiflora": "pyramidal_broadleaf",
    "quercus ilex": "medium_broadleaf",
    "quercus suber": "medium_broadleaf",
    "acer pseudoplatanus": "large_broadleaf",
    "acer saccharinum": "large_broadleaf",
    "acer dasycarpum": "large_broadleaf",
    "acer palmatum": "small_ornamental",
    "acer japonicum": "small_ornamental",
    "acer ginnala": "small_ornamental",
    "prunus avium": "medium_broadleaf",
    "prunus serotina": "medium_broadleaf",
    "prunus laurocerasus": "shrub",
    "prunus spinosa": "shrub",
    "pyrus calleryana": "pyramidal_broadleaf",
    "salix alba": "large_broadleaf",
    "salix fragilis": "large_broadleaf",
    "salix caprea": "small_ornamental",
    "corylus colurna": "pyramidal_broadleaf",
    "fraxinus excelsior": "large_broadleaf",
    "fraxinus americana": "large_broadleaf",
    "fraxinus ornus": "small_ornamental",
    "ligustrum lucidum": "small_ornamental",
    "catalpa bungei": "globe_umbrella",
    "parrotia persica vanessa": "pyramidal_broadleaf",
    "styraciflua var worplesdon": "pyramidal_broadleaf",
    "styraciflua var slender silhouette": "columnar_broadleaf",
    "platanor vallis clausa": "large_broadleaf",
    "serrata": "medium_broadleaf",
    "cornus sanguinea": "shrub",
    "tilia cordata green spire": "pyramidal_broadleaf",
}
KEYWORDS = [
    ("pendula", "weeping"),
    ("pyramidalis", "columnar_broadleaf"),
    ("fastigiata", "columnar_broadleaf"),
    ("italica", "columnar_broadleaf"),
    ("bolleana", "columnar_broadleaf"),
    ("globosum", "globe_umbrella"),
    ("globosa", "globe_umbrella"),
    ("umbraculifera", "globe_umbrella"),
    ("bessoniana", "globe_umbrella"),
    ("nana", "globe_umbrella"),
    ("conica", "conical_conifer"),
]
# Two-word prefixes checked before the genus (species with cultivar suffixes).
PREFIX = {
    "acer pseudoplatanus": "large_broadleaf",
    "acer saccharinum": "large_broadleaf",
    "acer palmatum": "small_ornamental",
    "pyrus calleryana": "pyramidal_broadleaf",
    "prunus avium": "medium_broadleaf",
    "cedrus deodara": "conical_conifer",
    "cedrus atlantica": "broad_conifer",
    "cedrus libani": "broad_conifer",
}
GENUS = {
    "large_broadleaf": "platanus tilia aesculus celtis quercus juglans fagus ulmus pterocarya populus zelkova castanea ailanthus gymnocladus",
    "medium_broadleaf": "acer carpinus fraxinus robinia sophora gleditsia ostrya morus catalpa paulownia sterculia broussonetia maclura diospyros melia cercidiphyllum davidia nyssa ceratonia salix",
    "pyramidal_broadleaf": "liquidambar liriodendron ginkgo alnus betula",
    "small_ornamental": "prunus malus pyrus cercis crataegus lagerstroemia magnolia eriobotrya ficus olea sorbus mespilus cydonia punica laburnum cornus citrus acacia arbutus tamarix clerodendron parrotia koelreuteria ilex albizia",
    "shrub": "hibiscus photinia laurus nerium viburnum cotoneaster elaeagnus pittosporum osmanthus vitex cotinus syringa hamamelis sambucus rhytidophyllum corylus ligustrum",
    "conical_conifer": "picea abies pseudotsuga sequoia metasequoia taxodium larix cryptomeria tsuga araucaria cunninghamia",
    "broad_conifer": "pinus taxus cephalotaxus cedrus",
    "columnar_conifer": "cupressus cupressocyparis thuja chamaecyparis calocedrus juniperus",
    "palm": "trachycarpus washingtonia",
}
GENUS_MAP = {g: grp for grp, names in GENUS.items() for g in names.split()}
GENUS_MAP["albizia"] = "globe_umbrella"


def classify(species: str | None) -> str | None:
    """Return the shape group, or None when the species is not recognised."""
    if species is None or not str(species).strip():
        return "unknown"
    s = " ".join(str(species).lower().split())
    if s in SPECIES:
        return SPECIES[s]
    for kw, grp in KEYWORDS:
        if kw in s.split() or f"'{kw}'" in s:
            return grp
    for pre, grp in PREFIX.items():
        if s.startswith(pre):
            return grp
    return GENUS_MAP.get(s.split()[0])


# ---------------------------------------------------------------------------
# Prototype geometry (unit size: crown diameter 1, height 1)
# ---------------------------------------------------------------------------
def _ring(r: float, z: float, n: int) -> list[tuple[float, float, float]]:
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), z) for i in range(n)]


def _band(lo, hi) -> list[list[tuple]]:
    """Outward-facing polygons between two rings (a ring of radius 0 is a pole)."""
    n = len(lo)
    polys = []
    for i in range(n):
        j = (i + 1) % n
        pts = [lo[i], lo[j], hi[j], hi[i]]
        dedup = [p for k, p in enumerate(pts) if p != pts[k - 1]]
        if len(dedup) >= 3:
            polys.append(dedup)
    return polys


def prototype(grp: str) -> tuple[list, list]:
    """Return (trunk polygons, crown polygons) for a group."""
    g = GROUPS[grp]
    cb = g["crown_base"]
    rings = [_ring(0.5 * r, cb + t * (1 - cb), SIDES) for t, r in g["profile"]]
    crown = [p for a, b in zip(rings, rings[1:]) for p in _band(a, b)]
    trunk_top = rings[1][0][2]  # ends inside the crown, at its first ring
    trunk = _band(_ring(g["trunk_r"], -SINK, TRUNK_SIDES), _ring(g["trunk_r"], trunk_top, TRUNK_SIDES))
    return trunk, crown


def _poly_xml(pid: str, pts: list[tuple]) -> str:
    coords = " ".join(f"{x:.4f} {y:.4f} {z:.4f}" for x, y, z in pts + [pts[0]])
    return (f'<gml:surfaceMember><gml:Polygon gml:id="{pid}"><gml:exterior><gml:LinearRing>'
            f'<gml:posList srsDimension="3">{coords}</gml:posList>'
            f'</gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>')


def prototype_xml(grp: str) -> tuple[str, list[str], list[str]]:
    trunk, crown = prototype(grp)
    t_ids = [f"proto_{grp}_t{i}" for i in range(len(trunk))]
    c_ids = [f"proto_{grp}_c{i}" for i in range(len(crown))]
    body = "".join(_poly_xml(i, p) for i, p in zip(t_ids + c_ids, trunk + crown))
    return f'<gml:MultiSurface gml:id="proto_{grp}">{body}</gml:MultiSurface>', t_ids, c_ids


def material_xml(mid: str, rgb: tuple, targets: list[str]) -> str:
    tg = "".join(f"<app:target>#{t}</app:target>" for t in targets)
    return (f'<app:surfaceDataMember><app:X3DMaterial gml:id="{mid}">'
            f"<app:ambientIntensity>0.4</app:ambientIntensity>"
            f"<app:diffuseColor>{rgb[0]} {rgb[1]} {rgb[2]}</app:diffuseColor>"
            f"<app:specularColor>0 0 0</app:specularColor>"
            f"{tg}</app:X3DMaterial></app:surfaceDataMember>")


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
SQL = """
SELECT a.id_posto_pianta AS id, a.descr_specie AS species, a.descr_eta AS age,
       a.descr_ambito AS site, a.altezza AS h, a.diametro_medio_chioma AS crown,
       ST_X(p.g) AS x, ST_Y(p.g) AS y,
       (SELECT ST_Value(r.rast, a.geometry) FROM cim_raster.dtm r
         WHERE ST_ConvexHull(r.rast) && a.geometry
           AND ST_Value(r.rast, a.geometry) IS NOT NULL LIMIT 1) AS z
FROM cim_vector.alberate a
CROSS JOIN LATERAL (SELECT ST_Transform(a.geometry, 32632) AS g) p
ORDER BY a.id_posto_pianta
"""


def load() -> pd.DataFrame:
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute(SQL)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    df["group"] = df["species"].map(classify)
    unmapped = df.loc[df["group"].isna(), "species"].value_counts()
    if len(unmapped):
        print(f"WARNING: {len(unmapped)} species not recognised -> 'unknown':")
        print(unmapped.to_string())
    df["group"] = df["group"].fillna("unknown")

    h = df["h"].where((df["h"] > H_MIN) & (df["h"] <= H_MAX))
    c = df["crown"].where((df["crown"] > C_MIN) & (df["crown"] <= C_MAX))
    measured = h.notna() & c.notna()

    ratio = (c / h).groupby(df["group"]).transform("median").fillna((c / h).median())
    h = h.fillna((c / ratio).clip(2.0, H_MAX))
    for keys in (["species", "age"], ["group", "age"], ["group"]):
        h = h.fillna(h.groupby([df[k] for k in keys], dropna=True).transform("median"))
    h = h.fillna(h.median())
    c = c.fillna((h * ratio).clip(1.0, C_MAX))

    df["h"], df["crown"] = h.round(2), c.round(2)
    df["dim_source"] = np.where(measured, "measured", "estimated")

    # ground height: DTM, else median of the same site, else city median
    z = df["z"].astype(float)
    z = z.where(z > -90)
    df["z_source"] = np.where(z.notna(), "dtm", "estimated")
    z = z.fillna(z.groupby(df["site"]).transform("median")).fillna(z.median())
    df["z"] = z.round(2)
    return df


# ---------------------------------------------------------------------------
# Writer
# ---------------------------------------------------------------------------
HEADER = ('<?xml version="1.0" encoding="utf-8"?>\n'
          '<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
          'xmlns:veg="http://www.opengis.net/citygml/vegetation/2.0" '
          'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
          'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
          'xmlns:gml="http://www.opengis.net/gml" '
          'xmlns:xlink="http://www.w3.org/1999/xlink">')


def _attr(name: str, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def write(df: pd.DataFrame, path: str) -> None:
    protos = {g: prototype_xml(g) for g in GROUPS}
    written: set[str] = set()
    hmax = float(df["h"].max())
    with open(path, "w", encoding="utf-8") as f:
        f.write(HEADER)
        f.write(f"<gml:name>{MODEL_NAME}</gml:name>")
        f.write(f'<gml:boundedBy><gml:Envelope srsName="{SRS}" srsDimension="3">'
                f'<gml:lowerCorner>{df.x.min() - 15:.4f} {df.y.min() - 15:.4f} {df.z.min() - 1:.4f}</gml:lowerCorner>'
                f'<gml:upperCorner>{df.x.max() + 15:.4f} {df.y.max() + 15:.4f} {df.z.max() + hmax:.4f}</gml:upperCorner>'
                f"</gml:Envelope></gml:boundedBy>\n")
        for r in df.itertuples(index=False):
            g = r.group
            if g in written:
                geom = f'<core:relativeGMLGeometry xlink:href="#proto_{g}"/>'
            else:
                geom = f"<core:relativeGMLGeometry>{protos[g][0]}</core:relativeGMLGeometry>"
                written.add(g)
            has_sp = isinstance(r.species, str) and r.species.strip()
            name = escape(r.species.strip()) if has_sp else "unknown species"
            parts = [
                f'<core:cityObjectMember><veg:SolitaryVegetationObject gml:id="tree_{r.id}">',
                f"<gml:name>{name}</gml:name>",
                _attr("id_posto_pianta", r.id),
                _attr("shape_group", g),
                _attr("age_class", r.age) if isinstance(r.age, str) else "",
                _attr("site", r.site) if isinstance(r.site, str) else "",
                _attr("dimension_source", r.dim_source),
                _attr("ground_height_source", r.z_source),
                f'<veg:class>{GROUPS[g]["cls"]}</veg:class>',
                f"<veg:species>{name}</veg:species>" if has_sp else "",
                f'<veg:height uom="m">{r.h:.2f}</veg:height>',
                f'<veg:crownDiameter uom="m">{r.crown:.2f}</veg:crownDiameter>',
                "<veg:lod2ImplicitRepresentation><core:ImplicitGeometry>",
                f"<core:transformationMatrix>{r.crown:.2f} 0 0 0 0 {r.crown:.2f} 0 0 0 0 {r.h:.2f} 0 0 0 0 1</core:transformationMatrix>",
                geom,
                f'<core:referencePoint><gml:Point srsName="{SRS}" srsDimension="3">'
                f"<gml:pos>{r.x:.3f} {r.y:.3f} {r.z:.2f}</gml:pos></gml:Point></core:referencePoint>",
                "</core:ImplicitGeometry></veg:lod2ImplicitRepresentation>",
                "</veg:SolitaryVegetationObject></core:cityObjectMember>\n",
            ]
            f.write("".join(parts))
        # one global appearance: brown trunks, one green per group
        f.write('<app:appearanceMember><app:Appearance gml:id="tree_materials">')
        trunk_targets = [t for g in sorted(written) for t in protos[g][1]]
        f.write(material_xml("mat_trunk", TRUNK_RGB, trunk_targets))
        for g in sorted(written):
            f.write(material_xml(f"mat_crown_{g}", GROUPS[g]["rgb"], protos[g][2]))
        f.write("</app:Appearance></app:appearanceMember>\n</core:CityModel>\n")


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{MODEL_NAME}.gml")
    df = prepare(load())
    write(df, out)
    tris = {g: sum(len(p) - 2 for part in prototype(g) for p in part) for g in GROUPS}
    summary = df.groupby("group").agg(trees=("id", "size"), species=("species", "nunique"),
                                      h_med=("h", "median"), crown_med=("crown", "median"))
    summary["tris_per_tree"] = summary.index.map(tris)
    print(summary.sort_values("trees", ascending=False).to_string())
    print(f"\ntrees: {len(df)}  total triangles: {int((summary.trees * summary.tris_per_tree).sum()):,}")
    print("dimensions:", df.dim_source.value_counts().to_dict(), " ground height:", df.z_source.value_counts().to_dict())
    print(f"written: {out}  ({os.path.getsize(out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
