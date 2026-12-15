"""Draw the redesigned cim_wizard_2 architecture (v2) as SVG, then a PNG through headless Chrome.

Run with the webgis env:  python make_diagram_v2.py
Same visual language as make_diagram.py (v1). What changed (5 Dec 2026):
- the feature calculators sit inside the CIM core (core_logic/), not on top of it;
- the application layer offers three ways in: local notebook, local Snakemake, FastAPI;
- the four layers of base_calculator.py (log, profile, scan/contract, parametrized exec) are drawn.
Layers, top to bottom: application layer (with the representation layer on its right), CIM core,
event bus, services outside, data sources.
"""
import math
import subprocess
from html import escape
from pathlib import Path

from PIL import ImageFont

HERE = Path(__file__).parent
W, H = 2400, 1614
FONT = "Noto Sans"
MONO = "Noto Sans Mono"
NOTO = "/usr/share/fonts/truetype/noto/"
REG = ImageFont.truetype(NOTO + "NotoSans-Regular.ttf", 100)
BOLD = ImageFont.truetype(NOTO + "NotoSans-Bold.ttf", 100)
MREG = ImageFont.truetype(NOTO + "NotoSansMono-Regular.ttf", 100)
MBOLD = ImageFont.truetype(NOTO + "NotoSansMono-Bold.ttf", 100)

C = dict(
    ink="#1F2333", soft="#3F4659",
    mint="#CDF3DC", mint_s="#68BD8B",
    green="#36C46B", green_s="#1E8F4C", green_d="#18703C", green_t="#0F2E1B",
    core="#F8CCCC", core_s="#D58C8C",
    orange="#FBB36A", orange_s="#C9813C",
    red="#FF6F6F", red_s="#C64A4A",
    blue="#D2E2FA", blue_s="#86A8DA", blue_i="#EAF1FD",
    app="#D3ECF7", app_s="#78B4D3",
    cream="#F8F2D9", cream_s="#C9BB82",
    grey="#E8EAEF", grey_s="#A6ADBC",
    data="#E4F1E7", data_s="#97C3A1",
    cyl="#CB9CD5", cyl_s="#8A5C98", cyl_top="#DDBDE4",
    teal="#E0F0EF", teal_s="#0B6B6B", teal_t="#0B4F4F",
    white="#FFFFFF",
)
# the four layers of base_calculator.py, same colours as the architecture page
LAYERS = [("log", "#EBE8F6", "#5A4F9C"), ("profile", "#FBEED8", "#9A5A08"),
          ("scan · contract", "#E1EBF7", "#2459A0"), ("parametrized exec", "#DEF1E5", "#23794A")]


def tw(text, size, bold=False, mono=False):
    """Text width in px at this size."""
    f = (MBOLD if bold else MREG) if mono else (BOLD if bold else REG)
    return f.getlength(text) * size / 100


def fit(text_, size, maxw, bold=False, mono=False, floor=11):
    while size > floor and tw(text_, size, bold, mono) > maxw:
        size -= 0.5
    return size


out = []


def add(s):
    out.append(s)


def rect(x, y, w, h, fill, stroke, rx=0, sw=2, dash=None, extra=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d} {extra}/>')


def text(x, y, s, size, bold=False, color=None, anchor="start", rotate=False, italic=False, mono=False):
    color = color or C["ink"]
    weight = ' font-weight="700"' if bold else ""
    style = ' font-style="italic"' if italic else ""
    fam = f' font-family="{MONO}, DejaVu Sans Mono, monospace"' if mono else ""
    tr = f' transform="rotate(-90 {x} {y})"' if rotate else ""
    add(f'<text x="{x}" y="{y}" font-size="{size}"{weight}{style}{fam} fill="{color}" text-anchor="{anchor}"{tr}>{escape(s)}</text>')


