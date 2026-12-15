"""Draw the cim_wizard_2 architecture schema as SVG (2400 x 1350), then a PNG through headless Chrome.

Run with the webgis env:  python make_diagram.py
Layers, top to bottom: feature calculator modules, application layer, core (with the
representation layer on its right), services outside cim_wizard_2, data sources.
"""
import subprocess
from html import escape
from pathlib import Path

from PIL import ImageFont

HERE = Path(__file__).parent
W, H = 2400, 1482
FONT = "Noto Sans"
REG = ImageFont.truetype("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", 100)
BOLD = ImageFont.truetype("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", 100)

C = dict(
    ink="#1F2333", soft="#3F4659",
    lav="#DCD0F0", lav_s="#9E8BCB",
    mint="#CDF3DC", mint_s="#68BD8B",
    green="#36C46B", green_s="#1E8F4C", green_d="#18703C", green_t="#0F2E1B",
    core="#F8CCCC", core_s="#D58C8C",
    orange="#FBB36A", orange_s="#C9813C",
    red="#FF6F6F", red_s="#C64A4A",
    purple="#D7A2D3", purple_s="#A26C9F",
    blue="#D2E2FA", blue_s="#86A8DA", blue_i="#EAF1FD",
    app="#D3ECF7", app_s="#78B4D3",
    cream="#F8F2D9", cream_s="#C9BB82",
    grey="#E8EAEF", grey_s="#A6ADBC",
    data="#E4F1E7", data_s="#97C3A1",
    cyl="#CB9CD5", cyl_s="#8A5C98", cyl_top="#DDBDE4",
    white="#FFFFFF",
)


def tw(text, size, bold=False):
    """Text width in px for Noto Sans at this size."""
    return (BOLD if bold else REG).getlength(text) * size / 100


out = []


def add(s):
    out.append(s)


def rect(x, y, w, h, fill, stroke, rx=0, sw=2, dash=None, extra=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d} {extra}/>')


def text(x, y, s, size, bold=False, color=None, anchor="start", rotate=False, italic=False):
    color = color or C["ink"]
    weight = ' font-weight="700"' if bold else ""
    style = ' font-style="italic"' if italic else ""
    tr = f' transform="rotate(-90 {x} {y})"' if rotate else ""
    add(f'<text x="{x}" y="{y}" font-size="{size}"{weight}{style} fill="{color}" text-anchor="{anchor}"{tr}>{escape(s)}</text>')


def band_label(x, y, h, lines, size=30):
    """Rotated layer label, like the old diagram: two lines read bottom to top."""
    cy = y + h / 2
    n = len(lines)
    for i, ln in enumerate(lines):
        lx = x + 30 + i * (size + 6) + (2 - n) * (size + 6) / 2 + size / 2
        text(lx, cy, ln, size, rotate=True, anchor="middle")


def chip(x, y, label, size=15, fill="#FFFFFFCC", stroke="#1E8F4C66", color=None, h=26, bold=False):  # noqa: E501
    w = tw(label, size, bold) + 18
    rect(x, y, w, h, fill, stroke, rx=h / 2, sw=1.5)
    text(x + w / 2, y + h / 2 + size * 0.36, label, size, bold=bold, color=color or C["green_t"], anchor="middle")
    return w


# ------------------------------------------------------------------ band A: feature calculators
rect(16, 16, W - 32, 496, C["lav"], C["lav_s"], rx=40)
band_label(16, 16, 496, ["Feature calculator", "modules"])

# A1: integrated calculators
rect(110, 30, 1530, 468, C["mint"], C["mint_s"], rx=36)
text(144, 70, "Integrated feature calculators", 28)
rect(134, 84, 1482, 62, C["green_d"], C["green_d"], rx=6)
text(150, 110, "BaseCalculator", 21, bold=True, color=C["white"])
text(150 + tw("BaseCalculator", 21, True) + 14, 110,
     "frozen dataclass · run() → StepResult · apply_step() fills only nulls · describe() → catalogue · version",
     17, color=C["white"])
text(150, 134, "every method: @calculator_method(requires, params, cost) · @parallelizable(split, merge, halo) · "
     "writes value + __method + __run", 16, color="#D7F5E2")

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
col_w, col_gap, col_x0, y0 = 486, 12, 134, 170
for i, (fam, calcs, later) in enumerate(FAMILIES):
    cx = col_x0 + i * (col_w + col_gap)
    # inheritance arrow up to the base class (hollow triangle, UML style)
    mx = cx + col_w / 2
    add(f'<line x1="{mx}" y1="{y0 + 4}" x2="{mx}" y2="{158}" stroke="{C["green_d"]}" stroke-width="2.5"/>')
    add(f'<path d="M{mx - 9} 158 L{mx + 9} 158 L{mx} 147 Z" fill="{C["mint"]}" stroke="{C["green_d"]}" stroke-width="2.5"/>')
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

