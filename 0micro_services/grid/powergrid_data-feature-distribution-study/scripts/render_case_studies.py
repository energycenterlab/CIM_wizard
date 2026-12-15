"""
Case study visualisation.

Produces:
  reports/case_study_overview.png
      Italy overview with both study-area bounding boxes on the national HV grid.

  reports/case_study_ITA_001_TORINO.html
  reports/case_study_ITA_003_BERGAMO.html
      Interactive folium maps with HV backbone, synthetic MV/LV layers,
      status banner, legend and LayerControl.

Usage
-----
    conda run -n powergrid python scripts/render_case_studies.py
    conda run -n powergrid python scripts/render_case_studies.py --area torino
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import geopandas as gpd
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import pandas as pd
from shapely.geometry import box

REPORTS_DIR = os.path.join(os.path.dirname(__file__), "..", "reports")
os.makedirs(REPORTS_DIR, exist_ok=True)

# ── Case study config ─────────────────────────────────────────────────────────
CASE_STUDIES = {
    "torino": {
        "area_id":    "ITA_001_TORINO",
        "label":      "Torino",
        "bbox":       (7.55, 44.96, 7.80, 45.15),
        "center":     (45.07, 7.68),
        "zoom":       12,
        "box_color":  "#00aaff",
    },
    "bergamo": {
        "area_id":    "ITA_003_BERGAMO",
        "label":      "Bergamo",
        "bbox":       (9.62, 45.66, 9.78, 45.74),
        "center":     (45.70, 9.70),
        "zoom":       13,
        "box_color":  "#ff9900",
    },
}

# Voltage-band colour scheme
VOLTAGE_COLOURS = {
    380: "#ff2222",
    220: "#ff8800",
    132: "#9933ff",
    66:  "#0055ff",
    50:  "#0055ff",
}
MV_COLOUR = "#00ccff"


def _get_conn():
    try:
        from powergrid.db import get_conn
        conn = get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        return conn
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Overview PNG
# ─────────────────────────────────────────────────────────────────────────────

def render_overview_png(conn) -> str:
    """Render Italy HV overview with study-area bounding boxes."""
    out_path = os.path.join(REPORTS_DIR, "case_study_overview.png")

    fig, ax = plt.subplots(figsize=(10, 14))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#0d1117")

    drawn_hv = False
    if conn:
        try:
            from powergrid.db import run_query
            from shapely import wkt as shapely_wkt
            sql = """
                SELECT ST_AsText(wkb_geometry) AS geom_wkt, voltage
                FROM power_lines
                WHERE source_type = 1
                  AND voltage IS NOT NULL
                  AND voltage >= 66
                LIMIT 250000
            """
            rows = run_query(sql)
            if rows:
                import pandas as pd
                df = pd.DataFrame(rows)
                df["geometry"] = df["geom_wkt"].apply(shapely_wkt.loads)
                hv_gdf = gpd.GeoDataFrame(df, crs="EPSG:4326")
                for _, row in hv_gdf.iterrows():
                    v = row.get("voltage") or 0
                    colour = VOLTAGE_COLOURS.get(
                        v, "#334455" if v < 132 else "#aaaaaa"
                    )
                    if row.geometry is None:
                        continue
                    xs, ys = [], []
                    try:
                        for geom in getattr(row.geometry, "geoms", [row.geometry]):
                            x, y = geom.xy
                            xs += list(x) + [None]
                            ys += list(y) + [None]
                    except Exception:
                        continue
                    ax.plot(xs, ys, color=colour, linewidth=0.3, alpha=0.6)
                drawn_hv = True
                print(f"  Overview: drew {len(hv_gdf)} HV line segments")
        except Exception as e:
            print(f"  WARN overview HV: {e}")

    if not drawn_hv:
        ax.text(
            0.5, 0.5, "HV lines unavailable\n(DB offline)",
            transform=ax.transAxes, ha="center", va="center",
            color="#555566", fontsize=14,
        )

    # Draw bounding boxes and labels
    legend_patches = []
    for cs in CASE_STUDIES.values():
        min_lon, min_lat, max_lon, max_lat = cs["bbox"]
        colour = cs["box_color"]
        rect = mpatches.FancyBboxPatch(
            (min_lon, min_lat),
            max_lon - min_lon, max_lat - min_lat,
            boxstyle="square,pad=0",
            linewidth=2.5, edgecolor=colour, facecolor="none",
        )
        ax.add_patch(rect)
        ax.text(
            (min_lon + max_lon) / 2,
            max_lat + 0.015,
            cs["label"],
            color=colour, fontsize=11, ha="center", fontweight="bold",
        )
        legend_patches.append(
            mpatches.Patch(edgecolor=colour, facecolor="none",
                           label=cs["label"], linewidth=2)
        )

    # Voltage legend
    for v, c in VOLTAGE_COLOURS.items():
        legend_patches.append(mpatches.Patch(color=c, label=f"{v} kV"))

    ax.set_xlim(6.5, 18.6)
    ax.set_ylim(36.5, 47.1)
    ax.set_aspect("equal")
    ax.set_xlabel("Longitude", color="#aaaaaa")
    ax.set_ylabel("Latitude", color="#aaaaaa")
    ax.set_title("Italy HV Grid — Case Study Areas", color="#dddddd", fontsize=14)
    ax.tick_params(colors="#aaaaaa")
    for spine in ax.spines.values():
        spine.set_edgecolor("#444444")

    ax.legend(
        handles=legend_patches, loc="lower right",
        facecolor="#1a1f2e", edgecolor="#444444",
        labelcolor="#dddddd", fontsize=8,
    )

    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"  Overview PNG: {out_path}")
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# Interactive folium maps
# ─────────────────────────────────────────────────────────────────────────────

def _voltage_colour(v):
    if v is None:
        return "#888888"
    for threshold, colour in [(380, "#ff2222"), (220, "#ff8800"), (132, "#9933ff")]:
        if v >= threshold:
            return colour
    if v >= 10:
        return MV_COLOUR
    return "#00ffcc"


def _status_banner_html(has_data: bool, label: str) -> str:
    if has_data:
        colour, icon, msg = "#1a5c1a", "&#x2705;", f"Distribution data generated for {label}"
    else:
        colour, icon, msg = "#5c1a1a", "&#x274C;", f"Distribution data not yet generated for {label}"
    return f"""
