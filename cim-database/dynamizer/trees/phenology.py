"""Seasonal crown colours of the Torino street trees: species -> colour class -> yearly calendar.

Each colour class groups species that look alike through the year in Torino (Po plain, ~240 m):
the same leaf habit, about the same leaf-out and leaf-fall dates, and the same autumn colour.
A class has a calendar of keyframes (month-day, crown colour, phase). The colour between two
keyframes is a linear blend, and the calendar repeats every year (the last keyframe blends into
the first one of the next year). Deciduous crowns turn grey once the leaves have fallen; the grey
follows the bark (pale for plane and birch, dark for oak, reddish for cherry).

The dates are typical for Torino street trees, from general phenology knowledge (leaf-out early to
late April, autumn colour mid October to mid November, leaf fall by late November). They are a
model for the 3D city, not observations: a class can be moved earlier or later by editing its
keyframes, and the loader writes whatever is here into the Dynamizers.

Used by load_tree_phenology.py (writes it into 3DCityDB) and trees_to_3dtiles.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Habit, used for the legend groups and the fallback of unknown species.
DECIDUOUS = "deciduous broadleaf"
DECID_CONIFER = "deciduous conifer"
CONIFER = "evergreen conifer"
EVERGREEN = "evergreen broadleaf"
PALM = "palm"


@dataclass(frozen=True)
class ColourClass:
    id: str
    label: str
    habit: str
    keys: tuple[tuple[str, str, str], ...]  # (MM-DD, #rrggbb, phase), in date order
    note: str = ""


def _decid(bare: str, budburst: str, spring: str, leafout: str, summer: str, summer_from: str,
           autumn_from: str, autumn: str, autumn_peak: str, late: str, late_on: str, bare_on: str,
           extra: tuple = ()) -> tuple:
    """Keyframes of a plain deciduous year: bare -> fresh leaves -> summer -> autumn colour -> bare."""
    keys = [(budburst, bare, "bare"), (leafout, spring, "leaf-out"), (summer_from, summer, "summer"),
            (autumn_from, summer, "summer"), (autumn_peak, autumn, "autumn colour"),
            (late_on, late, "leaf fall"), (bare_on, bare, "bare")]
    keys += list(extra)
    return tuple(sorted(keys, key=lambda k: k[0]))


CLASSES: dict[str, ColourClass] = {c.id: c for c in [
    # ---------------- deciduous broadleaf: the big street-tree groups ----------------
    ColourClass("linden", "Lime / linden", DECIDUOUS, _decid(
        "#8e8a83", "04-05", "#a8d05a", "04-18", "#5a8f2e", "05-20",
        "10-05", "#d2ae38", "10-25", "#a88238", "11-08", "11-22",
        extra=(("06-12", "#5a8f2e", "summer"), ("06-22", "#88a23e", "flowering"), ("07-02", "#5a8f2e", "summer"))),
        "yellow-green flowers in June, ochre autumn"),
    ColourClass("silver_leaf", "Silver lime & white poplar", DECIDUOUS, _decid(
        "#a7a39b", "04-08", "#b6cf86", "04-22", "#7f9a6a", "05-20",
        "10-10", "#d6bd52", "10-30", "#b0964e", "11-10", "11-22"),
        "silvery leaf undersides"),
    ColourClass("plane", "Plane tree", DECIDUOUS, _decid(
        "#b4ada1", "04-10", "#9cc65a", "04-25", "#2f7340", "05-25",
        "10-15", "#b8954f", "11-05", "#8c6a3c", "11-25", "12-10"),
        "tan-brown leaves hang on into December; pale camouflage bark"),
    ColourClass("hackberry_elm", "Hackberry & elm", DECIDUOUS, _decid(
        "#85807a", "04-05", "#9dc05a", "04-18", "#4f6e3c", "05-15",
        "10-10", "#cdbf5a", "10-28", "#a69a55", "11-12", "11-22"),
        "grey-green summer, pale yellow autumn"),
    ColourClass("horse_chestnut", "Horse chestnut", DECIDUOUS, (
        ("03-25", "#7f7a73", "bare"), ("04-05", "#9fcc55", "leaf-out"),
        ("04-22", "#bfc99c", "flowering"), ("05-08", "#24582a", "summer"),
        ("07-25", "#24582a", "summer"), ("08-25", "#6f6a2e", "leaf-miner browning"),
        ("09-25", "#94592b", "autumn colour"), ("10-20", "#7f6a50", "leaf fall"),
        ("11-01", "#7f7a73", "bare")),
        "white candles in April; leaf-miner browning from August, early leaf fall"),
    ColourClass("maple_yellow", "Maple (gold autumn)", DECIDUOUS, (
        ("03-25", "#8d877e", "bare"), ("04-02", "#c8d65a", "flowering"),
        ("04-22", "#62a03c", "leaf-out"), ("05-20", "#3f8a35", "summer"),
        ("10-10", "#3f8a35", "summer"), ("10-28", "#e2b12c", "autumn colour"),
        ("11-10", "#cc8a28", "leaf fall"), ("11-20", "#8d877e", "bare")),
        "chartreuse flowers before the leaves, golden autumn"),
    ColourClass("light_green", "Locust, box elder, mulberry & co.", DECIDUOUS, _decid(
        "#8f8a80", "04-15", "#bedb74", "05-01", "#8cb043", "05-25",
        "10-01", "#d9cf6a", "10-20", "#b8a45a", "11-05", "11-15"),
        "light yellow-green, late to leaf out, pale yellow autumn"),
    ColourClass("ash_walnut", "Ash & walnut", DECIDUOUS, _decid(
        "#7c766e", "04-20", "#a9cc63", "05-05", "#5f7d35", "05-30",
        "09-25", "#c7c25a", "10-12", "#a89a52", "10-28", "11-08"),
        "last to leaf out, first to drop"),
    ColourClass("birch_poplar", "Birch, poplar, willow, tulip tree", DECIDUOUS, _decid(
        "#bdb9b2", "03-20", "#b5d86a", "04-02", "#6a9a40", "04-28",
        "10-12", "#ecc843", "10-30", "#d2a840", "11-12", "11-22"),
        "early fresh green, bright yellow autumn, light bark"),
    ColourClass("ginkgo", "Ginkgo", DECIDUOUS, _decid(
        "#918a7f", "04-01", "#a8d46a", "04-15", "#74a83e", "05-10",
        "10-25", "#f4c430", "11-10", "#f0b51f", "11-25", "12-02"),
        "butter-gold in November, drops all leaves within days"),
    ColourClass("sweetgum", "Sweetgum", DECIDUOUS, (
        ("04-08", "#857f78", "bare"), ("04-22", "#9fcd5e", "leaf-out"),
        ("05-20", "#2a6a4a", "summer"), ("10-10", "#2a6a4a", "summer"),
        ("10-28", "#c0562b", "autumn colour"), ("11-12", "#8e1f2f", "autumn colour"),
        ("11-28", "#6e2232", "leaf fall"), ("12-08", "#857f78", "bare")),
        "orange then crimson-burgundy autumn"),
    ColourClass("red_maple", "Red maple, Japanese maple, parrotia", DECIDUOUS, (
        ("03-18", "#857c76", "bare"), ("03-28", "#a8433a", "flowering"),
        ("04-12", "#a5c95e", "leaf-out"), ("05-10", "#3a7a44", "summer"),
        ("10-05", "#3a7a44", "summer"), ("10-22", "#e0702a", "autumn colour"),
        ("11-05", "#c62d1f", "autumn colour"), ("11-18", "#857c76", "bare")),
        "red flowers in March, scarlet autumn"),
    ColourClass("red_oak", "Red & pin oak", DECIDUOUS, _decid(
        "#7a7168", "04-20", "#b9a85a", "05-05", "#3a6630", "05-30",
        "10-15", "#a63f26", "11-01", "#7d4b2a", "11-20", "12-10"),
        "russet-red autumn"),
    ColourClass("oak_brown", "Oak & chestnut", DECIDUOUS, (
        ("01-01", "#75603f", "dry leaves kept"), ("02-15", "#7d7468", "bare"),
        ("04-20", "#7d7468", "bare"), ("05-05", "#a6c05c", "leaf-out"),
        ("06-01", "#3a5a26", "summer"), ("10-25", "#3a5a26", "summer"),
        ("11-15", "#8a6a35", "autumn colour"), ("12-05", "#75603f", "dry leaves kept")),
        "late, dark summer green; brown dead leaves stay on through winter"),
    ColourClass("beech_hornbeam", "Beech, hornbeam, zelkova", DECIDUOUS, _decid(
        "#8a8178", "04-08", "#a3d455", "04-20", "#3e7a2e", "05-15",
        "10-15", "#c47a2c", "11-02", "#8f5f30", "11-18", "12-01"),
        "vivid fresh green in April, orange-copper autumn"),
    ColourClass("purple_plum", "Purple-leaf plum", DECIDUOUS, (
        ("02-25", "#6f5a56", "bare"), ("03-08", "#f0c8d4", "flowering"),
        ("03-22", "#e6b8c8", "flowering"), ("04-01", "#7a3046", "leaf-out"),
        ("04-25", "#4d2433", "summer"), ("10-10", "#4d2433", "summer"),
        ("10-28", "#7a2e2a", "autumn colour"), ("11-10", "#6a3a2a", "leaf fall"),
        ("11-20", "#6f5a56", "bare")),
        "pale pink blossom in early March, dark purple leaves"),
    ColourClass("purple_foliage", "Purple maple & copper beech", DECIDUOUS, _decid(
        "#7d756d", "04-05", "#8a3a40", "04-18", "#5a2a2e", "05-10",
        "10-15", "#7b4a2a", "11-01", "#6d4a30", "11-15", "11-25"),
        "maroon leaves all summer, bronze autumn"),
    ColourClass("cherry_blossom", "Ornamental cherry, magnolia, crab apple", DECIDUOUS, (
        ("03-18", "#7a5f57", "bare"), ("03-30", "#f2c4d2", "flowering"),
        ("04-10", "#f4b6c8", "flowering"), ("04-20", "#ee9ab4", "flowering"),
        ("04-30", "#9dbf62", "leaf-out"), ("05-20", "#4c8440", "summer"),
        ("10-05", "#4c8440", "summer"), ("10-20", "#d0602e", "autumn colour"),
        ("11-02", "#b8452a", "leaf fall"), ("11-12", "#7a5f57", "bare")),
        "pink blossom in April, orange-red autumn, reddish bark"),
    ColourClass("white_blossom", "Fruit trees, pear, hawthorn, rowan", DECIDUOUS, (
        ("03-15", "#7c7068", "bare"), ("03-28", "#f3efe8", "flowering"),
        ("04-12", "#eae6da", "flowering"), ("04-22", "#a2c766", "leaf-out"),
        ("05-15", "#55883a", "summer"), ("10-05", "#55883a", "summer"),
        ("10-22", "#d39a3a", "autumn colour"), ("11-05", "#b0743a", "leaf fall"),
        ("11-15", "#7c7068", "bare")),
        "white blossom in spring, yellow-orange autumn"),
    ColourClass("callery_pear", "Callery pear", DECIDUOUS, (
        ("03-15", "#807873", "bare"), ("03-25", "#f6f3ec", "flowering"),
        ("04-08", "#f0ede2", "flowering"), ("04-18", "#9cc860", "leaf-out"),
        ("05-10", "#2a6438", "summer"), ("10-30", "#2a6438", "summer"),
        ("11-15", "#a43a32", "autumn colour"), ("11-28", "#7a2e3a", "leaf fall"),
        ("12-08", "#807873", "bare")),
        "white in March, glossy dark green, late red-purple autumn"),
    ColourClass("redbud", "Judas tree", DECIDUOUS, (
        ("03-28", "#6f6660", "bare"), ("04-08", "#c0477f", "flowering"),
        ("04-22", "#b04a7a", "flowering"), ("05-05", "#8db35a", "leaf-out"),
        ("05-25", "#4f8a55", "summer"), ("10-10", "#4f8a55", "summer"),
        ("10-30", "#d8b84a", "autumn colour"), ("11-12", "#b89a48", "leaf fall"),
        ("11-22", "#6f6660", "bare")),
        "magenta flowers on bare branches in April"),
    ColourClass("crape_myrtle", "Crape myrtle", DECIDUOUS, (
        ("04-25", "#9a8578", "bare"), ("05-10", "#a85a4a", "leaf-out"),
        ("05-30", "#4a7a3e", "summer"), ("07-10", "#4a7a3e", "summer"),
        ("07-25", "#d1588e", "flowering"), ("09-10", "#c95d8c", "flowering"),
        ("09-25", "#4a7a3e", "summer"), ("10-15", "#4a7a3e", "summer"),
        ("10-30", "#d0552d", "autumn colour"), ("11-12", "#b8452a", "leaf fall"),
        ("11-20", "#9a8578", "bare")),
        "pink-fuchsia flowers all summer, cinnamon bark"),
    ColourClass("summer_flowering", "Rose of Sharon, silk tree, chaste tree", DECIDUOUS, (
        ("04-28", "#8a8178", "bare"), ("05-12", "#a8cc64", "leaf-out"),
        ("06-05", "#56904a", "summer"), ("07-05", "#56904a", "summer"),
        ("07-20", "#b98ad0", "flowering"), ("08-31", "#b07ac8", "flowering"),
        ("09-15", "#56904a", "summer"), ("10-15", "#56904a", "summer"),
        ("10-30", "#cdb24c", "autumn colour"), ("11-12", "#8a8178", "bare")),
        "lilac-pink flowers in July and August"),
    ColourClass("shrub", "Deciduous shrubs (hazel, elder, lilac ...)", DECIDUOUS, _decid(
        "#8a8278", "03-25", "#b0d46a", "04-08", "#5a8f3c", "05-05",
        "10-10", "#c9a548", "10-28", "#a88a48", "11-05", "11-12")),
    ColourClass("unknown", "Species not recorded", DECIDUOUS, _decid(
        "#8a857d", "04-05", "#a8cc5e", "04-20", "#4a7d35", "05-20",
        "10-10", "#c09a3e", "10-28", "#9f7f45", "11-12", "11-22"),
        "no species in the census; assumed deciduous like 93 % of the recorded trees"),
    # ---------------- deciduous conifers ----------------
    ColourClass("larch", "Larch, dawn redwood, swamp cypress", DECID_CONIFER, _decid(
        "#8a7462", "03-25", "#9fd06a", "04-08", "#6a9a55", "05-05",
        "10-15", "#c46a2a", "11-05", "#a5552a", "11-22", "12-02"),
        "conifers that turn orange-rust and drop their needles"),
    # ---------------- evergreen conifers ----------------
    ColourClass("pine", "Pine", CONIFER, (
        ("05-15", "#2f4f2a", "evergreen"), ("06-01", "#4a6b35", "new growth"),
        ("06-25", "#2f4f2a", "evergreen")), "light-green candles in early June"),
    ColourClass("spruce_fir", "Spruce, fir, Douglas fir, redwood", CONIFER, (
        ("05-10", "#1f3f2e", "evergreen"), ("05-25", "#4f7d45", "new growth"),
        ("06-20", "#1f3f2e", "evergreen")), "dark blue-green, light new tips in May"),
    ColourClass("blue_conifer", "Blue cedar, blue spruce, Arizona cypress", CONIFER, (
        ("01-01", "#5f7f86", "evergreen"),), "glaucous blue-grey all year"),
    ColourClass("cedar", "Cedar", CONIFER, (
        ("05-20", "#3d5a43", "evergreen"), ("06-05", "#55744f", "new growth"),
        ("06-25", "#3d5a43", "evergreen"))),
    ColourClass("cypress_thuja", "Cypress, thuja, false cypress, juniper", CONIFER, (
        ("01-15", "#5a5a30", "winter bronzing"), ("03-20", "#3e5f2a", "evergreen"),
        ("11-20", "#3e5f2a", "evergreen")), "bronze tinge in the cold months"),
    ColourClass("yew", "Yew", CONIFER, (("01-01", "#1d3a24", "evergreen"),), "near-black green"),
    # ---------------- evergreen broadleaf and palms ----------------
    ColourClass("evergreen_broadleaf", "Evergreen broadleaf (magnolia, holm oak, laurel, loquat)", EVERGREEN, (
        ("01-01", "#2c5a2c", "evergreen"),), "glossy dark green all year"),
    ColourClass("olive_silver", "Olive & oleaster", EVERGREEN, (("01-01", "#8a9a78", "evergreen"),),
                "silver-green all year"),
    ColourClass("photinia", "Photinia", EVERGREEN, (
        ("03-20", "#2f5a30", "evergreen"), ("04-05", "#b3262c", "new growth"),
        ("04-25", "#a33a2c", "new growth"), ("05-15", "#2f5a30", "evergreen"),
        ("09-01", "#2f5a30", "evergreen"), ("09-15", "#9a3a2e", "new growth"),
        ("10-05", "#2f5a30", "evergreen")), "bright red new shoots in April and September"),
    ColourClass("palm", "Palm", PALM, (("01-01", "#4a6e38", "evergreen"),)),
]}

# Fallback day for the static (summer) crown colour, see reference_rgb().
REFERENCE_DAY = "07-15"

# ---------------------------------------------------------------------------
# Species -> class. Keys are lower-case word prefixes of the census name; the longest matching
# prefix wins ("acer platanoides crimson king" before "acer platanoides" before "acer").
# ---------------------------------------------------------------------------
_MAP_SRC = {
    "linden": "tilia",
    "silver_leaf": "tilia tomentosa; tilia argentata; populus alba; populus x canescens; populus canescens",
    "plane": "platanus; platanor",
    "hackberry_elm": "celtis; ulmus",
    "horse_chestnut": "aesculus",
    "maple_yellow": "acer",
    "light_green": ("acer negundo; robinia; gleditsia; sophora; catalpa; ailanthus; paulownia; morus; "
                    "sterculia; broussonetia; maclura; gymnocladus; melia; koelreuteria; davidia; ficus; "
                    "laburnum"),
    "ash_walnut": "fraxinus; juglans; pterocarya; alnus",
    "birch_poplar": "betula; populus; salix; liriodendron; corylus colurna; cercidiphyllum",
    "ginkgo": "ginkgo",
    "sweetgum": "liquidambar; styraciflua",
    "red_maple": ("acer rubrum; acer freemanii; acer x freemanii; acer palmatum; acer japonicum; acer ginnala; "
                  "acer buergerianum; nyssa; parrotia; cornus florida; cotinus; diospyros"),
    "red_oak": "quercus rubra; quercus palustris; quercus coccinea",
    "oak_brown": "quercus; castanea",
    "beech_hornbeam": "fagus; carpinus; ostrya; zelkova; serrata",
    "purple_plum": "prunus cerasifera pissardii",
    "purple_foliage": ("acer platanoides crimson; acer platanoides faassen's; acer platanoides schwedleri; "
                       "fagus sylvatica purpurea"),
    "cherry_blossom": ("prunus serrulata; prunus subhirtella; prunus yedoensis; prunus x yedoensis; prunus sargentii; "
                       "prunus persica; malus floribunda; crataegus laevigata paul; magnolia"),
    "white_blossom": "prunus; malus; pyrus; crataegus; sorbus; mespilus; cydonia",
    "callery_pear": "pyrus calleryana",
    "redbud": "cercis",
    "crape_myrtle": "lagerstroemia",
    "summer_flowering": "hibiscus; albizia; vitex; clerodendron",
    "shrub": ("corylus; sambucus; cornus; syringa; cotoneaster; hamamelis; tamarix; punica; citrus trifoliata; "
              "prunus spinosa"),
    "larch": "larix; metasequoia; taxodium",
    "pine": "pinus",
    "spruce_fir": "picea; abies; pseudotsuga; tsuga; sequoia; cryptomeria; cunninghamia; araucaria",
    "blue_conifer": "picea pungens; cedrus atlantica glauca; cupressus arizonica",
    "cedar": "cedrus",
    "cypress_thuja": "thuja; chamaecyparis; cupressus; cupressocyparis; calocedrus; juniperus",
    "yew": "taxus; cephalotaxus",
    "evergreen_broadleaf": ("magnolia grandiflora; quercus ilex; quercus suber; eriobotrya; ligustrum; laurus; "
                            "prunus laurocerasus; ilex; pittosporum; osmanthus; nerium; viburnum; rhytidophyllum; "
                            "arbutus; ceratonia; acacia; citrus"),
    "olive_silver": "olea; elaeagnus",
    "photinia": "photinia",
    "palm": "trachycarpus; washingtonia",
}
SPECIES_MAP: dict[str, str] = {}
for _cls, _names in _MAP_SRC.items():
    for _n in _names.split(";"):
        _key = " ".join(_n.split())
        assert _key not in SPECIES_MAP, f"duplicate key {_key}"
        SPECIES_MAP[_key] = _cls
assert set(SPECIES_MAP.values()) <= set(CLASSES), set(SPECIES_MAP.values()) - set(CLASSES)

# Fallback by the CityGML veg:class when the species is not in the map.
FALLBACK = {"coniferous tree": "spruce_fir", "palm": "palm", "shrub": "shrub"}


def classify(species: str | None, veg_class: str | None = None) -> tuple[str, bool]:
    """Return (class id, matched). matched is False when a fallback was used."""
    words = " ".join(str(species or "").lower().split()).split()
    if not words:
        return "unknown", True
    for n in range(len(words), 0, -1):
        hit = SPECIES_MAP.get(" ".join(words[:n]))
        if hit:
            return hit, True
    return FALLBACK.get((veg_class or "").lower(), "unknown"), False


# ---------------------------------------------------------------------------
# Colour at a date (cyclic linear interpolation over a 365-day year)
# ---------------------------------------------------------------------------
def _doy(md: str) -> int:
    m, d = (int(x) for x in md.split("-"))
    return (date(2025, m, d) - date(2025, 1, 1)).days  # 0..364


def hex_to_rgb(h: str) -> tuple[float, float, float]:
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def colour_at(cls: ColourClass, day_of_year: float) -> tuple[tuple[float, float, float], str]:
    """(rgb 0..1, phase) on a day of the year (0 = 1 January, may be fractional)."""
    pts = [(_doy(md), hex_to_rgb(h), ph) for md, h, ph in cls.keys]
    if len(pts) == 1:
        return pts[0][1], pts[0][2]
    t = day_of_year % 365
    for i, (d0, c0, ph0) in enumerate(pts):
        d1, c1, _ = pts[(i + 1) % len(pts)]
        span = (d1 - d0) % 365 or 365
        if (t - d0) % 365 < span:
            f = ((t - d0) % 365) / span
            return tuple(a + (b - a) * f for a, b in zip(c0, c1)), ph0
    raise AssertionError("unreachable")


def reference_rgb(cls: ColourClass) -> tuple[float, float, float]:
    """Static crown colour: the class's summer (or evergreen) keyframe, else the colour on REFERENCE_DAY."""
    for _md, h, ph in cls.keys:
        if ph in ("summer", "evergreen"):
            return hex_to_rgb(h)
    return colour_at(cls, _doy(REFERENCE_DAY))[0]


