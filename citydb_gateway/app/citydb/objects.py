"""Flat attributes of one city object, for the visualizer's info panel.

Picking in the 3DCityDB web client returns the gml:id of the clicked object: a building,
or (windows layer) a window, or a tree/road/relief feature. Buildings get their core
attributes plus the surface summary; other objects get class, name and generic attributes.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, text

from app.citydb.buildings import read_buildings, read_generic_attributes
from app.citydb.geometry import read_openings, read_surfaces
from app.exporters.geojson import json_value
from app.exporters.json_detail import surface_summary

BUILDING_FIELDS = (
    "function", "usage", "class", "year_of_construction", "roof_type",
    "measured_height", "storeys_above_ground", "storeys_below_ground",
)


def read_object_summary(conn: Connection, gmlid: str) -> dict[str, Any] | None:
    row = conn.execute(
        text(
            "SELECT c.id, c.gmlid, c.name, o.classname, c.objectclass_id FROM cityobject c "
            "JOIN objectclass o ON o.id = c.objectclass_id WHERE c.gmlid = :gmlid LIMIT 1"
        ),
        {"gmlid": gmlid},
    ).mappings().first()
    if row is None:
        return None
    summary: dict[str, Any] = {"gmlid": row["gmlid"], "object_class": row["classname"], "name": row["name"]}
    if row["objectclass_id"] in (25, 26):
        building = read_buildings(conn, [row["id"]])[0]
        for field in BUILDING_FIELDS:
            summary[field] = json_value(building.get(field))
        surfaces = surface_summary(read_surfaces(conn, [row["id"]]), read_openings(conn, [row["id"]]))
        for name, values in surfaces["by_class"].items():
            summary[f"{name}_area_m2"] = values["area_m2"]
        summary["window_count"] = surfaces["window_count"]
        summary["window_area_m2"] = surfaces["window_area_m2"]
        summary["wwr"] = surfaces["wwr"]
    for attribute in read_generic_attributes(conn, [row["id"]]).get(row["id"], []):
        summary.setdefault(attribute["name"], json_value(attribute["value"]))
    return summary
