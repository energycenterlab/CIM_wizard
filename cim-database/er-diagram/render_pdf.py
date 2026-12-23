"""Draw the DesignER layout (layout.json from build_er.py) as SVG and print it to a multi-page PDF.

    python cim-database/er-diagram/render_pdf.py [--png preview.png]

Page 1 is the whole schema; then one page per module (same drawing, cropped): Energy ADE and Dynamizer ADE
first, then the CityGML modules left to right. The drawing
follows DesignER's notation: entities as rectangles, relationships as diamonds, attributes as lollipops
(filled = identifier, "(0,1)" = optional), cardinalities (min,max) on the participation lines, a black dot
where a participation is part of an external identifier, and the CityObject generalization as a comb with an
open arrow. Entities are tinted by module, which DesignER itself does not do.

Needs google-chrome (headless) and pdfunite.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import os
import math
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = os.environ.get("ER_NAME", "3dcitydb_energyade_dynamizer")
LAYOUT = "layout.json" if NAME == "3dcitydb_energyade_dynamizer" else f"{NAME}.layout.json"
FONT = "Commissioner, 'DejaVu Sans', sans-serif"
TINT = {"core": "#f3e7c9", "geom": "#dfe9f5", "meta": "#e9e4f2", "building": "#f6dcd5", "bridge": "#f2e1cc",
        "tunnel": "#e8e2d6", "relief": "#e2eedd", "thematic": "#dcefe6", "energy": "#fbe3b0", "dynamizer": "#d3ecf0",
        "synthesizer": "#f3dcec"}
BOX = {"core_top": "#b08a2e", "core_mid": "#b08a2e", "geom": "#3d6fa8", "meta": "#6f5a9a", "building": "#b5523b",
       "bridge": "#a8743a", "tunnel": "#857a63", "relief": "#5b8a4a", "thematic": "#3d8a6a", "energy": "#c98a10",
       "dynamizer": "#2b8a9a", "synthesizer": "#a83f86"}
ENTITY_H = 100


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def border_point(cx, cy, w, h, tx, ty, diamond=False):
    """Point where the segment from the shape's centre towards (tx, ty) leaves the shape."""
    dx, dy = tx - cx, ty - cy
    if dx == 0 and dy == 0:
        return cx, cy
    if diamond:
        s = 1 / (abs(dx) / (w / 2) + abs(dy) / (h / 2))
    else:
        s = min((w / 2) / abs(dx) if dx else math.inf, (h / 2) / abs(dy) if dy else math.inf)
    return cx + dx * s, cy + dy * s


def side(dx, dy, w, h):
    """DesignER's choice of label side for an attribute at offset (dx, dy) of a w x h parent."""
    k = h / w
    return (int(dy > k * dx) << 1) + int(abs(dy) > k * abs(dx))   # 0 right, 1 top, 2 left, 3 bottom


