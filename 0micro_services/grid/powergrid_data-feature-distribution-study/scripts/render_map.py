"""
Renders the Italian power grid network as:
  1. reports/powergrid_static.png  — full-network high-res static map (all 1M lines)
  2. reports/powergrid_map.html    — interactive folium map (filtered for browser performance)

Interactive map strategy (keeping HTML < ~50 MB):
  - Lines: only those with known voltage (~36K) + official source lines (~60K), deduplicated
  - Substations / Generation / Transformers: all as batch GeoJSON FeatureCollections
  - Supports: heatmap (80K sample)
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import matplotlib.lines as mlines
import folium
from folium.plugins import HeatMap

from powergrid.db import run_query

REPORTS = os.path.join(os.path.dirname(os.path.dirname(__file__)), "reports")
os.makedirs(REPORTS, exist_ok=True)

# ── Colour palettes ────────────────────────────────────────────────────────────
VOLTAGE_COLORS = {
    "380+ kV":    "#ff2222",
    "220-379 kV": "#ff8800",
    "132-219 kV": "#cc44ff",
    "60-131 kV":  "#00cc44",
    "15-59 kV":   "#00ccff",
    "<15 kV":     "#ffcc00",
    "official":   "#4466aa",   # source_type=1 lines with no voltage
}

PLANT_COLORS = {1:"#FFD700", 2:"#00BFFF", 3:"#1E90FF", 0:"#FF4500", 5:"#32CD32", 4:"#FF69B4", -100:"#aaaaaa"}
PLANT_NAMES  = {1:"Solar", 2:"Wind", 3:"Hydro", 0:"Thermal", 5:"Biomass", 4:"Nuclear", -100:"Unknown"}

SUBSTATION_COLORS = {
    "transmission": "#ff0000", "distribution": "#ff8800",
    "minor_distribution": "#ffcc00", "substation": "#cc00cc",
    "industrial": "#0055ff", "traction": "#00aaaa",
}


def voltage_band(v):
    try:
        fv = float(v)
        if fv >= 380: return "380+ kV"
        if fv >= 220: return "220-379 kV"
        if fv >= 132: return "132-219 kV"
        if fv >= 60:  return "60-131 kV"
        if fv >= 15:  return "15-59 kV"
        if fv > 0:    return "<15 kV"
    except (TypeError, ValueError):
        pass
    return None


def sub_color(node_type):
    if not node_type:
        return "#888888"
    nt = node_type.lower()
    for key, col in SUBSTATION_COLORS.items():
        if key in nt:
            return col
    return "#888888"


# ── Data loaders ───────────────────────────────────────────────────────────────

def load_all_lines_coords(simplify_tol=0.001):
    """
    Load ALL lines as flat coordinate lists for the static matplotlib render.
    Returns dict: band -> list of (xs, ys) segments.
    """
    print("  Loading all lines for static render…", flush=True)
    rows = run_query(f"""
        SELECT voltage,
               ST_AsGeoJSON(ST_Simplify(wkb_geometry, {simplify_tol})) AS geojson
        FROM power_lines
        WHERE wkb_geometry IS NOT NULL
    """)
    buckets = {"no voltage": ([], [])}
    for band in VOLTAGE_COLORS:
        if band not in ("official", "no voltage"):
            buckets[band] = ([], [])

    for r in rows:
        if not r["geojson"]:
            continue
        band = voltage_band(r["voltage"]) or "no voltage"
        xs_buf, ys_buf = buckets[band]
        geom = json.loads(r["geojson"])
        segs = geom["coordinates"] if geom["type"] == "MultiLineString" else [geom["coordinates"]]
        for seg in segs:
            xs_buf.extend([c[0] for c in seg] + [None])
            ys_buf.extend([c[1] for c in seg] + [None])

    print(f"    {sum(len(v[0]) for v in buckets.values()):,} coordinate pairs loaded")
    return buckets


def load_lines_for_folium(simplify_tol=0.001):
    """
    Load ONLY lines with known voltage + official-source lines (no voltage) for the interactive map.
    Returns a GeoJSON FeatureCollection dict.
    """
    print("  Loading filtered lines for interactive map…", flush=True)
    rows = run_query(f"""
        SELECT voltage, source_type,
               ST_AsGeoJSON(ST_Simplify(wkb_geometry, {simplify_tol})) AS geojson
        FROM power_lines
        WHERE wkb_geometry IS NOT NULL
          AND (
            (voltage IS NOT NULL AND voltage::text != 'NaN' AND voltage > 0)
            OR source_type = 1
          )
    """)
    features = []
    for r in rows:
        if not r["geojson"]:
            continue
        band = voltage_band(r["voltage"])
        if band is None:
            band = "official"
        features.append({
            "type": "Feature",
            "geometry": json.loads(r["geojson"]),
            "properties": {"band": band, "color": VOLTAGE_COLORS.get(band, "#4466aa")}
        })
    print(f"    {len(features):,} filtered line features")
    return {"type": "FeatureCollection", "features": features}


def load_points_geojson(table, color_fn, label_fn, name_fn=None):
    """Load point/centroid features as a GeoJSON FeatureCollection."""
    print(f"  Loading {table}…", flush=True)
    rows = run_query(f"""
        SELECT *, ST_AsGeoJSON(ST_Centroid(wkb_geometry)) AS pt_json
        FROM {table}
        WHERE wkb_geometry IS NOT NULL
    """)
    features = []
    for r in rows:
        if not r.get("pt_json"):
            continue
        features.append({
            "type": "Feature",
            "geometry": json.loads(r["pt_json"]),
            "properties": {
                "color": color_fn(r),
                "label": label_fn(r),
                "tooltip": (name_fn(r) if name_fn else "") or label_fn(r),
            }
        })
    print(f"    {len(features):,} features")
    return {"type": "FeatureCollection", "features": features}


def load_support_heatmap():
    print("  Loading supports heatmap (80K sample)…", flush=True)
    rows = run_query("""
        SELECT ST_X(wkb_geometry) lon, ST_Y(wkb_geometry) lat
        FROM power_supports WHERE wkb_geometry IS NOT NULL
        ORDER BY random() LIMIT 80000
    """)
    return [[r["lat"], r["lon"]] for r in rows]


# ── Static PNG ─────────────────────────────────────────────────────────────────

def render_static(line_buckets, subs_fc, gen_fc, trans_fc):
    print("  Rendering static PNG…", flush=True)
    fig, ax = plt.subplots(figsize=(22, 26), dpi=160)
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#0d1117")

    # Background lines (no voltage) — very faint
    xs, ys = line_buckets["no voltage"]
    if xs:
        ax.plot(xs, ys, color="#1e2530", lw=0.12, alpha=0.7, solid_capstyle="round", rasterized=True)

    # Voltage-classified lines
    order = ["<15 kV","15-59 kV","60-131 kV","132-219 kV","220-379 kV","380+ kV"]
    lw    = {"<15 kV":0.3, "15-59 kV":0.4, "60-131 kV":0.5, "132-219 kV":0.7, "220-379 kV":1.0, "380+ kV":1.4}
    for band in order:
        xs, ys = line_buckets.get(band, ([], []))
        if xs:
            ax.plot(xs, ys, color=VOLTAGE_COLORS[band], lw=lw[band],
                    alpha=0.95, solid_capstyle="round", rasterized=True, label=band)

    # Generation
    for feat in gen_fc["features"]:
        lon, lat = feat["geometry"]["coordinates"]
        ax.scatter(lon, lat, c=feat["properties"]["color"],
                   s=1.2, alpha=0.45, linewidths=0, zorder=4, rasterized=True)

    # Substations
    for feat in subs_fc["features"]:
        lon, lat = feat["geometry"]["coordinates"]
        ax.scatter(lon, lat, c=feat["properties"]["color"],
                   s=3, alpha=0.75, linewidths=0, zorder=5, rasterized=True)

    # Transformers
    for feat in trans_fc["features"]:
        lon, lat = feat["geometry"]["coordinates"]
        ax.scatter(lon, lat, c="#ffffff", s=5, alpha=0.9,
                   marker="^", linewidths=0, zorder=6, rasterized=True)

    ax.set_xlim(6.4, 19.2)
    ax.set_ylim(35.2, 47.3)
    ax.set_aspect("equal")

    # Build legend
    handles = [mlines.Line2D([], [], color=VOLTAGE_COLORS[b], lw=2, label=b) for b in order]
    handles += [mlines.Line2D([], [], color="#1e2530", lw=1.5, label="Lines (no voltage)")]
    handles += [mpatches.Patch(color=PLANT_COLORS[k], label=f"Gen: {PLANT_NAMES[k]}")
                for k in [1,2,3,0,5]]
    handles += [mpatches.Patch(color="#ff8800", label="Substations")]
    handles += [mlines.Line2D([], [], marker="^", color="w", markerfacecolor="white",
                              markersize=6, linestyle="None", label="Transformers")]

    leg = ax.legend(handles=handles, loc="lower right", fontsize=7.5,
                    framealpha=0.8, facecolor="#111827", labelcolor="white",
                    edgecolor="#444", ncol=2, title="Layers", title_fontsize=9)
    leg.get_title().set_color("white")

    ax.set_title("Italy — National Power Grid (all ~1.9M features)",
                 color="white", fontsize=15, pad=10, fontweight="bold")
    for spine in ax.spines.values():
        spine.set_edgecolor("#333333")
    ax.tick_params(colors="#555555", labelsize=7)

    out = os.path.join(REPORTS, "powergrid_static.png")
    plt.savefig(out, bbox_inches="tight", facecolor="#0d1117", dpi=160)
    plt.close()
    print(f"    Saved: {out}")
    return out


# ── Interactive Folium map ─────────────────────────────────────────────────────

def render_folium(lines_fc, subs_fc, gen_fc, trans_fc, heatmap_coords):
    print("  Building interactive folium map…", flush=True)

    m = folium.Map(location=[42.5, 12.5], zoom_start=6,
                   tiles="CartoDB dark_matter", prefer_canvas=True)

    # ── Lines: single GeoJson layer, styled by band ──────────────────────────
    def line_style(feature):
        band  = feature["properties"]["band"]
        color = VOLTAGE_COLORS.get(band, "#4466aa")
        weight = (2.5 if band == "380+ kV" else
                  2.0 if band == "220-379 kV" else
                  1.5 if band in ("132-219 kV", "60-131 kV") else
                  1.0 if band in ("15-59 kV", "<15 kV") else 0.6)
        opacity = 0.9 if band != "official" else 0.3
        return {"color": color, "weight": weight, "opacity": opacity}

    folium.GeoJson(
        lines_fc,
        name="Lines (voltage-known + official)",
        style_function=line_style,
        tooltip=folium.GeoJsonTooltip(["band"]),
    ).add_to(m)

    # ── Substations as GeoJson ────────────────────────────────────────────────
    def subs_style(feat):
        return {"radius": 4, "color": feat["properties"]["color"],
                "fillColor": feat["properties"]["color"],
                "fillOpacity": 0.75, "weight": 0.5}

    folium.GeoJson(
        subs_fc,
        name="Substations",
        marker=folium.CircleMarker(radius=4),
        style_function=lambda f: {
            "radius": 4,
            "color": f["properties"]["color"],
            "fillColor": f["properties"]["color"],
            "fillOpacity": 0.75,
            "weight": 0.5,
        },
        tooltip=folium.GeoJsonTooltip(["tooltip"]),
    ).add_to(m)

    # ── Generation as GeoJson ─────────────────────────────────────────────────
    folium.GeoJson(
        gen_fc,
        name="Generation plants",
        marker=folium.CircleMarker(radius=3),
        style_function=lambda f: {
            "radius": 3,
            "color": f["properties"]["color"],
            "fillColor": f["properties"]["color"],
            "fillOpacity": 0.65,
            "weight": 0,
        },
        tooltip=folium.GeoJsonTooltip(["tooltip"]),
    ).add_to(m)

    # ── Transformers ──────────────────────────────────────────────────────────
    folium.GeoJson(
        trans_fc,
        name="Transformers",
        marker=folium.CircleMarker(radius=5),
        style_function=lambda f: {
            "radius": 5, "color": "#ffffff",
            "fillColor": "#ffffff", "fillOpacity": 0.9, "weight": 1,
        },
        tooltip="Transformer",
    ).add_to(m)

    # ── Supports heatmap ──────────────────────────────────────────────────────
    heat_fg = folium.FeatureGroup(name="Supports/Pylons — heatmap", show=False)
    HeatMap(heatmap_coords, radius=4, blur=3, min_opacity=0.2,
            gradient={"0.2": "blue", "0.5": "lime", "1.0": "red"}).add_to(heat_fg)
    heat_fg.add_to(m)

    # ── Legend HTML ───────────────────────────────────────────────────────────
    legend = """
    <div style="position:fixed;bottom:30px;left:30px;z-index:9999;
                background:#111827;padding:14px 18px;border-radius:10px;
                border:1px solid #333;font:12px/1.6 monospace;color:#ddd;
                max-height:90vh;overflow-y:auto">
      <b style="font-size:14px;color:#fff">Power Grid Legend</b><br><br>
      <b>Lines:</b><br>
    """
    for band, col in VOLTAGE_COLORS.items():
        bar = f'<span style="background:{col};display:inline-block;width:28px;height:3px;vertical-align:middle;margin-right:7px;border-radius:2px"></span>'
        legend += f"  {bar}{band}<br>"
    legend += "<br><b>Substations:</b><br>"
    for nt, col in SUBSTATION_COLORS.items():
        dot = f'<span style="background:{col};display:inline-block;width:10px;height:10px;border-radius:50%;vertical-align:middle;margin-right:7px"></span>'
        legend += f"  {dot}{nt}<br>"
    legend += "<br><b>Generation:</b><br>"
    for pid, name in PLANT_NAMES.items():
        if pid == -100: continue
        dot = f'<span style="background:{PLANT_COLORS[pid]};display:inline-block;width:10px;height:10px;border-radius:50%;vertical-align:middle;margin-right:7px"></span>'
        legend += f"  {dot}{name}<br>"
    legend += '<br><span style="color:#aaa;font-size:11px">Toggle layers via top-right control</span>'
    legend += "</div>"
    m.get_root().html.add_child(folium.Element(legend))

    folium.LayerControl(collapsed=False).add_to(m)

    out = os.path.join(REPORTS, "powergrid_map.html")
    m.save(out)
    print(f"    Saved: {out}")
    return out


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    print("Rendering power grid maps…\n")
    print("Loading data…")

    # Static needs all lines; interactive only needs filtered lines
    line_buckets = load_all_lines_coords(simplify_tol=0.001)
    lines_fc     = load_lines_for_folium(simplify_tol=0.001)

    subs_fc = load_points_geojson(
        "power_substations",
        color_fn=lambda r: sub_color(r.get("node_type")),
        label_fn=lambda r: r.get("node_type") or "substation",
        name_fn =lambda r: r.get("name") or "",
    )
    gen_fc = load_points_geojson(
        "power_generation",
        color_fn=lambda r: PLANT_COLORS.get(r.get("power_plant_type", -100), "#aaa"),
        label_fn=lambda r: PLANT_NAMES.get(r.get("power_plant_type", -100), "unknown"),
        name_fn =lambda r: r.get("name") or "",
    )
    trans_fc = load_points_geojson(
        "power_transformers",
        color_fn=lambda r: "#ffffff",
        label_fn=lambda r: r.get("transformer_type") or "transformer",
    )
    heatmap_coords = load_support_heatmap()

    print("\nRendering…")
    static_path = render_static(line_buckets, subs_fc, gen_fc, trans_fc)
    folium_path = render_folium(lines_fc, subs_fc, gen_fc, trans_fc, heatmap_coords)

    fsize = os.path.getsize(folium_path) / 1e6
    psize = os.path.getsize(static_path) / 1e6
    print(f"\nDone.")
    print(f"  Static PNG  : {static_path} ({psize:.1f} MB)")
    print(f"  Interactive : {folium_path} ({fsize:.1f} MB)")


if __name__ == "__main__":
    main()
