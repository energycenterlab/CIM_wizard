"""Slide 2: the shared-points idea measured on the Torino 3DCityDB (results.json from measure.py).

Writes measured.html, renders it with headless Chrome (1920x1080 @2x) and saves measured.jpg.
"""
import json
import subprocess
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
W, H = 1920, 1080
R = json.loads((HERE / "results.json").read_text())
city, st, v4, rd, sm = R["city"], R["storage"], R["v4_real"], R["reads"], R["sample"]

MB = 1e6
storage = [  # label, sub-label, MB, family
    ("3DCityDB today", "surface_geometry rows + 7 indexes", (v4["heap_bytes"] + v4["index_bytes_est"]) / MB, "t"),
    ("A · polygon per row", "minimal: id, building, geometry", sum(st["A"].values()) / MB, "t"),
    ("B · shared point table", "points + one row per reference", sum(st["B"].values()) / MB, "p"),
    ("C · points per building", "vertex + index arrays (CityJSON-like)", sum(st["C"].values()) / MB, "p"),
]
reads = [
    ("A · stored polygons", "read as they are", rd["A stored polygons"], "t"),
    ("B · join + rebuild", "3-table join, then build polygons", rd["B join + rebuild"], "p"),
    ("C · rebuild in the DB", "decode arrays to PostGIS polygons", rd["C arrays + rebuild"], "p"),
    ("C · no rebuild", "client decodes (CityJSON, 3D Tiles)", rd["C arrays, no rebuild"], "p"),
]
assert len({tuple(rd[k]["check"]) for k in list(rd)[:3]}) == 1          # A, B, C rebuild return the same polygons


def bars(rows, value, fmt, maxw=430):
    top = max(value(r) for r in rows)
    out = []
    for r in rows:
        label, sub, _, fam = r
        v = value(r)
        w = max(3, maxw * v / top)
        out.append(f"""<div class="bl"><div class="n">{label}</div><div class="s">{sub}</div></div>
          <div class="brow"><div class="bar {fam}" style="width:{w:.0f}px"></div><div class="v">{fmt(v)}</div></div>""")
    return "".join(out)


storage_html = bars(storage, lambda r: r[2], lambda v: f"{v:.1f} MB" if v < 10 else f"{v:.0f} MB")
reads_html = bars(reads, lambda r: r[2]["all_2000_ms"], lambda v: f"{v:,.0f} ms")
singles = " · ".join(f"{lab.split(' · ')[0]} {row['one_building_ms']:.2f} ms" if lab[0] != "C" else
                     f"{lab.replace(' · ', ' ')} {row['one_building_ms']:.2f} ms" for lab, _, row, _ in reads)

a_ms, b_ms = rd["A stored polygons"]["all_2000_ms"], rd["B join + rebuild"]["all_2000_ms"]
c_ms, c0_ms = rd["C arrays + rebuild"]["all_2000_ms"], rd["C arrays, no rebuild"]["all_2000_ms"]
a_mb, b_mb, c_mb = (sum(st[k].values()) / MB for k in "ABC")
v4_mb = storage[0][2]
per_poly = (v4["heap_bytes"] + v4["index_bytes_est"]) / v4["polygon_rows"]