def band_label(x, y, h, lines, size=30):
    """Rotated layer label: two lines read bottom to top."""
    cy = y + h / 2
    n = len(lines)
    for i, ln in enumerate(lines):
        lx = x + 30 + i * (size + 6) + (2 - n) * (size + 6) / 2 + size / 2
        text(lx, cy, ln, size, rotate=True, anchor="middle")


def chip(x, y, label, size=15, fill="#FFFFFFCC", stroke="#1E8F4C66", color=None, h=26, bold=False, mono=False):
    w = tw(label, size, bold, mono) + 18
    rect(x, y, w, h, fill, stroke, rx=h / 2, sw=1.5)
    text(x + w / 2, y + h / 2 + size * 0.36, label, size, bold=bold, color=color or C["green_t"], anchor="middle", mono=mono)
    return w


def pill(cx, cy, label, size=15.5):
    """A white label sitting on an arrow."""
    w, h = tw(label, size) + 22, size + 14
    rect(cx - w / 2, cy - h / 2, w, h, C["white"], C["ink"], rx=h / 2, sw=1.6)
    text(cx, cy + size * 0.36, label, size, anchor="middle")


def arrow(points, color=None, sw=3.2):
    color = color or C["ink"]
    d = "M" + " L".join(f"{x} {y}" for x, y in points)
    add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}" stroke-linejoin="round"/>')
    (x1, y1), (x2, y2) = points[-2], points[-1]
    a = math.atan2(y2 - y1, x2 - x1)
    ln, wd = 16, 8
    bx, by = x2 - ln * math.cos(a), y2 - ln * math.sin(a)
    px, py = -math.sin(a) * wd, math.cos(a) * wd
    add(f'<path d="M{x2} {y2} L{bx + px:.1f} {by + py:.1f} L{bx - px:.1f} {by - py:.1f} Z" fill="{color}"/>')


# ================================================================== band A: application layer
rect(16, 16, 1828, 280, C["app"], C["app_s"], rx=36)
band_label(16, 16, 280, ["Application", "layer"], size=26)
text(128, 50, "Three ways in · each one imports core_logic and ends in BaseCalculator.run()", 22, color=C["soft"])

DOORS = [
    (110, "Local notebook", "core_logic/notebooks/*.ipynb",
     [("from core_logic.calculators import HeightCalculator", True),
      ('calc.run("from_dsm_10cm", inputs)  → StepResult', True)],
     "develop, run and test one calculator · you, in JupyterLab",
     "ctx = RunContext.notebook()", ["log → the cell", "sample chunk"]),
    (684, "FastAPI service :8013", "app/",
     [("/calculate → run() at once · at most 500 buildings", False),
      ("/scans · /plans · /preview · /batches → the queue", False)],
     "UI · Cesium · other services",
     "ctx = RunContext.service()", ["supervisor", "warm pool"]),
    (1258, "Local Snakemake", "core_logic/pipeline/Snakefile",
     [("snakemake --cores 8 --configfile run.yaml", True),
      ("--executor local · dry run · one chunk or a city", False)],
     "test a whole pipeline on this machine · you, in a terminal",
     "ctx = RunContext.snakemake()", ["log → runs/<id>/"]),
]
DW, DY, DH = 552, 66, 214
for x, title, path, lines, soft, ctx, extra in DOORS:
    rect(x, DY, DW, DH, C["white"], C["app_s"], rx=18, sw=2.5)
    text(x + 22, DY + 38, title, 23, bold=True)
    text(x + 22, DY + 64, path, 16, color=C["soft"], mono=True)
    for i, (ln, mono) in enumerate(lines):
        text(x + 22, DY + 96 + i * 26, ln, fit(ln, 16, DW - 44, mono=mono), mono=mono)
    text(x + 22, DY + 148, soft, fit(soft, 15, DW - 44), color=C["soft"], italic=True)
    cx = x + 22
    cx += chip(cx, DY + 166, ctx, size=14.5, fill=C["teal"], stroke=C["teal_s"], color=C["teal_t"], bold=True, mono=True) + 8
    for lab in extra:
        cx += chip(cx, DY + 166, lab, size=14.5, fill=C["blue_i"], stroke=C["app_s"], color=C["ink"]) + 8