# other city objects (arch §25.6)
rect(134, 438, 1482, 46, "#BFEBD0", C["green_s"], rx=4, sw=1.5)
text(150, 468, "Other city objects", 18, bold=True, color=C["green_t"])
ox = 150 + tw("Other city objects", 18, True) + 18
for lab in ["Trees: 1 DSM canopy · 2 census class", "crown · species", "Street lamps: 1 DSM 10cm · 2 class default",
            "Relief: DTM grid per chunk"]:
    ox += chip(ox, 448, lab, size=15) + 8

# A2: external feature services, cascading cards as in the old diagram
rect(1656, 30, 728, 468, C["mint"], C["mint_s"], rx=36)
text(1690, 70, "External feature services", 28)
rect(1680, 84, 680, 62, C["green_d"], C["green_d"], rx=6)
text(1696, 110, "ExternalCalculator(BaseCalculator)", 21, bold=True, color=C["white"])
text(1696, 134, "methods call a ServiceClient · own I/O lane · cached by fingerprint", 16, color="#D7F5E2")
cards = [  # drawn back to front; text sits in each card's visible strip
    (1792, 330, "…", "more services, same contract", False),
    (1736, 250, "Electric grid generator", "from_grid_generator · planned", True),
    (1680, 170, "PV estimator", "from_solar_api · rooftop PV area and yield", False),
]
for x, y, title, sub, dashed in cards:
    rect(x, y, 560, 100, C["green"], C["green_s"], sw=1.5)
    if dashed:
        rect(x + 6, y + 6, 548, 88, "none", C["green_t"], sw=1.2, dash="6 5")
    top = y + (20 if y != 170 else 0)
    vis = (y + 100) - top
    text(x + 280, top + vis / 2 - 2, title, 22, bold=True, color=C["green_t"], anchor="middle")
    text(x + 280, top + vis / 2 + 22, sub, 16, color=C["green_t"], anchor="middle")

add('<g transform="translate(0,56)">')
# ------------------------------------------------------------------ band B1: application layer
rect(16, 472, 1864, 84, C["app"], C["app_s"], rx=30)
text(44, 506, "Application layer", 24, bold=True)
text(44, 534, "FastAPI :8013 · writes rows, never computes", 16, color=C["soft"])
x = 470
for lab in ["catalogue · pipelines", "batches", "scans", "plans · check", "preview · approve",
            "runs · control", "pool · queues · cache", "SSE events · metrics"]:
    x += chip(x, 499, lab, size=16, fill=C["white"], stroke=C["app_s"], color=C["ink"], h=32) + 10

# ------------------------------------------------------------------ band B2: core
rect(16, 572, 1864, 372, C["core"], C["core_s"], rx=40)
band_label(16, 572, 372, ["Core", "cim_wizard_2"])


def block(y, h, fill, stroke, title, sub):
    rect(110, y, 1190, h, fill, stroke, rx=6, sw=2)
    text(128, y + 34, title, 23, bold=True)
    text(128, y + 60, sub, 16, color=C["soft"])


# batch orchestrator: scanner -> planner -> task scan -> preview
block(588, 112, C["orange"], C["orange_s"], "Batch orchestrator", "batches similar work")
text(128, 588 + 84, "by the server’s power", 16, color=C["soft"])
steps = [("Scanner", "cores · RAM · data coverage", "method time & memory"),
         ("Planner", "chunk level L1 / L2", "mode · threads · mem_mb"),
         ("Task scan", "coverage → chain per chunk", "cached · shared · new"),
         ("Preview", "grouped jobs, estimate;", "user approves → run")]