HTML = f"""<!doctype html><html><head><meta charset="utf-8"><style>
:root {{ --ink:#0b0b0b; --ink2:#52514e; --ink3:#7d7c77; --line:#dedcd5; --card:#fcfcfb; --bg:#f2f1ec;
        --orange:#eb6834; --blue:#2a78d6; }}
* {{ box-sizing:border-box; margin:0; padding:0; }}
body {{ width:{W}px; height:{H}px; background:var(--bg); color:var(--ink); font-family:"Noto Sans","DejaVu Sans",sans-serif;
       padding:30px 56px 0; overflow:hidden; }}
h1 {{ font-size:44px; font-weight:700; letter-spacing:-0.5px; }}
.sub {{ font-size:21px; color:var(--ink2); margin-top:6px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:20px 24px; }}
.tag {{ font-size:15px; font-weight:700; letter-spacing:1.2px; text-transform:uppercase; color:var(--ink2);
        display:flex; align-items:center; gap:9px; }}
.kpis {{ display:grid; grid-template-columns:1fr 1fr 1.25fr; gap:26px; margin-top:26px; }}
.big {{ font-size:46px; font-weight:700; margin-top:6px; letter-spacing:-0.5px; }}
.big small {{ font-size:24px; color:var(--ink2); font-weight:400; }}
.cap {{ font-size:17px; color:var(--ink2); line-height:1.45; margin-top:4px; }}
.cap b {{ color:var(--ink); }}
.charts {{ display:grid; grid-template-columns:1fr 1fr; gap:26px; margin-top:26px; }}
.charts .card {{ padding:24px 26px; }}
h2 {{ font-size:24px; font-weight:700; margin:6px 0 16px; }}
.grid {{ display:grid; grid-template-columns:250px 1fr; row-gap:22px; column-gap:16px; align-items:center; }}
.bl .n {{ font-size:17px; font-weight:700; }}
.bl .s {{ font-size:14px; color:var(--ink3); }}
.brow {{ display:flex; align-items:center; }}
.bar {{ height:24px; border-radius:0 4px 4px 0; }}
.bar.t {{ background:var(--orange); }} .bar.p {{ background:var(--blue); }}
.v {{ font-size:18px; font-weight:700; margin-left:12px; white-space:nowrap; }}
.legend {{ display:flex; gap:22px; font-size:15px; color:var(--ink2); margin-left:auto; text-transform:none;
           letter-spacing:0; font-weight:400; }}
.sw {{ width:14px; height:14px; border-radius:4px; display:inline-block; vertical-align:-2px; margin-right:7px; }}
.note {{ font-size:15px; color:var(--ink3); margin-top:22px; }}
.verdict {{ margin-top:26px; display:flex; gap:20px; align-items:flex-start; border-left:6px solid var(--blue); }}
.verdict .h {{ font-size:22px; font-weight:700; white-space:nowrap; }}
.verdict .t {{ font-size:18px; color:var(--ink2); line-height:1.45; }}
.verdict .t b {{ color:var(--ink); }}
.foot {{ font-size:13.5px; color:var(--ink3); margin-top:12px; line-height:1.4; }}
</style></head><body>
<h1>Measured on Torino: 52,003 buildings in 3DCityDB 4.4</h1>
<div class="sub">LoD2 walls, roofs and grounds: {city['polygons'] / 1e6:.2f} M polygons. Storage layouts compared on a 2,000-building sample.</div>

<div class="kpis">
  <div class="card"><div class="tag">Points, whole city</div>
    <div class="big">{city['stored_points'] / 1e6:.1f} M <small>→</small> {city['distinct_exact_per_building'] / 1e6:.2f} M</div>
    <div class="cap">stored today vs. distinct per building: <b>{city['stored_points'] / city['distinct_exact_per_building']:.1f}× fewer</b>.
      Also sharing between buildings (party walls) adds little: {city['distinct_mm_citywide'] / 1e6:.2f} M.</div></div>
  <div class="card"><div class="tag">No snapping needed</div>
    <div class="big">{city['distinct_exact_per_building'] / 1e6:.3f} M <small>vs</small> {city['distinct_mm_per_building'] / 1e6:.3f} M</div>
    <div class="cap">distinct points matched exactly vs. rounded to the millimetre: shared corners are already
      <b>bit-identical</b>, so points can be shared without changing a coordinate.</div></div>
  <div class="card"><div class="tag">Bigger duplication: whole polygons</div>
    <div class="big">{city['zone_identical_copies'] / 1e6:.2f} M <small>polygons stored twice</small></div>
    <div class="cap">Every building polygon is copied byte for byte as an Energy ADE thermal-zone boundary:
      <b>{city['zone_geometry_bytes'] / 1e6:.0f} MB</b> of geometry, <b>≈ {city['zone_identical_copies'] * per_poly / 1e9:.1f} GB</b>
      with surface_geometry rows and indexes.</div></div>
</div>

<div class="charts">
  <div class="card">
    <div class="tag">Storage · 2,000 buildings
      <span class="legend"><span><span class="sw" style="background:var(--orange)"></span>today</span>
      <span><span class="sw" style="background:var(--blue)"></span>shared points</span></span></div>
    <h2>Table + indexes, MB</h2>
    <div class="grid">{storage_html}</div>
    <div class="note">A shared point table (B) is <b>bigger</b> than polygons: each point and each reference becomes a row
      with its own header and index entry.</div>
  </div>
  <div class="card">
    <div class="tag">Read time · 2,000 buildings
      <span class="legend"><span><span class="sw" style="background:var(--orange)"></span>today</span>
      <span><span class="sw" style="background:var(--blue)"></span>shared points</span></span></div>
    <h2>Server time to deliver all polygons, ms</h2>
    <div class="grid">{reads_html}</div>
    <div class="note">One building: {singles}.</div>
  </div>
</div>

<div class="card verdict">
  <div class="h">Verdict</div>
  <div class="t">Share points <b>inside each building</b> (C), not in one city-wide table (B). C is <b>{a_mb / c_mb:.0f}× smaller</b> than
    polygon rows and {v4_mb / c_mb:.0f}× smaller than today's 3DCityDB rows. Reading it is
    <b>{a_ms / c0_ms:.0f}× faster</b> when the client decodes it (CityJSON, 3D Tiles, the gateway) and
    <b>{c_ms / a_ms:.0f}× slower</b> when PostGIS polygons must be rebuilt in the database, so keep ready polygons only where SQL needs them.</div>
</div>
<div class="foot">Sample: {sm['buildings']:,} random buildings, {sm['polygons']:,} polygons, {sm['stored_points']:,} stored points. Times: server execution
  (EXPLAIN ANALYZE), warm cache; 2,000 buildings = median of 5 runs, one building = mean of 50. All variants return the same
  {sm['polygons']:,} polygons. "Today" = real tuple bytes + proportional share of the table's 7 indexes. B and C use one 2D envelope per
  building for spatial search.</div>
</body></html>"""

(HERE / "measured.html").write_text(HTML)
subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                f"--window-size={W},{H}", "--force-device-scale-factor=2", f"--user-data-dir={HERE}/.chrome",
                f"--screenshot={HERE}/measured.png", f"file://{HERE}/measured.html"], check=True, capture_output=True)
Image.open(HERE / "measured.png").convert("RGB").save(HERE / "measured.jpg", quality=93, subsampling=0)
(HERE / "measured.png").unlink()
print("wrote", HERE / "measured.jpg")
