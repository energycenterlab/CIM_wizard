"""Slide figure: store each point once and let surfaces reference it (vs. 3DCityDB's polygon-per-surface).

Worked example: octagonal footprint (8 vertices), 6 storeys, walls split per storey.
Writes shared_points.html, renders it with headless Chrome (1920x1080 @2x) and saves shared_points.jpg.
"""
import math
import subprocess
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
W, H = 1920, 1080

# ---- the numbers ---------------------------------------------------------------------------
N_V, N_S = 8, 6                              # footprint vertices, storeys
walls = N_V * N_S                            # 48 wall quads
surfaces = walls + 2                         # + roof + ground
today_pts = walls * 5 + 2 * (N_V + 1)        # closed rings repeat the first point: 258
shared_pts = N_V * (N_S + 1)                 # 7 levels x 8 = 56
refs = walls * 4 + 2 * N_V                   # 208 point references
today_b = today_pts * 24                     # 3 doubles per point
shared_b = shared_pts * 24 + refs * 4        # + 4-byte local point ids
CITY = 50_000
saving = 1 - shared_b / today_b
assert (today_pts, shared_pts, refs, today_b, shared_b) == (258, 56, 208, 6192, 2176)

# ---- the 3D building (SVG) -----------------------------------------------------------------
CX, CY, R, SQ, SH = 215, 448, 165, 0.40, 58   # centre, radius, footprint squash, storey height
ORANGE, BLUE, AQUA = "#eb6834", "#2a78d6", "#1baf7a"


def pt(i, k):
    """Screen position of footprint vertex i (1..8) at level k (0..6)."""
    a = math.radians(90 + (2 - i) * 45)
    return CX + R * math.cos(a), CY + SQ * R * math.sin(a) - k * SH


def poly(points, fill, stroke="#5f5e59", sw=1.3, extra=""):
    p = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return f'<polygon points="{p}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round" {extra}/>'


shade = {8: "#ecebe6", 1: "#e0dfd9", 2: "#d2d1ca", 3: "#c4c3bc"}   # visible walls, lit from the left
hl = {(1, 1), (2, 1), (1, 2), (2, 2)}                              # walls touching point 10
svg = []
for s in range(1, N_S + 1):
    for i in (8, 3, 1, 2):
        j = i % N_V + 1
        quad = [pt(i, s - 1), pt(j, s - 1), pt(j, s), pt(i, s)]
        svg.append(poly(quad, shade[i]))
        if (i, s) in hl:
            svg.append(poly(quad, AQUA, stroke=AQUA, sw=2, extra='fill-opacity="0.30"'))
svg.append(poly([pt(i, N_S) for i in range(1, N_V + 1)], "#f7f6f2"))
for k in range(N_S + 1):                                           # point dots
    for i in ((8, 1, 2, 3, 4) if k < N_S else range(1, N_V + 1)):
        x, y = pt(i, k)
        svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.6" fill="#2b2a27"/>')
for k in range(N_S + 1):                                           # level labels z0..z6
    x, y = pt(4, k)
    svg.append(f'<text x="{x + 12:.1f}" y="{y + 5:.1f}" class="lab">z{k}</text>')
for s in range(1, N_S + 1):                                        # storey labels s1..s6
    x, y = pt(8, s)
    svg.append(f'<text x="{x - 10:.1f}" y="{y + SH / 2 + 5:.1f}" class="lab" text-anchor="end">s{s}</text>')
for i, (dx, dy) in {8: (0, 22), 1: (-8, 22), 2: (0, 26), 3: (8, 22), 4: (0, 22)}.items():
    x, y = pt(i, 0)
    svg.append(f'<text x="{x + dx:.1f}" y="{y + dy:.1f}" class="vno" text-anchor="middle">{i}</text>')