sx, sw_, sy = 352, 214, 598
for i, (t, a, b) in enumerate(steps):
    x = sx + i * (sw_ + 22)
    rect(x, sy, sw_, 92, "#FFF4E6", C["orange_s"], rx=10, sw=1.5)
    text(x + sw_ / 2, sy + 27, t, 18, bold=True, anchor="middle")
    text(x + sw_ / 2, sy + 52, a, 14.5, color=C["soft"], anchor="middle")
    text(x + sw_ / 2, sy + 73, b, 14.5, color=C["soft"], anchor="middle")
    if i < 3:
        ax = x + sw_ + 3
        add(f'<path d="M{ax} {sy + 46} L{ax + 16} {sy + 46}" stroke="{C["orange_s"]}" stroke-width="3"/>'
            f'<path d="M{ax + 12} {sy + 40} L{ax + 19} {sy + 46} L{ax + 12} {sy + 52} Z" fill="{C["orange_s"]}"/>')

# pipeline orchestrator: Snakemake with manifest-only files
block(712, 112, C["red"], C["red_s"], "Pipeline orchestrator", "Snakemake 9.27.2 · a DAG per batch")
text(128, 712 + 84, "chains calculator methods", 16, color=C["soft"])
px = 440
text(px, 712 + 32, "rules see only manifests {key, rows, sha}: “fake” input and output files", 17, bold=True)
text(px, 712 + 58, "a step gets its data by key, passes its result to the step store, to the next step", 16)
text(px, 712 + 80, "in the same job, or at the end to the 3DCityDB · reruns only what changed · dry run → preview", 16)
cx = px
for lab in ["cimw executor plugin", "cimw logger plugin", "group: cheap steps → one job"]:
    cx += chip(cx, 712 + 88, lab, size=14.5, fill="#FFFFFFD9", stroke=C["red_s"], color=C["ink"], h=22) + 8

# execution: supervisor and warm pool
block(836, 96, C["purple"], C["purple_s"], "Execution", "supervisor · warm worker pool")
text(px, 836 + 30, "Postgres job queue: leases · retries + dead letters · fair share · I/O lane per service", 16.5)
text(px, 836 + 54, "one budget of slots and MB for every batch · a fork per job (~20 ms) · parallel.Runner inside", 16.5)
text(px, 836 + 78, "pause · resize · cancel · timeouts · watchdog · cost per job → performance DB · events → Kafka", 16.5)

# utilities
rect(1316, 588, 548, 344, C["blue"], C["blue_s"], rx=8, sw=2)
text(1590, 620, "Utilities", 23, bold=True, anchor="middle")
utils = ["Catalogue · pipeline library (YAML)", "Registry · resolver · chain ids",
         "Adapters: HTTP clients, the only I/O", "Step store and cache, by fingerprint",
         "Data contracts (pandera)", "Monitor: psutil · Prometheus · logs"]
for i, u in enumerate(utils):
    y = 634 + i * 49
    rect(1336, y, 508, 41, C["blue_i"], C["blue_s"], rx=4, sw=1.2)
    text(1590, y + 27, u, 17, anchor="middle")

# ------------------------------------------------------------------ representation layer (right of core)
rect(1896, 472, 488, 472, C["cream"], C["cream_s"], rx=36)
text(1934, 708, "Representation layer", 26, rotate=True, anchor="middle")
rect(1962, 488, 404, 236, "#DCE8FB", C["blue_s"], rx=30, sw=1.5)
text(2164, 528, "UI · ui/cim_wizard_2", 22, bold=True, anchor="middle")
for i, ln in enumerate(["React Flow graphs", "pipeline editor · batch builder", "plan · preview · approve",
                        "run monitor · dead jobs", "results · dry-run counts"]):
    text(2164, 562 + i * 32, ln, 17, anchor="middle")
rect(1962, 736, 404, 92, "#DCE8FB", C["blue_s"], rx=30, sw=1.5)
text(2164, 774, "Cesium visualizer", 21, bold=True, anchor="middle")
text(2164, 804, ":28000 · 3D Tiles · Dynamizers", 16, anchor="middle")
rect(1962, 840, 404, 92, "#DCE8FB", C["blue_s"], rx=30, sw=1.5, dash="8 6")
text(2164, 878, "Grafana (later)", 21, bold=True, anchor="middle")
text(2164, 908, "dashboards on /metrics", 16, anchor="middle")

add("</g>")
# ------------------------------------------------------------------ Kafka event bus (arch §25.8)
KY = 1016
rect(16, KY, W - 32, 60, "#2F3542", "#1E232D", rx=30)
text(44, KY + 38, "Event bus · Apache Kafka (KRaft)", 22, bold=True, color=C["white"])
kx = 44 + tw("Event bus · Apache Kafka (KRaft)", 22, True) + 24
for lab in ["cimw.batches", "cimw.jobs", "cimw.metrics", "cimw.results", "datalake.datasets", "citydb.changes"]:
    kx += chip(kx, KY + 16, lab, size=16, fill="#3E4656", stroke="#8C96AA", color="#F1F3F7", h=30) + 10
