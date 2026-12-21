"""Shared constants of the GTT public transport calculators (from cim-database/transit/).

GTT data: non-commercial use only; credit "Data source: GTT S.p.A. – Gruppo Torinese Trasporti" with a
link to https://www.gtt.to.it (even where aperTO labels the static dataset CC BY).
"""
from __future__ import annotations

from ._street_lamps import _box as box

GTFS_URL = "https://www.gtt.to.it/open_data/gtt_gtfs.zip"
VEHICLE_POSITIONS_URL = "https://percorsieorari.gtt.to.it/das_gtfsrt/vehicle_position.aspx"   # https only
USER_AGENT = "cim-wizard-pipeline/0.1 (Torino digital twin, research, non-commercial)"
ATTRIBUTION = "Data source: GTT S.p.A. – Gruppo Torinese Trasporti (https://www.gtt.to.it), non-commercial use"
MODES = {0: "tram", 1: "metro", 2: "rail", 3: "bus", 7: "funicular"}
MODE_COLOURS = {"metro": "#d0021b", "tram": "#c9962b", "bus": "#f28c28", "rail": "#5b5b5b", "funicular": "#2e8b57"}
VEHICLE_LENGTH_M = {"bus": 12.0, "tram": 28.0, "metro": 26.3, "funicular": 12.0, "rail": 60.0}
VEHICLE_WIDTH_M = {"bus": 2.55, "tram": 2.4, "metro": 2.1, "funicular": 2.4, "rail": 2.9}
VEHICLE_HEIGHT_M = {"bus": 3.2, "tram": 3.5, "metro": 3.3, "funicular": 3.0, "rail": 4.2}

STEP_M = 10.0          # spacing of draped vertices
LIFT_ROUTE = 0.35      # route curves just above the road surface (roads = relief + 0.30)
LIFT_TRACK = 0.32      # tram track bed
STOP_LIFT = 0.30       # stops stand on the road / pavement surface
METRO_DEPTH = 18.0     # metro rail level below the relief: an assumption, no open depth data
TRACK_WIDTH = 1.6

MATERIALS = {   # gml:id -> (diffuse RGB 0..1, transparency)
    "mat_stop_frame": ((0.26, 0.28, 0.30), 0.0),
    "mat_stop_glass": ((0.70, 0.82, 0.88), 0.55),
    "mat_stop_sign": ((0.96, 0.66, 0.08), 0.0),
    "mat_metro_sign": ((0.80, 0.08, 0.10), 0.0),
    "mat_metro_station": ((0.78, 0.78, 0.74), 0.0),
    "mat_tram_track": ((0.42, 0.40, 0.37), 0.0),
}


def prototypes() -> dict[str, dict[str, list]]:
    """{prototype id: {material id: polygons}} in metres, z up, origin on the ground.
    Stops face the road at -y; the metro station hall's x runs along the track, origin at rail level."""
    b = box
    pole = {"mat_stop_frame": b(-0.04, 0.04, -0.04, 0.04, 0, 2.6),
            "mat_stop_sign": b(-0.015, 0.015, -0.6, -0.04, 2.0, 2.6)}
    shelter = {
        "mat_stop_frame": (b(-2.1, 2.1, -0.15, 1.5, 2.45, 2.55)
                           + b(-2.0, -1.9, 1.25, 1.35, 0, 2.45) + b(1.9, 2.0, 1.25, 1.35, 0, 2.45)
                           + b(-1.2, 1.2, 0.95, 1.3, 0.42, 0.47) + b(2.35, 2.43, -0.04, 0.04, 0, 2.6)),
        "mat_stop_glass": b(-1.9, 1.9, 1.3, 1.33, 0.15, 2.35) + b(-2.0, -1.97, 0.15, 1.25, 0.15, 2.35),
        "mat_stop_sign": b(2.375, 2.405, -0.6, -0.04, 2.0, 2.6),
    }
    entrance = {"mat_stop_frame": b(-0.12, 0.12, -0.12, 0.12, 0, 2.6),
                "mat_metro_sign": b(-0.3, 0.3, -0.3, 0.3, 2.6, 3.2)}
    station = {"mat_metro_station": b(-30, 30, -8, 8, -1, 7)}
    return {"proto_stop_pole": pole, "proto_stop_shelter": shelter,
            "proto_metro_entrance": entrance, "proto_metro_station": station}


def gtfs_seconds(text) -> float:
    """'25:10:00' -> seconds after the service day's midnight (GTFS times may pass 24 h)."""
    if not isinstance(text, str) or ":" not in text:
        return float("nan")
    h, m, s = text.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)