def draw(lay: dict) -> tuple[str, tuple[float, float, float, float]]:
    ents = {e["name"]: e for e in lay["entities"]}
    out_lines, out_shapes, out_text = [], [], []

    def shape_of(name):
        if name in ents:
            e = ents[name]
            return e["x"], e["y"], e["w"], ENTITY_H, False
        r = rels[name]
        return r["x"], r["y"], r["wh"][0], r["wh"][1], True

    rels = {r["name"]: r for r in lay["relationships"]}

    # module frames
    frames = []
    for g, b in lay["groups"].items():
        pad = 120
        frames.append(f'<rect x="{b["x0"] - pad:.0f}" y="{b["y0"] - pad - 60:.0f}" width="{b["w"] + 2 * pad:.0f}" '
                      f'height="{b["h"] + 2 * pad + 60:.0f}" rx="40" fill="none" stroke="{BOX[g]}" stroke-width="6" '
                      f'stroke-dasharray="30 18" opacity="0.55"/>'
                      f'<text x="{b["x0"] - pad + 40:.0f}" y="{b["y0"] - pad + 10:.0f}" font-size="64" font-weight="600" '
                      f'fill="{BOX[g]}" font-family="{FONT}">{esc(b["title"])}</text>')

    def attrs(parent_x, parent_y, w, h, lst):
        for a in lst:
            cx, cy = parent_x + a["x"], parent_y + a["y"]
            bx, by = border_point(parent_x, parent_y, w, h, cx, cy, diamond=(h != ENTITY_H))
            ux, uy = cx - bx, cy - by
            d = math.hypot(ux, uy) or 1
            out_lines.append(f'<line x1="{bx:.1f}" y1="{by:.1f}" x2="{cx - ux / d * 9:.1f}" y2="{cy - uy / d * 9:.1f}"/>')
            fill = "#000" if (a["ident"] or a["ext"]) else "#fff"
            out_shapes.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="9" fill="{fill}" stroke="#000" stroke-width="2"/>')
            s = side(a["x"], a["y"], w, h)
            tx, ty, anchor = {0: (cx + 20, cy + 6, "start"), 1: (cx, cy - 19, "middle"),
                              2: (cx - 20, cy + 6, "end"), 3: (cx, cy + 36, "middle")}[s]
            label = esc(a["name"])
            out_text.append(f'<text x="{tx:.1f}" y="{ty:.1f}" font-size="16" text-anchor="{anchor}">{label}</text>')
            if a["card"] != "1_1" and not a["ident"]:
                k = 0.55
                out_text.append(f'<text x="{bx + (cx - bx) * k:.1f}" y="{by + (cy - by) * k - 5:.1f}" font-size="13" '
                                f'text-anchor="middle" fill="#444">({a["card"].replace("_", ",")})</text>')

    # generalization comb
    gen = lay["generalization"]
    p = ents[gen["parent"]]
    ax, ay = p["x"], p["y"] + 150
    for c in gen["children"]:
        e = ents[c]
        top = e["y"] - ENTITY_H / 2
        out_lines.append(f'<polyline points="{e["x"]},{top} {e["x"]},{ay} {ax},{ay}" fill="none"/>')
    out_lines.append(f'<line x1="{ax}" y1="{ay}" x2="{ax}" y2="{p["y"] + 70}"/>')
    out_shapes.append(f'<polygon points="{ax - 12},{p["y"] + 70} {ax + 12},{p["y"] + 70} {ax},{p["y"] + 50}" '
                      f'fill="#fff" stroke="#000" stroke-width="2"/>')
    out_text.append(f'<text x="{ax + 22}" y="{p["y"] + 92}" font-size="18">(t,e)</text>')

    # participations
    for r in rels.values():
        rx, ry, rw, rh = r["x"], r["y"], r["wh"][0], r["wh"][1]
        n_same = {}
        for prt in r["parts"]:
            ex, ey, ew, eh, _ = shape_of(prt["entity"])
            key = prt["entity"]
            n_same[key] = n_same.get(key, 0) + 1
            off = 0 if n_same[key] == 1 else 18          # recursive relationships: second line slightly apart
            e_pt = border_point(ex, ey, ew, eh, rx, ry + off)
            r_pt = border_point(rx, ry, rw, rh, ex, ey + off, diamond=True)
            out_lines.append(f'<line x1="{e_pt[0]:.1f}" y1="{e_pt[1] + off:.1f}" x2="{r_pt[0]:.1f}" y2="{r_pt[1] + off:.1f}"/>')
            lx, ly = (2 * e_pt[0] + r_pt[0]) / 3, (2 * e_pt[1] + r_pt[1]) / 3 + off
            card = "(" + prt["card"].replace("_", ",") + ")"
            out_shapes.append(f'<rect x="{lx - 24:.1f}" y="{ly - 13:.1f}" width="48" height="24" fill="#fff" opacity="0.85"/>')
            out_text.append(f'<text x="{lx:.1f}" y="{ly + 6:.1f}" font-size="18" text-anchor="middle">{card}</text>')
            if prt["role"]:
                mx, my = (e_pt[0] + 2 * r_pt[0]) / 3, (e_pt[1] + 2 * r_pt[1]) / 3 + off
                out_text.append(f'<text x="{mx:.1f}" y="{my - 8:.1f}" font-size="15" font-style="italic" '
                                f'text-anchor="middle" fill="#444">{esc(prt["role"])}</text>')
            if prt["ext"]:
                out_shapes.append(f'<circle cx="{e_pt[0]:.1f}" cy="{e_pt[1] + off:.1f}" r="7" fill="#000"/>')
        out_shapes.append(f'<polygon points="{rx},{ry - rh / 2:.1f} {rx + rw / 2:.1f},{ry} {rx},{ry + rh / 2:.1f} '
                          f'{rx - rw / 2:.1f},{ry}" fill="#fff" stroke="#000" stroke-width="2"/>')
        size = 16 if len(r["name"]) > 10 else 17
        out_text.append(f'<text x="{rx}" y="{ry + 6}" font-size="{size}" text-anchor="middle">{esc(r["name"])}</text>')
        attrs(rx, ry, rw, rh, r["attrs"])

    for e in ents.values():
        x, y, w = e["x"], e["y"], e["w"]
        out_shapes.append(f'<rect x="{x - w / 2:.1f}" y="{y - ENTITY_H / 2}" width="{w:.1f}" height="{ENTITY_H}" '
                          f'fill="{TINT[e["module"]]}" stroke="#000" stroke-width="2"/>')
        out_text.append(f'<text x="{x}" y="{y + 8}" font-size="21" text-anchor="middle">{esc(e["name"])}</text>')
        attrs(x, y, w, ENTITY_H, e["attrs"])

    xs, ys = [], []
    for b in lay["groups"].values():
        xs += [b["x0"] - 140, b["x0"] + b["w"] + 140]
        ys += [b["y0"] - 200, b["y0"] + b["h"] + 140]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    body = ("".join(frames) + '<g stroke="#000" stroke-width="2">' + "".join(out_lines) + "</g>" + "".join(out_shapes)
            + f'<g font-family="{FONT}" fill="#000">' + "".join(out_text) + "</g>")
    return body, bbox