text(W - 44, KY + 38, "outbox → relay → SSE · cache invalidator · Cesium builder · Solar API", 16, color="#C9D0DC", anchor="end")
add('<g transform="translate(0,132)">')
# ------------------------------------------------------------------ band C: services outside cim_wizard_2
rect(16, 960, W - 32, 140, C["grey"], C["grey_s"], rx=36)
band_label(16, 960, 140, ["Services", "outside"], size=22)
SERV = [("citydb_gateway :8012", "the only door to the 3DCityDB", "read · attribute write · count · index", False),
        ("datalake gateway :8008", "datasets: paged, bbox, coverage", "COG rasters by signed URL", False),
        ("Solar API · PV", "GRASS / Actinia on eclab3", "rooftop PV potential", False),
        ("Electric grid generator", "Torino substations, feeders", "planned service", True),
        ("Simulators · co-simulation", "EUReCA · EnergyPlus · mosaik", "read results from the 3DCityDB", False)]
cw = (2384 - 110 - 4 * 14) / 5
for i, (t, a, b, dashed) in enumerate(SERV):
    x = 110 + i * (cw + 14)
    rect(x, 976, cw, 108, C["white"], C["grey_s"], rx=14, sw=1.8, dash="8 6" if dashed else None)
    text(x + cw / 2, 1008, t, 20, bold=True, anchor="middle")
    text(x + cw / 2, 1038, a, 16, color=C["soft"], anchor="middle")
    text(x + cw / 2, 1064, b, 16, color=C["soft"], anchor="middle")

# ------------------------------------------------------------------ band D: data sources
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
cylinder(462, 320, [("semi_datawarehouse", 21, True), ("PostGIS :35432 + MinIO", 16, False),
                    ("inputs: CSV, census, URBEM", 15.5, False), ("COG rasters: DSM 10/50 cm, DTM", 15.5, False)])
cylinder(798, 360, [("Process & performance DB", 21, True), ("cim_wizard_process · :15432", 16, False),
                    ("queues · plans · lineage", 15.5, False), ("time and memory per method", 15.5, False)],
         fill="#D9A6C9")

# step store: a stack of files
sx0 = 1176
for k in range(3):
    o = (2 - k) * 10
    rect(sx0 + o, 1150 + o, 280, 160, "#EBD7EF" if k < 2 else C["cyl"], C["cyl_s"], rx=10, sw=2)
text(sx0 + 140, 1206, "Step store & cache", 21, bold=True, anchor="middle")
text(sx0 + 140, 1234, "Parquet by fingerprint", 16, anchor="middle")
text(sx0 + 140, 1260, "city index · DSM windows", 15.5, anchor="middle")
text(sx0 + 140, 1286, "every step’s result", 15.5, anchor="middle")

# external data: a cloud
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
text(cxl + 215, cyl_ + 168, "→ ingest wizard", 15.5, color=C["soft"], anchor="middle", italic=True)

# user input: an up arrow
ax0 = 1990
arrow = (f"M{ax0 + 70} 1322 L{ax0 + 70} 1200 L{ax0} 1200 L{ax0 + 190} 1128 "
         f"L{ax0 + 380} 1200 L{ax0 + 310} 1200 L{ax0 + 310} 1322 Z")
add(f'<path d="{arrow}" fill="{C["cyl"]}" stroke="{C["cyl_s"]}" stroke-width="2"/>')
text(ax0 + 190, 1236, "User input", 22, bold=True, anchor="middle")
text(ax0 + 190, 1264, "pipelines · batch YAML", 15.5, anchor="middle")
text(ax0 + 190, 1288, "plan edits · approve", 15.5, anchor="middle")

add("</g>")
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
       f'font-family="{FONT}, DejaVu Sans, sans-serif">\n'
       f'<title>cim_wizard_2 architecture</title>\n'
       f'<rect width="{W}" height="{H}" fill="#FFFFFF"/>\n' + "\n".join(out) + "\n</svg>\n")
(HERE / "architecture.svg").write_text(svg, encoding="utf-8")

subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                f"--window-size={W},{H}", f"--user-data-dir={HERE}/.chrome", "--screenshot=architecture.png",
                f"file://{HERE}/architecture.svg"], cwd=HERE, capture_output=True, timeout=60)
print("wrote", HERE / "architecture.svg", "and architecture.png")