# representation layer, right of the application layer
rect(1860, 16, 524, 280, C["cream"], C["cream_s"], rx=36)
text(1898, 156, "Representation", 22, rotate=True, anchor="middle")
REPS = [("UI · ui/cim_wizard_2", "pipeline editor · plan, preview, approve · monitor", False),
        ("Cesium visualizer", ":28000 · 3D Tiles · Dynamizers", False),
        ("Grafana (later)", "dashboards on /metrics", True)]
for i, (t, s, dashed) in enumerate(REPS):
    y = 30 + i * 86
    rect(1924, y, 444, 76, "#DCE8FB", C["blue_s"], rx=26, sw=1.5, dash="8 6" if dashed else None)
    text(2146, y + 32, t, 19, bold=True, anchor="middle")
    text(2146, y + 57, s, fit(s, 15, 410), anchor="middle")

# ================================================================== band B: CIM core
CORE_Y, CORE_H = 312, 820
rect(16, CORE_Y, 2368, CORE_H, C["core"], C["core_s"], rx=40)
band_label(16, CORE_Y, CORE_H, ["CIM core", "core_logic/ · one Python package"], size=28)

# -- row 1: registry, batch processing, pipeline orchestration
R1Y, R1H = 352, 180
rect(260, R1Y, 360, R1H, C["blue"], C["blue_s"], rx=8, sw=2)
text(278, R1Y + 34, "Registry · resolver", 20, bold=True)
for i, ln in enumerate(["planning/registry.py", "catalogue from REGISTRY", "run or batch YAML →", "ordered steps · chain ids"]):
    text(278, R1Y + 64 + i * 25, ln, 15.5, color=C["soft"], mono=(i == 0))

BX, BW = 740, 780
rect(BX, R1Y, BW, R1H, C["orange"], C["orange_s"], rx=8, sw=2)
text(BX + 18, R1Y + 32, "Batch processing · planning/", 22, bold=True)
text(BX + 18 + tw("Batch processing · planning/", 22, True) + 14, R1Y + 32, "batches similar work by the server’s power",
     15.5, color=C["soft"])
steps = [("Scanner", "cores · RAM · coverage", "method time & memory"),
         ("Planner", "chunk level L1 / L2", "mode · threads · mem_mb"),
         ("Task scan", "chain per chunk", "cached · shared · new"),
         ("Preview", "grouped jobs · estimate", "user approves → run")]
mw, mg, my = (BW - 36 - 3 * 22) / 4, 22, R1Y + 52
for i, (t, a, b) in enumerate(steps):
    x = BX + 18 + i * (mw + mg)
    rect(x, my, mw, 112, "#FFF4E6", C["orange_s"], rx=10, sw=1.5)
    text(x + mw / 2, my + 30, t, 18, bold=True, anchor="middle")
    text(x + mw / 2, my + 60, a, fit(a, 14.5, mw - 14), color=C["soft"], anchor="middle")
    text(x + mw / 2, my + 84, b, fit(b, 14.5, mw - 14), color=C["soft"], anchor="middle")
    if i < 3:
        ax = x + mw + 2
        add(f'<path d="M{ax} {my + 56} L{ax + 14} {my + 56}" stroke="{C["orange_s"]}" stroke-width="3"/>'
            f'<path d="M{ax + 11} {my + 50} L{ax + 18} {my + 56} L{ax + 11} {my + 62} Z" fill="{C["orange_s"]}"/>')