for i, name in ((1, "wall 1"), (2, "wall 2")):
    (x1, y1), (x2, y2) = pt(i, 0), pt(i + 1, 0)
    svg.append(f'<text x="{(x1 + x2) / 2:.1f}" y="{(y1 + y2) / 2 + 34:.1f}" class="lab" text-anchor="middle">{name}</text>')
x, y = pt(2, 1)                                                    # point 10 = vertex 2, level 1
svg.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="10" fill="{AQUA}" stroke="#fff" stroke-width="3"/>')
svg.append(f'<rect x="{x + 16:.1f}" y="{y - 30:.1f}" width="74" height="28" rx="14" fill="#fff" stroke="{AQUA}" stroke-width="2"/>')
svg.append(f'<text x="{x + 53:.1f}" y="{y - 10:.1f}" class="pill" text-anchor="middle">pt 10</text>')
BUILDING = f'<svg viewBox="0 0 430 560" width="369" height="480">{"".join(svg)}</svg>'

# ---- tables --------------------------------------------------------------------------------
P10 = '<span class="chip">x2 y2 z1</span>'


def c(i, k):
    return P10 if (i, k) == (2, 1) else f"x{i} y{i} z{k}"


def ring_today(i, s):
    j = i % N_V + 1
    r = [c(i, s - 1), c(j, s - 1), c(j, s), c(i, s), c(i, s - 1)]
    return "(" + ", ".join(r) + ")"


def pid(i, k):
    return 8 * k + i


def ring_shared(i, s):
    j = i % N_V + 1
    ids = [pid(i, s - 1), pid(j, s - 1), pid(j, s), pid(i, s)]
    return "[" + ", ".join(f'<span class="chip ref">{n}</span>' if n == 10 else str(n) for n in ids) + "]"


rows = [(1, 1), (2, 1), (1, 2), (2, 2)]
today_rows = "".join(f"<tr><td class='nm'>wall {i} · s{s}</td><td>{ring_today(i, s)}</td></tr>" for i, s in rows)
today_rows += "<tr class='more'><td class='nm'>⋮</td><td>⋮</td></tr>"
today_rows += ("<tr><td class='nm'>roof</td><td>(x1 y1 z6, x2 y2 z6, … , x8 y8 z6, x1 y1 z6)</td></tr>"
               "<tr><td class='nm'>ground</td><td>(x1 y1 z0, x8 y8 z0, … , x2 y2 z0, x1 y1 z0)</td></tr>")

surf_rows = "".join(f"<tr><td class='nm'>wall {i} · s{s}</td><td>{ring_shared(i, s)}</td></tr>" for i, s in rows)
surf_rows += "<tr class='more'><td class='nm'>⋮</td><td>⋮</td></tr>"
surf_rows += ("<tr><td class='nm'>roof</td><td>[49, 50, … , 56]</td></tr>"
              "<tr><td class='nm'>ground</td><td>[1, 8, … , 2]</td></tr>")

pt_rows = ""
for item in [(1, 0), (2, 0), (3, 0), None, (1, 1), (2, 1), (3, 1), None, (2, 2), None, (8, 6)]:
    if item is None:
        pt_rows += "<tr class='more'><td>⋮</td><td></td><td></td><td></td></tr>"
        continue
    i, k = item
    n = pid(i, k)
    cls = " id='p10' class='hit'" if n == 10 else ""
    pt_rows += f"<tr{cls}><td class='id'>{n}</td><td>x{i}</td><td>y{i}</td><td>z{k}</td></tr>"

# ---- page ----------------------------------------------------------------------------------
HTML = f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root {{ --ink:#0b0b0b; --ink2:#52514e; --ink3:#7d7c77; --line:#dedcd5; --card:#fcfcfb; --bg:#f2f1ec;
        --orange:{ORANGE}; --blue:{BLUE}; --aqua:{AQUA}; }}
* {{ box-sizing:border-box; margin:0; padding:0; }}
body {{ width:{W}px; height:{H}px; background:var(--bg); color:var(--ink); font-family:"Noto Sans","DejaVu Sans",sans-serif;
       padding:30px 56px 0; overflow:hidden; }}