def calendar(cls: ColourClass, year: int, utc_offset_h: int = 1) -> list[tuple[str, tuple, str]]:
    """Time-value pairs for one year: [(ISO time with offset, rgb, phase)], from 1 Jan to 1 Jan next year.

    The keyframes are written as they are, plus the interpolated colour at both ends of the year,
    so the series covers the whole year and the Dynamizer start/end match its first/last point.
    """
    off = f"{'+' if utc_offset_h >= 0 else '-'}{abs(utc_offset_h):02d}:00"
    out = []
    start_rgb, start_ph = colour_at(cls, 0)
    if cls.keys[0][0] != "01-01":
        out.append((f"{year}-01-01T00:00:00{off}", start_rgb, start_ph))
    for md, h, ph in cls.keys:
        out.append((f"{year}-{md}T00:00:00{off}", hex_to_rgb(h), ph))
    out.append((f"{year + 1}-01-01T00:00:00{off}", start_rgb, start_ph))
    return out


if __name__ == "__main__":
    for c in CLASSES.values():
        print(f"{c.id:20s} {rgb_to_hex(reference_rgb(c))}  "
              + " ".join(f"{md}:{rgb_to_hex(colour_at(c, _doy(md))[0])}" for md in ("01-15", "04-15", "07-15", "10-25", "11-10")))
