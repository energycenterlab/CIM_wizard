"""Tree shape groups: species -> low-poly prototype (trunk + crown) for CityGML ImplicitGeometry.

From env_info_modeler/core_logic/trees_to_citygml.py (the torino_v2_trees layer on 3DCityDB).
316 census species fall into 13 shape groups by crown form; each group has one unit prototype
(crown diameter 1, height 1) that every tree of the group references, scaled by its own crown
diameter and height.
"""
from __future__ import annotations

import math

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