PX, PW = 1580, 780
rect(PX, R1Y, PW, R1H, C["red"], C["red_s"], rx=8, sw=2)
text(PX + 18, R1Y + 32, "Pipeline orchestration · pipeline/", 22, bold=True)
text(PX + 18, R1Y + 62, "Snakefile · rules/*.smk · step_runner.py · manifests.py", 16.5, bold=True)
text(PX + 18, R1Y + 88, "rules see only manifests {key, rows, sha}; the data stays in the step store", 15.5)
text(PX + 18, R1Y + 112, "Snakemake 9.27.2 · reruns only what changed · dry run → preview", 15.5)
cx = PX + 18
for lab in ["--executor local", "--executor cimw", "group: cheap steps → one job"]:
    cx += chip(cx, R1Y + 130, lab, size=14.5, fill="#FFFFFFD9", stroke=C["red_s"], color=C["ink"], h=28) + 8

# -- row 2: feature calculators, the heart of the core
MY0, MY1 = 556, 1030
rect(110, MY0, 2260, MY1 - MY0, C["mint"], C["mint_s"], rx=30)
text(260, MY0 + 40, "Feature calculators · calculators/", 27)
BAR_Y, BAR_H = 610, 70
rect(134, BAR_Y, 2212, BAR_H, C["green_d"], C["green_d"], rx=6)
text(150, BAR_Y + 30, "base_calculator.py · BaseCalculator", 21, bold=True, color=C["white"], mono=True)
text(150, BAR_Y + 56, "frozen dataclass · run() → StepResult · describe() → catalogue · every method declares inputs, "
     "output, params, coverage, cost and its safe split", 15.5, color="#D7F5E2")
lx = 2330
for name, fill, stroke in reversed(LAYERS):
    w = tw(name, 17, True) + 26
    lx -= w
    rect(lx, BAR_Y + 15, w, 40, fill, stroke, rx=8, sw=2)
    text(lx + w / 2, BAR_Y + 41, name, 17, bold=True, color=stroke, anchor="middle")
    lx -= 10

FAMILIES = [
    ("Geometric", [
        ("Footprint", ["1 gateway"]),
        ("Height", ["1 DSM 10cm", "2 DSM 50cm", "3 municipal", "4 12 m"]),
        ("Storeys", ["1 gateway", "2 dbgt floors", "3 from height"]),
        ("Volume", ["1 footprint × height × storeys"]),
    ], "later: Roof · Wall · Opening · Schedule"),
    ("Energetic", [
        ("Use", ["1 gateway function", "2 dbgt landuse"]),
        ("Period", ["1 gateway year", "2 dbgt epoch"]),
        ("SizeClass", ["1 storeys + use"]),
        ("Archetype", ["1 URBEM rules · seeded"]),
        ("EnergyProfile", ["1 quartiles", "2 catalogue mean"]),
    ], None),
    ("Demographic", [
        ("CensusZone", ["1 census polygons"]),
        ("People", ["1 census share by floor area"]),
        ("Families", ["1 census share by floor area"]),
        ("Address", ["1 civic points · confidence"]),
    ], None),
]
col_w, col_gap, col_x0, y0 = 486, 12, 134, 700


def inherit(mx, y_from):
    """Hollow UML triangle up to the base bar."""
    top = BAR_Y + BAR_H
    add(f'<line x1="{mx}" y1="{y_from}" x2="{mx}" y2="{top + 11}" stroke="{C["green_d"]}" stroke-width="2.5"/>')
    add(f'<path d="M{mx - 9} {top + 11} L{mx + 9} {top + 11} L{mx} {top} Z" fill="{C["mint"]}" stroke="{C["green_d"]}" stroke-width="2.5"/>')


for i, (fam, calcs, later) in enumerate(FAMILIES):
    cx = col_x0 + i * (col_w + col_gap)
    mx = cx + col_w / 2
    inherit(mx, y0 + 4)
    text(mx, y0 + 22, f"{fam} calculators", 19, bold=True, color=C["green_d"], anchor="middle")
    yy = y0 + 32
    name_w = max(tw(n, 18, True) for n, _ in calcs)
    for name, methods in calcs:
        rect(cx, yy, col_w, 40, C["green"], C["green_s"], rx=4, sw=1.5)
        text(cx + 12, yy + 27, name, 18, bold=True, color=C["green_t"])
        x = cx + 12 + name_w + 14
        size = 15
        while x + sum(tw(m, size) + 24 for m in methods) > cx + col_w - 4:
            size -= 0.5
        for m in methods:
            x += chip(x, yy + 7, m, size=size) + 6
        yy += 46
    if later:
        rect(cx, yy, col_w, 40, "none", C["green_s"], rx=4, sw=1.5, dash="7 5")
        text(cx + col_w / 2, yy + 26, later, 16, color=C["green_d"], anchor="middle", italic=True)