def svg_doc(body: str, box: tuple[float, float, float, float], width_px: float | None = None, extra: str = "") -> str:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    size = f'width="{width_px:.0f}" height="{width_px * h / w:.0f}"' if width_px else f'width="{w:.0f}" height="{h:.0f}"'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0:.0f} {y0:.0f} {w:.0f} {h:.0f}" {size}>'
            f'<rect x="{x0:.0f}" y="{y0:.0f}" width="{w:.0f}" height="{h:.0f}" fill="#fff"/>{body}{extra}</svg>')


class Chrome:
    def __init__(self, port=9343):
        sys.path.insert(0, str(HERE.parent / "dynamizer" / "viewer"))
        from test_headless import CDP
        self.proc = subprocess.Popen(["google-chrome", "--headless=new", f"--remote-debugging-port={port}",
                                      f"--user-data-dir={tempfile.mkdtemp(prefix='er-pdf-')}", "--no-first-run",
                                      "--no-default-browser-check", "about:blank"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json")) if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.2)
        self.cdp = CDP(page["webSocketDebuggerUrl"])
        self.cdp.call("Page.enable")

    def load(self, html_path: Path):
        self.cdp.call("Page.navigate", url=html_path.as_uri())
        for _ in range(100):
            time.sleep(0.3)
            if self.cdp.js("document.readyState") == "complete" and self.cdp.js("document.fonts.status") == "loaded":
                break
        time.sleep(0.5)

    def pdf(self, html_path: Path, out: Path, w_in: float, h_in: float):
        self.load(html_path)
        res = self.cdp.call("Page.printToPDF", paperWidth=w_in, paperHeight=h_in, marginTop=0, marginBottom=0,
                            marginLeft=0, marginRight=0, printBackground=True, preferCSSPageSize=False)
        out.write_bytes(base64.b64decode(res["data"]))

    def png(self, html_path: Path, out: Path, w: int, h: int):
        self.cdp.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
        self.load(html_path)
        res = self.cdp.call("Page.captureScreenshot", format="png")
        out.write_bytes(base64.b64decode(res["data"]))

    def close(self):
        self.proc.terminate()


PAGE_CSS = ("<style>@import url('https://fonts.googleapis.com/css2?family=Commissioner:wght@400;600&display=swap');"
            "html,body{margin:0;padding:0;background:#fff} svg{display:block}</style>")


def legend(lay: dict, x: float, y: float) -> str:
    v = lay.get("version") or ["", ""]
    rows = [
        ("Notation", ""),
        ("rectangle", "entity (one table)"), ("diamond", "relationship (one foreign key or one link table)"),
        ("● / ○ lollipop", "identifier (primary key) / attribute; (0,1) = nullable column"),
        ("(min,max)", "how many relationship instances an entity takes part in"),
        ("● on a line", "the entity is identified through that relationship (external identifier)"),
        ("comb + open arrow", "generalization: CityObject subclass tables (total, exclusive)"),
        ("…_IS_A / …_EXTENDS", "second-level subclass table / ADE hook table (1:1 on the parent's id)"),
    ]
    out = [f'<g font-family="{FONT}">']
    yy = y
    title = "3DCityDB 4.4.0 + Energy ADE 3.0 + Dynamizer ADE 1.0"
    if any(e["module"] == "synthesizer" for e in lay["entities"]):
        title += " + Synthesizer ADE 1.1"
    out.append(f'<text x="{x}" y="{yy}" font-size="88" font-weight="600">{title}</text>')
    yy += 70
    out.append(f'<text x="{x}" y="{yy}" font-size="40" fill="#444">citydb schema of the live database (port 65432), '
               f'{len(lay["entities"])} entities, {len(lay["relationships"])} relationships, '
               f'{sum(len(e["attrs"]) for e in lay["entities"]) + sum(len(r["attrs"]) for r in lay["relationships"])} attributes. '
               f'Same model as {NAME}.er (DesignER).</text>')
    yy += 70
    for k, d in rows:
        if not d:
            out.append(f'<text x="{x}" y="{yy}" font-size="40" font-weight="600">{k}</text>')
        else:
            out.append(f'<text x="{x}" y="{yy}" font-size="34">{esc(k)}</text><text x="{x + 520}" y="{yy}" font-size="34" fill="#333">{esc(d)}</text>')
        yy += 48
    xx = x
    yy += 20
    titles = {m["key"]: m["title"] for m in lay["modules"]}
    for k, col in TINT.items():
        out.append(f'<rect x="{xx}" y="{yy - 30}" width="60" height="40" fill="{col}" stroke="#000" stroke-width="2"/>'
                   f'<text x="{xx + 75}" y="{yy}" font-size="32">{esc(titles[k])}</text>')
        xx += 110 + 17 * len(titles[k])
    out.append("</g>")
    return "".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", help="also write a preview PNG of the whole drawing")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args()
    lay = json.loads((HERE / LAYOUT).read_text())
    body, (x0, y0, x1, y1) = draw(lay)
    top = y0 - 900
    leg = legend(lay, x0 + 40, top + 120)
    full_box = (x0, top, x1, y1)
    (HERE / f"{NAME}.svg").write_text(svg_doc(body, full_box, extra=leg))
    tmp = Path(tempfile.mkdtemp(prefix="er-pages-"))
    chrome = Chrome()
    try:
        if a.png:
            w = 4000
            h = int(w * (y1 - top) / (x1 - x0))
            (tmp / "preview.html").write_text(PAGE_CSS + svg_doc(body, full_box, width_px=w, extra=leg))
            chrome.png(tmp / "preview.html", Path(a.png), w, h)
        if a.no_pdf:
            return
        pages = []
        # page 1: everything, longest side 200 in (the PDF limit), vector so it zooms
        W, H = x1 - x0, y1 - top
        s = min(199 / (W / 96), 199 / (H / 96), 1.0)
        w_in, h_in = W / 96 * s, H / 96 * s
        (tmp / "p0.html").write_text(PAGE_CSS + svg_doc(body, full_box, width_px=w_in * 96, extra=leg))
        chrome.pdf(tmp / "p0.html", tmp / "p0.pdf", w_in, h_in)
        pages.append(tmp / "p0.pdf")
        first = [g for g in ("energy", "dynamizer", "synthesizer") if g in lay["groups"]]   # the ADEs first
        order = first + [g for g in lay["groups"] if g not in first]
        for i, g in enumerate(order, 1):
            b = lay["groups"][g]
            pad = 260
            box = (b["x0"] - pad, b["y0"] - pad - 120, b["x0"] + b["w"] + pad, b["y0"] + b["h"] + pad)
            W, H = box[2] - box[0], box[3] - box[1]
            s = min(60 / (W / 96), 60 / (H / 96), 1.0)       # at most 60 in a side: readable when zoomed to fit
            w_in, h_in = W / 96 * s, H / 96 * s
            (tmp / f"p{i}.html").write_text(PAGE_CSS + svg_doc(body, box, width_px=w_in * 96))
            chrome.pdf(tmp / f"p{i}.html", tmp / f"p{i}.pdf", w_in, h_in)
            pages.append(tmp / f"p{i}.pdf")
        subprocess.run(["pdfunite", *map(str, pages), str(HERE / f"{NAME}.pdf")], check=True)
        print("pdf pages:", len(pages), (HERE / f"{NAME}.pdf").stat().st_size // 1024, "KB")
    finally:
        chrome.close()


if __name__ == "__main__":
    main()