<div style="
    position: fixed; top: 10px; left: 50%; transform: translateX(-50%);
    z-index: 9999; background: {colour}; color: #ffffff;
    padding: 8px 18px; border-radius: 6px; font-size: 13px;
    font-family: sans-serif; box-shadow: 0 2px 8px rgba(0,0,0,0.5);
">
{icon}&nbsp;{msg}
</div>
"""


def _legend_html() -> str:
    items = [
        ("&#9632;", "#ff2222", "HV 380 kV"),
        ("&#9632;", "#ff8800", "HV 220 kV"),
        ("&#9632;", "#9933ff", "HV 132 kV"),
        ("&#9632;", "#00ccff", "MV lines (DB)"),
        ("&#9632;", "#ffaa00", "Synthetic MV"),
        ("&#9632;", "#00ffcc", "Synthetic LV"),
        ("&#9670;", "#ffff00", "Synthetic nodes"),
        ("&#9679;", "#00ff88", "HV substations"),
    ]
    rows = "".join(
        f'<tr><td style="color:{c};font-size:16px;padding-right:6px">{sym}</td>'
        f'<td style="color:#dddddd;font-size:12px">{lbl}</td></tr>'
        for sym, c, lbl in items
    )
    return f"""
<div style="
    position: fixed; bottom: 30px; right: 10px; z-index: 9998;
    background: #1a1f2e; border: 1px solid #444; border-radius: 6px;
    padding: 10px 14px; font-family: sans-serif; min-width: 170px;