rect(134, 972, 1482, 46, "#BFEBD0", C["green_s"], rx=4, sw=1.5)
text(150, 1002, "Other city objects", 18, bold=True, color=C["green_t"])
ox = 150 + tw("Other city objects", 18, True) + 18
for lab in ["Trees: 1 DSM canopy · 2 census class", "crown · species", "Street lamps: 1 DSM 10cm · 2 class default",
            "Relief: DTM grid per chunk"]:
    ox += chip(ox, 982, lab, size=15) + 8

# external calculators: same contract, methods call a ServiceClient
EX = 1640
inherit(EX + 353, 704)
rect(EX, 704, 706, 54, C["green_d"], C["green_d"], rx=6)
text(EX + 16, 728, "ExternalCalculator(BaseCalculator)", 19, bold=True, color=C["white"], mono=True)
text(EX + 16, 750, "methods call a ServiceClient · own I/O lane · cached by fingerprint", 14.5, color="#D7F5E2")
cards = [  # back to front; text sits in each card's visible strip
    (EX + 100, 910, "…", "more services, same contract", False, 936),
    (EX + 50, 840, "Electric grid generator", "from_grid_generator · planned", True, 866),
    (EX, 770, "PV estimator", "from_solar_api · rooftop PV area and yield", False, 770),
]
for x, y, title, sub, dashed, top in cards:
    rect(x, y, 600, 96, C["green"], C["green_s"], sw=1.5)
    if dashed:
        rect(x + 6, y + 6, 588, 84, "none", C["green_t"], sw=1.2, dash="6 5")
    bottom = y + 96 if top != 770 else 866
    mid = (top + bottom) / 2
    text(x + 300, mid - 3, title, 21, bold=True, color=C["green_t"], anchor="middle")
    text(x + 300, mid + 21, sub, 15.5, color=C["green_t"], anchor="middle")

# -- row 3: support modules
R3Y, R3H = 1046, 70
SUPPORT = [(110, 510, "functions/", "pure domain code taken out of the notebooks"),
           (636, 600, "runtime/", "RunContext presets · executors · log · profile"),
           (1252, 1118, "adapters/ · the only I/O",
            "citydb_gateway · datalake · raster windows · step store · process DB · Kafka · ServiceClient")]
for x, w, t, s in SUPPORT:
    rect(x, R3Y, w, R3H, C["blue_i"], C["blue_s"], rx=6, sw=1.5)
    text(x + w / 2, R3Y + 29, t, 19, bold=True, anchor="middle", mono=t.endswith("/"))
    text(x + w / 2, R3Y + 55, s, fit(s, 15.5, w - 24), color=C["soft"], anchor="middle")

# -- the three ways in, as arrows into the core
arrow([(170, DY + DH), (170, BAR_Y - 2)])                       # notebook → calculators
text(156, 450, "import · run()", 17, bold=True, rotate=True, anchor="middle")
arrow([(712, DY + DH), (712, BAR_Y - 2)])                       # FastAPI /calculate → calculators
text(698, 450, "/calculate · run()", 17, bold=True, rotate=True, anchor="middle")
arrow([(1000, DY + DH), (1000, R1Y - 2)])                       # FastAPI → batch processing
pill(1000, 322, "scan · plan · approve")
arrow([(1700, DY + DH), (1700, R1Y - 2)])                       # local Snakemake → pipeline
pill(1700, 322, "rules")
arrow([(BX + BW, 442), (PX - 2, 442)])                          # batch → pipeline
pill(1550, 412, "plan", size=14.5)
arrow([(1970, R1Y + R1H), (1970, BAR_Y - 2)])                   # pipeline → calculators
pill(1970, 578, "step runner · run()")