h1 {{ font-size:44px; font-weight:700; letter-spacing:-0.5px; }}
.sub {{ font-size:21px; color:var(--ink2); margin-top:6px; }}
.main {{ display:grid; grid-template-columns:430px 1fr 1fr; gap:26px; margin-top:20px; height:590px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px 24px; position:relative; }}
.tag {{ display:inline-flex; align-items:center; gap:9px; font-size:15px; font-weight:700; letter-spacing:1.2px;
        text-transform:uppercase; color:var(--ink2); }}
.sw {{ width:14px; height:14px; border-radius:4px; display:inline-block; }}
h2 {{ font-size:25px; font-weight:700; margin:8px 0 14px; line-height:1.2; }}
.cap {{ font-size:17px; color:var(--ink2); line-height:1.45; }}
.cap b {{ color:var(--ink); }}
table {{ border-collapse:collapse; font-family:"DejaVu Sans Mono",monospace; font-size:15.5px; }}
th {{ font-family:"Noto Sans",sans-serif; font-size:13px; font-weight:700; color:var(--ink3); text-transform:uppercase;
      letter-spacing:0.8px; text-align:left; padding:0 10px 7px; border-bottom:1.5px solid var(--line); }}
td {{ padding:6px 10px; white-space:nowrap; border-bottom:1px solid #eceae4; }}
td.nm {{ font-family:"Noto Sans",sans-serif; font-size:15px; color:var(--ink2); }}
tr.more td {{ color:var(--ink3); padding:1px 10px; border-bottom:none; line-height:1; }}
.chip {{ background:rgba(27,175,122,0.20); border:1.5px solid var(--aqua); border-radius:6px; padding:0 4px; font-weight:700; }}
.ref {{ padding:0 6px; }}
.tbl {{ background:#fff; border:1px solid var(--line); border-radius:10px; padding:12px 6px 8px; }}
.tname {{ font-family:"DejaVu Sans Mono",monospace; font-size:15px; font-weight:700; margin:0 0 6px 10px; }}
.tname span {{ font-family:"Noto Sans",sans-serif; font-weight:400; color:var(--ink3); font-size:14px; }}
#p10 td {{ background:rgba(27,175,122,0.20); font-weight:700; }}
#p10 td:first-child {{ box-shadow:inset 4px 0 0 var(--aqua); }}
.td-id, td.id {{ color:var(--ink); font-weight:700; }}
.pair {{ display:flex; gap:70px; align-items:flex-start; }}
.note {{ margin-top:14px; }}
.bottom {{ display:grid; grid-template-columns:540px 1fr 470px; gap:26px; margin-top:20px; }}
.bottom .card {{ padding:18px 24px; }}
.kpi {{ display:grid; grid-template-columns:120px auto auto auto; column-gap:22px; row-gap:10px; align-items:baseline; margin-top:12px; }}
.kpi .h {{ font-size:13px; font-weight:700; color:var(--ink3); text-transform:uppercase; letter-spacing:0.8px; display:flex; align-items:center; gap:7px; }}
.kpi .l {{ font-size:16px; color:var(--ink2); line-height:1.25; }}
.kpi .v {{ font-size:32px; font-weight:700; white-space:nowrap; }}
.kpi .v small {{ font-size:19px; }}
.kpi .d {{ white-space:nowrap; font-size:18px; font-weight:700; color:var(--ink); background:#e9f1fb; border-radius:8px; padding:2px 10px; }}
.bars {{ margin-top:14px; display:grid; grid-template-columns:120px 1fr; row-gap:12px; column-gap:14px; align-items:center; }}
.bars .l {{ font-size:16px; color:var(--ink2); text-align:right; }}
.bar {{ height:26px; border-radius:0 4px 4px 0; display:flex; align-items:center; }}
.bar + .v {{ font-size:18px; font-weight:700; margin-left:12px; white-space:nowrap; }}
.brow {{ display:flex; align-items:center; }}
ul {{ list-style:none; margin-top:12px; }}
li {{ font-size:16px; color:var(--ink2); line-height:1.4; margin-bottom:9px; padding-left:20px; position:relative; }}
li::before {{ content:""; position:absolute; left:2px; top:10px; width:8px; height:8px; border-radius:50%; background:var(--ink3); }}
li b {{ color:var(--ink); }}
.foot {{ font-size:14px; color:var(--ink3); margin-top:14px; }}
svg .lab {{ font:13px "Noto Sans",sans-serif; fill:#7d7c77; }}
svg .vno {{ font:700 14px "Noto Sans",sans-serif; fill:#2b2a27; }}
svg .pill {{ font:700 14px "DejaVu Sans Mono",monospace; fill:#0b0b0b; }}
#links {{ position:absolute; left:0; top:0; pointer-events:none; overflow:visible; }}
</style></head><body>
<h1>Store each point once — let surfaces refer to it</h1>
<div class="sub">3DCityDB writes a vertex inside every polygon that touches it. A shared point table + point references removes the repetition.</div>

<div class="main">
  <div class="card">
    <div class="tag">Example building</div>
    <h2 style="margin-bottom:0">8-vertex footprint · 6 storeys</h2>
    <div style="margin:6px 0 0; text-align:center">{BUILDING}</div>
  </div>

  <div class="card">
    <div class="tag"><span class="sw" style="background:var(--orange)"></span>Today · 3DCityDB</div>
    <h2>Every surface stores its own coordinates</h2>
    <div class="tbl"><table>
      <tr><th>surface</th><th>geometry · POLYGON Z</th></tr>
      {today_rows}
    </table></div>
    <div class="cap note">Point 10 <span class="chip">x2 y2 z1</span> is written <b>5 times</b>: once in each of the
      4 walls around it, plus once more because <i>wall 2 · s2</i> repeats its first point to close the ring.<br>
      <b>{surfaces} polygons → {today_pts} coordinate triples.</b></div>
    <div class="cap" style="margin-top:18px; font-size:15px; color:var(--ink3); border-top:1px solid var(--line); padding-top:12px">
      3DCityDB 4 keeps one <span style="font-family:'DejaVu Sans Mono'">surface_geometry</span> row per polygon (as above);
      3DCityDB 5 packs a building's surfaces into one <span style="font-family:'DejaVu Sans Mono'">geometry_data</span> value,
      but every polygon inside it still carries its own coordinates.</div>
  </div>

  <div class="card" id="prop">
    <div class="tag"><span class="sw" style="background:var(--blue)"></span>Proposal · shared points</div>
    <h2>Surfaces keep only point ids</h2>
    <div class="pair">
      <div class="tbl"><div class="tname">surface</div><table>
        <tr><th>name</th><th>ring · pt_id</th></tr>
        {surf_rows}
      </table></div>
      <div class="tbl"><div class="tname">point</div><table>
        <tr><th>pt_id</th><th>x</th><th>y</th><th>z</th></tr>
        {pt_rows}
      </table></div>
    </div>
    <div class="cap note">Point 10 is <b>stored once</b> and referenced 4 times; rings close implicitly.<br>
      <b>{shared_pts} points (7 levels × 8) + {refs} references.</b></div>
    <svg id="links"></svg>
  </div>
</div>

<div class="bottom">
  <div class="card">
    <div class="tag">One building</div>
    <div class="kpi">
      <div></div>
      <div class="h"><span class="sw" style="background:var(--orange)"></span>Today</div>
      <div class="h"><span class="sw" style="background:var(--blue)"></span>Shared</div>
      <div></div>
      <div class="l">Coordinate triples</div><div class="v">{today_pts}</div><div class="v">{shared_pts}</div>
        <div class="d">{today_pts / shared_pts:.1f}× fewer</div>
      <div class="l">Storage</div><div class="v">{today_b / 1000:.1f} <small>KB</small></div><div class="v">{shared_b / 1000:.1f} <small>KB</small></div>
        <div class="d">−{saving * 100:.0f} %</div>
    </div>
  </div>

  <div class="card">
    <div class="tag">City scale · {CITY:,} such buildings</div>
    <div class="bars">
      <div class="l">Today</div>
      <div class="brow"><div class="bar" style="width:{300:.0f}px;background:var(--orange)"></div>
        <div class="v">{today_b * CITY / 1e6:.0f} MB · {today_pts * CITY / 1e6:.1f} M points</div></div>
      <div class="l">Shared points</div>
      <div class="brow"><div class="bar" style="width:{300 * shared_b / today_b:.0f}px;background:var(--blue)"></div>
        <div class="v">{shared_b * CITY / 1e6:.0f} MB · {shared_pts * CITY / 1e6:.1f} M points</div></div>
    </div>
    <div class="cap" style="margin-top:16px">Each extra storey adds <b>40</b> coordinate triples today, only <b>8</b> with shared points —
      the taller and bigger the city, the larger the gap. 1 M buildings: <b>{today_b * 1e6 / 1e9:.1f} GB → {shared_b * 1e6 / 1e9:.1f} GB</b>.</div>
  </div>

  <div class="card">
    <div class="tag">Beyond storage</div>
    <ul>
      <li><b>Watertight by design</b> — adjacent surfaces share the exact same point: no gaps, no slivers.</li>
      <li><b>Edit once</b> — move a point and every surface using it follows.</li>
      <li><b>Proven idea</b> — CityJSON stores geometry this way (one shared vertex list).</li>
    </ul>
  </div>
</div>
<div class="foot">Walls split per storey: 8 × 6 = 48 walls + roof + ground = 50 surfaces. Coordinates: 3 × 8-byte doubles;
  references: 4-byte point ids local to the building. PostGIS headers and row overheads not counted.</div>

<script>
(function () {{
  const card = document.getElementById('prop'), svg = document.getElementById('links');
  const cr = card.getBoundingClientRect();
  svg.setAttribute('width', cr.width); svg.setAttribute('height', cr.height);
  const target = document.querySelector('#p10 td').getBoundingClientRect();
  const stbl = document.querySelector('#prop .tbl').getBoundingClientRect();
  const tx = target.left - cr.left - 4, ty = target.top + target.height / 2 - cr.top;
  let d = '';
  document.querySelectorAll('.chip.ref').forEach(ch => {{
    const r = ch.getBoundingClientRect();
    const sx = stbl.right - cr.left + 1, sy = r.top + r.height / 2 - cr.top;
    const mx = (sx + tx) / 2;
    d += `<path d="M${{sx}},${{sy}} C${{mx}},${{sy}} ${{mx}},${{ty}} ${{tx}},${{ty}}" fill="none" stroke="{AQUA}" stroke-width="2.2"/>`;
    d += `<circle cx="${{sx}}" cy="${{sy}}" r="3" fill="{AQUA}"/>`;
  }});
  d += `<path d="M${{tx}},${{ty}} l-9,-5 v10 z" fill="{AQUA}"/>`;
  svg.innerHTML = d;
}})();
</script>
</body></html>"""

(HERE / "shared_points.html").write_text(HTML)
subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                f"--window-size={W},{H}", "--force-device-scale-factor=2", f"--user-data-dir={HERE}/.chrome",
                f"--screenshot={HERE}/shared_points.png", f"file://{HERE}/shared_points.html"],
               check=True, capture_output=True)
Image.open(HERE / "shared_points.png").convert("RGB").save(HERE / "shared_points.jpg", quality=93, subsampling=0)
print("wrote", HERE / "shared_points.jpg")