">
<b style='color:#ffffff;font-size:13px'>Legend</b>
<table style='margin-top:6px;border-collapse:collapse'>{rows}</table>
</div>
"""


def render_interactive_map(case_key: str, conn) -> str:
    """Build a folium HTML map for one case study."""
    import folium
    from folium import plugins as fplugins

    cfg = CASE_STUDIES[case_key]
    area_id = cfg["area_id"]
    label   = cfg["label"]
    bbox    = cfg["bbox"]
    min_lon, min_lat, max_lon, max_lat = bbox

    m = folium.Map(
        location=cfg["center"],
        zoom_start=cfg["zoom"],
        tiles="CartoDB dark_matter",
        control_scale=True,
    )

    # --- Study area bounding box ──────────────────────────────────────────────
    bbox_group = folium.FeatureGroup(name="Study area bbox", show=True)
    folium.Rectangle(
        bounds=[[min_lat, min_lon], [max_lat, max_lon]],
        color=cfg["box_color"],
        weight=2.5,
        fill=True,
        fill_opacity=0.05,
        tooltip=f"{label} study area",
    ).add_to(bbox_group)
    bbox_group.add_to(m)

    # --- HV lines from DB ────────────────────────────────────────────────────
    hv_line_group = folium.FeatureGroup(name="HV lines (DB)", show=True)
    if conn:
        try:
            from powergrid.db import run_query
            from shapely import wkt as shapely_wkt
            sql = """
                SELECT ST_AsText(wkb_geometry) AS geom_wkt, voltage
                FROM power_lines
                WHERE ST_Within(
                    wkb_geometry,
                    ST_MakeEnvelope(%(min_lon)s, %(min_lat)s, %(max_lon)s, %(max_lat)s, 4326)
                )
                AND voltage IS NOT NULL AND voltage != -100
                AND voltage >= 10
            """
            rows = run_query(sql, {
                "min_lon": min_lon, "min_lat": min_lat,
                "max_lon": max_lon, "max_lat": max_lat,
            })
            print(f"  {label}: {len(rows)} HV/MV lines from DB")
            for row in rows:
                try:
                    geom = shapely_wkt.loads(row["geom_wkt"])
                    v = row.get("voltage")
                    colour = _voltage_colour(v)
                    weight = 2.5 if (v or 0) >= 132 else 1.5
                    for sub in getattr(geom, "geoms", [geom]):
                        coords = [(pt[1], pt[0]) for pt in sub.coords]
                        folium.PolyLine(
                            coords, color=colour, weight=weight, opacity=0.8,
                            tooltip=f"{v} kV" if v else "unknown",
                        ).add_to(hv_line_group)
                except Exception:
                    pass
        except Exception as e:
            print(f"  WARN HV lines: {e}")
    hv_line_group.add_to(m)

    # --- HV substations ──────────────────────────────────────────────────────
    sub_group = folium.FeatureGroup(name="HV substations", show=True)
    if conn:
        try:
            from powergrid.db import run_query
            from shapely import wkt as shapely_wkt
            sql = """
                SELECT id, voltage, ST_AsText(wkb_geometry) AS geom_wkt
                FROM power_substations
                WHERE ST_Within(
                    wkb_geometry,
                    ST_MakeEnvelope(%(min_lon)s, %(min_lat)s, %(max_lon)s, %(max_lat)s, 4326)
                )
                AND substation_type != -100
            """
            rows = run_query(sql, {
                "min_lon": min_lon, "min_lat": min_lat,
                "max_lon": max_lon, "max_lat": max_lat,
            })
            for row in rows:
                try:
                    pt = shapely_wkt.loads(row["geom_wkt"])
                    folium.CircleMarker(
                        location=[pt.y, pt.x],
                        radius=6, color="#00ff88", fill=True,
                        fill_color="#00ff88", fill_opacity=0.8,
                        tooltip=f"Sub {row['id']} — {row.get('voltage', '?')} kV",
                    ).add_to(sub_group)
                except Exception:
                    pass
        except Exception as e:
            print(f"  WARN substations: {e}")
    sub_group.add_to(m)

    # --- Synthetic MV lines ──────────────────────────────────────────────────
    synth_mv_group = folium.FeatureGroup(name="Synthetic MV lines", show=True)
    synth_lv_group = folium.FeatureGroup(name="Synthetic LV lines", show=True)
    synth_node_group = folium.FeatureGroup(name="Synthetic nodes", show=True)
    has_synth = False

    if conn:
        try:
            from powergrid.db import run_query
            from shapely import wkt as shapely_wkt
            # MV lines
            sql_mv = """
                SELECT ST_AsText(wkb_geometry) AS geom_wkt, voltage_kv, length_m
                FROM synthetic_distribution_lines
                WHERE area_id = %(area_id)s AND voltage_kv >= 1
            """
            mv_rows = run_query(sql_mv, {"area_id": area_id})
            for row in mv_rows:
                try:
                    geom = shapely_wkt.loads(row["geom_wkt"])
                    coords = [(pt[1], pt[0]) for pt in geom.coords]
                    folium.PolyLine(
                        coords, color="#ffaa00", weight=2.5, opacity=0.9,
                        tooltip=f"MV {row.get('voltage_kv')} kV, {row.get('length_m', 0):.0f} m",
                    ).add_to(synth_mv_group)
                except Exception:
                    pass
            if mv_rows:
                has_synth = True
            print(f"  {label}: {len(mv_rows)} synthetic MV lines")

            # LV lines
            sql_lv = """
                SELECT ST_AsText(wkb_geometry) AS geom_wkt, voltage_kv, length_m
                FROM synthetic_distribution_lines
                WHERE area_id = %(area_id)s AND voltage_kv < 1
            """
            lv_rows = run_query(sql_lv, {"area_id": area_id})
            for row in lv_rows:
                try:
                    geom = shapely_wkt.loads(row["geom_wkt"])
                    coords = [(pt[1], pt[0]) for pt in geom.coords]
                    folium.PolyLine(
                        coords, color="#00ffcc", weight=1.5, opacity=0.8,
                        tooltip=f"LV {row.get('voltage_kv')} kV, {row.get('length_m', 0):.0f} m",
                    ).add_to(synth_lv_group)
                except Exception:
                    pass
            if lv_rows:
                has_synth = True
            print(f"  {label}: {len(lv_rows)} synthetic LV lines")

            # Synthetic nodes
            sql_nodes = """
                SELECT ST_AsText(wkb_geometry) AS geom_wkt, node_type, voltage_kv
                FROM synthetic_distribution_nodes
                WHERE area_id = %(area_id)s
            """
            node_rows = run_query(sql_nodes, {"area_id": area_id})
            for row in node_rows:
                try:
                    pt = shapely_wkt.loads(row["geom_wkt"])
                    folium.RegularPolygonMarker(
                        location=[pt.y, pt.x],
                        number_of_sides=4, rotation=45,
                        radius=5, color="#ffff00", fill=True,
                        fill_color="#ffff00", fill_opacity=0.9,
                        tooltip=f"{row.get('node_type')} {row.get('voltage_kv')} kV",
                    ).add_to(synth_node_group)
                except Exception:
                    pass
            if node_rows:
                has_synth = True
        except Exception as e:
            print(f"  WARN synthetic data: {e}")

    synth_mv_group.add_to(m)
    synth_lv_group.add_to(m)
    synth_node_group.add_to(m)

    # --- Layer control and minimap ────────────────────────────────────────────
    folium.LayerControl(collapsed=False).add_to(m)
    try:
        fplugins.MiniMap(
            tile_layer="CartoDB dark_matter",
            position="bottomleft",
            width=130, height=130,
        ).add_to(m)
    except Exception:
        pass

    # --- Status banner and legend (injected as HTML) ─────────────────────────
    m.get_root().html.add_child(
        folium.Element(_status_banner_html(has_synth, label))
    )
    m.get_root().html.add_child(folium.Element(_legend_html()))

    out_path = os.path.join(REPORTS_DIR, f"case_study_{area_id}.html")
    m.save(out_path)
    print(f"  Interactive map: {out_path}")
    return out_path


# ─────────────────────────────────────────────────────────────────────────────
# CLI entry point
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render case study overview PNG and interactive folium maps."
    )
    parser.add_argument(
        "--area",
        choices=list(CASE_STUDIES.keys()),
        default=None,
        help="Render a single area map (default: render all + overview).",
    )
    args = parser.parse_args()

    conn = _get_conn()
    if conn:
        print("DB connection: OK")
    else:
        print("DB connection: OFFLINE — maps will omit DB layers")

    if args.area is None:
        # Full render: overview + both interactive maps
        render_overview_png(conn)
        for key in CASE_STUDIES:
            render_interactive_map(key, conn)
    else:
        render_interactive_map(args.area, conn)

    if conn:
        conn.close()
    print("\nRendering complete.")


if __name__ == "__main__":
    main()