# ================================================================== Kafka event bus
KY = 1148
rect(16, KY, W - 32, 60, "#2F3542", "#1E232D", rx=30)
text(44, KY + 38, "Event bus · Apache Kafka (KRaft)", 22, bold=True, color=C["white"])
kx = 44 + tw("Event bus · Apache Kafka (KRaft)", 22, True) + 24
for lab in ["cimw.batches", "cimw.jobs", "cimw.metrics", "cimw.results", "datalake.datasets", "citydb.changes"]:
    kx += chip(kx, KY + 16, lab, size=16, fill="#3E4656", stroke="#8C96AA", color="#F1F3F7", h=30) + 10
text(W - 44, KY + 38, "outbox → relay → SSE · cache invalidator · Cesium builder · Solar API", 16, color="#C9D0DC", anchor="end")

add('<g transform="translate(0,264)">')
# ================================================================== band C: services outside
rect(16, 960, W - 32, 140, C["grey"], C["grey_s"], rx=36)
band_label(16, 960, 140, ["Services", "outside"], size=22)
SERV = [("citydb_gateway :8012", "the only door to the 3DCityDB", "read · attribute write · count · index", False),
        ("datalake gateway :8008", "datasets: paged, bbox, coverage", "COG rasters by signed URL", False),
        ("Datalake UI", "ingest wizard", "upload · tag · manifests", False),
        ("Solar API · PV", "GRASS / Actinia on eclab3", "rooftop PV potential", False),
        ("Electric grid generator", "Torino substations, feeders", "planned service", True),
        ("Simulators · co-simulation", "EUReCA · EnergyPlus · mosaik", "read results from the 3DCityDB", False)]
cw = (2364 - 110 - 5 * 14) / 6
for i, (t, a, b, dashed) in enumerate(SERV):
    x = 110 + i * (cw + 14)
    rect(x, 976, cw, 108, C["white"], C["grey_s"], rx=14, sw=1.8, dash="8 6" if dashed else None)
    text(x + cw / 2, 1008, t, fit(t, 20, cw - 20, bold=True), bold=True, anchor="middle")
    text(x + cw / 2, 1038, a, fit(a, 16, cw - 20), color=C["soft"], anchor="middle")
    text(x + cw / 2, 1064, b, fit(b, 16, cw - 20), color=C["soft"], anchor="middle")

# ================================================================== band D: data sources
rect(16, 1116, W - 32, 218, C["data"], C["data_s"], rx=40)
band_label(16, 1116, 218, ["Data source", "layer"], size=26)


def cylinder(x, w, lines, fill=None):
    fill = fill or C["cyl"]
    y, h, e = 1132, 188, 18
    add(f'<path d="M{x} {y + e} L{x} {y + h - e} A{w / 2} {e} 0 0 0 {x + w} {y + h - e} L{x + w} {y + e}" '
        f'fill="{fill}" stroke="{C["cyl_s"]}" stroke-width="2"/>')
    add(f'<ellipse cx="{x + w / 2}" cy="{y + e}" rx="{w / 2}" ry="{e}" fill="{C["cyl_top"]}" stroke="{C["cyl_s"]}" stroke-width="2"/>')
    for i, (s, size, bold) in enumerate(lines):
        text(x + w / 2, y + 66 + i * 27, s, size, bold=bold, anchor="middle")


cylinder(126, 320, [("3DCityDB 4.4", 21, True), ("PostGIS :65432", 16, False),
                    ("city model · 52,003 buildings", 15.5, False), ("results as cimw2_ attributes", 15.5, False)])
cylinder(462, 320, [("Datalake", 21, True), ("semi_datawarehouse :35432 + MinIO", 15, False),
                    ("inputs: CSV, census, URBEM", 15.5, False), ("COG rasters: DSM 10/50 cm, DTM", 15.5, False)])
cylinder(798, 360, [("Version & process DB", 21, True), ("cim_wizard_process · :15432", 16, False),
                    ("runs · versions · queues · lineage", 15.5, False), ("time and memory per method", 15.5, False)],
         fill="#D9A6C9")

sx0 = 1176
for k in range(3):
    o = (2 - k) * 10
    rect(sx0 + o, 1150 + o, 280, 160, "#EBD7EF" if k < 2 else C["cyl"], C["cyl_s"], rx=10, sw=2)
text(sx0 + 140, 1206, "Step store & cache", 21, bold=True, anchor="middle")
text(sx0 + 140, 1234, "Parquet by fingerprint", 16, anchor="middle")
text(sx0 + 140, 1260, "city index · DSM windows", 15.5, anchor="middle")
text(sx0 + 140, 1286, "every step’s result", 15.5, anchor="middle")

cxl, cyl_ = 1500, 1132
cloud = (f"M{cxl + 70} {cyl_ + 150} C{cxl + 10} {cyl_ + 150} {cxl + 5} {cyl_ + 85} {cxl + 60} {cyl_ + 80} "
         f"C{cxl + 55} {cyl_ + 25} {cxl + 140} {cyl_ + 10} {cxl + 180} {cyl_ + 45} "
         f"C{cxl + 210} {cyl_ - 5} {cxl + 320} {cyl_ + 5} {cxl + 320} {cyl_ + 55} "
         f"C{cxl + 400} {cyl_ + 45} {cxl + 430} {cyl_ + 120} {cxl + 370} {cyl_ + 150} "
         f"C{cxl + 380} {cyl_ + 200} {cxl + 270} {cyl_ + 210} {cxl + 240} {cyl_ + 180} "
         f"C{cxl + 200} {cyl_ + 215} {cxl + 100} {cyl_ + 210} {cxl + 70} {cyl_ + 150} Z")
add(f'<path d="{cloud}" fill="{C["cyl_top"]}" stroke="{C["cyl_s"]}" stroke-width="2"/>')
text(cxl + 215, cyl_ + 88, "External data sources", 21, bold=True, anchor="middle")
text(cxl + 215, cyl_ + 116, "OSM · ISTAT census · DBGT", 16, anchor="middle")
text(cxl + 215, cyl_ + 142, "DSM · EPW · GTFS", 16, anchor="middle")
text(cxl + 215, cyl_ + 168, "→ Datalake UI", 15.5, color=C["soft"], anchor="middle", italic=True)

ax0 = 1990
uarrow = (f"M{ax0 + 70} 1322 L{ax0 + 70} 1200 L{ax0} 1200 L{ax0 + 190} 1128 "
          f"L{ax0 + 380} 1200 L{ax0 + 310} 1200 L{ax0 + 310} 1322 Z")
add(f'<path d="{uarrow}" fill="{C["cyl"]}" stroke="{C["cyl_s"]}" stroke-width="2"/>')
text(ax0 + 190, 1236, "User input", 22, bold=True, anchor="middle")
text(ax0 + 190, 1264, "run and batch YAML", 15.5, anchor="middle")
text(ax0 + 190, 1288, "plan edits · approve", 15.5, anchor="middle")
add("</g>")

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
       f'font-family="{FONT}, DejaVu Sans, sans-serif">\n'
       f'<title>cim_wizard_2 architecture v2: calculators at the core, three ways in</title>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
(HERE / "architecture_v2.svg").write_text(svg, encoding="utf-8")

subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                f"--window-size={W},{H}", f"--user-data-dir={HERE}/.chrome", "--screenshot=architecture_v2.png",
                f"file://{HERE}/architecture_v2.svg"], cwd=HERE, capture_output=True, timeout=60)
print("wrote", HERE / "architecture_v2.svg", "and architecture_v2.png")
