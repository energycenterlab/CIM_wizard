"""Dynamizer ADE (prefix dym, CityGML 2.0, TUM) reads and the cim_ts values they point to.

Link chain, resolved on every read:
    city object --dym_dynamizer.cityobject_dynamizers_id--> Dynamizer
    Dynamizer   --linktosensor_id--> dym_sensorconnection
    SensorConnection (servicetype 'CIM-TS ...', sensorid = cim_ts.series.id) --> cim_ts.observation
Values are UTC; for EnergyPlus series each timestamp is the end of its interval.
PostgreSQL 13 has no date_bin(), so aggregation bins are built from epoch seconds:
a value at t belongs to the bin (end - every, end] with end = ceil(t / every) * every.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

CIM_TS_SERVICE = "CIM-TS%"

# series id behind a SensorConnection, NULL for other service types (no cast error on them)
_SERIES_ID = """CASE WHEN sc.servicetype LIKE :svc AND sc.sensorid ~ '^[0-9]+$'
                     THEN sc.sensorid::integer END"""


def read_object_dynamizers(conn: Connection, gmlid: str) -> list[dict[str, Any]] | None:
    """Dynamizers nested in one city object, with their SensorConnection and generic attributes.
    None when the object does not exist."""
    owner = conn.execute(text("SELECT id FROM cityobject WHERE gmlid = :g LIMIT 1"), {"g": gmlid}).scalar()
    if owner is None:
        return None
    rows = conn.execute(text(f"""
        SELECT c.gmlid, c.name, c.lineage, d.attributeref, d.starttime, d.endtime,
               sc.sensorid, sc.servicetype, sc.linktoobservation, sc.linktosensorml, sc.sensorlocation,
               {_SERIES_ID} AS series_id,
               (SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.intval::text, g.realval::text))
                  FROM cityobject_genericattrib g WHERE g.cityobject_id = d.id) AS attributes
        FROM dym_dynamizer d
        JOIN cityobject c ON c.id = d.id
        LEFT JOIN dym_sensorconnection sc ON sc.id = d.linktosensor_id
        WHERE d.cityobject_dynamizers_id = :owner
        ORDER BY c.gmlid"""), {"owner": owner, "svc": CIM_TS_SERVICE}).mappings()
    return [
        {
            "gmlid": r["gmlid"],
            "name": r["name"],
            "lineage": r["lineage"],
            "attributeRef": r["attributeref"],
            "startTime": r["starttime"],
            "endTime": r["endtime"],
            "attributes": r["attributes"] or {},
            "sensorConnection": {
                "sensorID": r["sensorid"],
                "serviceType": r["servicetype"],
                "linkToObservation": r["linktoobservation"],
                "linkToSensorML": r["linktosensorml"],
                "sensorLocation": r["sensorlocation"],
            },
            "cim_ts_series_id": r["series_id"],
        }
        for r in rows
    ]


def read_series_meta(conn: Connection, series_id: int) -> dict[str, Any] | None:
    row = conn.execute(text("""
        SELECT s.id, s.feature_gmlid, s.property, s.uom, s.run, s.source, s.source_detail,
               extract(epoch FROM s.step)::integer AS step_s, s.ts_meaning,
               min(o.ts) AS first_ts, max(o.ts) AS last_ts, count(o.ts) AS n
        FROM cim_ts.series s LEFT JOIN cim_ts.observation o ON o.series_id = s.id
        WHERE s.id = :id GROUP BY s.id"""), {"id": series_id}).mappings().first()
    return dict(row) if row else None


def building_series(conn: Connection, building: str) -> list[dict[str, Any]]:
    """Every cim_ts series reached through the Dynamizers of a building's thermal zones."""
    rows = conn.execute(text(f"""
        SELECT z.gmlid AS zone, s.id AS series_id, s.property, s.run, s.uom, s.ts_meaning,
               extract(epoch FROM s.step)::integer AS step_s, d.starttime, d.endtime
        FROM cityobject b
        JOIN ng3_building_partition p ON p.building_id = b.id
        JOIN cityobject z ON z.id = p.id
        JOIN dym_dynamizer d ON d.cityobject_dynamizers_id = z.id
        JOIN dym_sensorconnection sc ON sc.id = d.linktosensor_id
        JOIN cim_ts.series s ON s.id = {_SERIES_ID}
        WHERE b.gmlid = :building
        ORDER BY s.property, s.run, z.gmlid"""), {"building": building, "svc": CIM_TS_SERVICE}).mappings()
    return [dict(r) for r in rows]


def series_span(conn: Connection, series_ids: list[int]) -> dict[str, Any]:
    row = conn.execute(text("""
        SELECT min(ts) AS first_ts, max(ts) AS last_ts, min(value) AS vmin, max(value) AS vmax
        FROM cim_ts.observation WHERE series_id = ANY(:ids)"""), {"ids": series_ids}).mappings().first()
    return dict(row)


def read_values(conn: Connection, series_ids: list[int], start: datetime, end: datetime,
                every_s: int | None) -> list[tuple[int, datetime, float | None]]:
    """(series_id, t, value) for start < t <= end; with every_s, means per bin labelled by bin end."""
    params = {"ids": series_ids, "start": start, "end": end}
    if every_s is None:
        sql = """SELECT series_id, ts, value FROM cim_ts.observation
                 WHERE series_id = ANY(:ids) AND ts > :start AND ts <= :end ORDER BY series_id, ts"""
    else:
        params["every"] = every_s
        sql = """SELECT series_id,
                        to_timestamp(ceil(extract(epoch FROM ts) / :every) * :every) AS t,
                        avg(value) AS value
                 FROM cim_ts.observation
                 WHERE series_id = ANY(:ids) AND ts > :start AND ts <= :end
                 GROUP BY 1, 2 ORDER BY 1, 2"""
    return [tuple(r) for r in conn.execute(text(sql), params)]


# ---------------------------------------------------------------------------
# Dynamizers that change an appearance (attributeRef into app:...), with inline time series
# (dynamicData -> dym_atomictimeseries.dynamicdatatvp, a TimeseriesML TVP document).
# Used for the seasonal crown colours of the street trees: one Dynamizer per colour class
# overrides the diffuseColor of the class's X3DMaterial over the year.
# ---------------------------------------------------------------------------
_TSML = "{http://www.opengis.net/tsml/1.0}"
_XLINK = "{http://www.w3.org/1999/xlink}"
_TARGET = re.compile(r"^//app:(?P<type>\w+)\[@gml:id='(?P<gmlid>[^']+)'\]/app:(?P<attr>\w+)$")


def parse_tvp(document: str | None) -> dict[str, Any] | None:
    """TimeseriesML TVP text -> {interpolation, uom, points: [{time, value, comment}]}.
    A value of three numbers (an X3D colour) becomes a list; one number a float; else a string."""
    if not document:
        return None
    root = ET.fromstring(document)
    interp = root.find(f".//{_TSML}defaultPointMetadata//{_TSML}interpolationType")
    uom = root.find(f".//{_TSML}defaultPointMetadata//{_TSML}uom")
    points = []
    for tvp in root.iter(f"{_TSML}TimeValuePair"):
        raw = (tvp.findtext(f"{_TSML}value") or "").strip()
        try:
            nums = [float(x) for x in raw.split()]
            value: Any = nums if len(nums) > 1 else nums[0]
        except (ValueError, IndexError):
            value = raw
        points.append({"time": tvp.findtext(f"{_TSML}time"), "value": value,
                       "comment": tvp.findtext(f"{_TSML}comment")})
    return {
        "interpolation": interp.get(f"{_XLINK}title") if interp is not None else None,
        "uom": uom.text if uom is not None else None,
        "points": points,
    }


_STEP = {"ConstSucc", "constantInSucceedingInterval"}  # each value holds until the next point


def value_at(series: dict[str, Any], at: datetime, cycle_years: int | None) -> dict[str, Any] | None:
    """Value at `at`: linear with the comment (phase) of the nearer point, or for a step series
    (interpolation ConstSucc) the value and comment of the last point at or before `at`. With
    cycle_years the series repeats, so any date maps into its span by whole years."""
    pts = [(datetime.fromisoformat(p["time"]), p) for p in series["points"]]
    if not pts or not isinstance(pts[0][1]["value"], (list, float)):
        return None
    first, last = pts[0][0], pts[-1][0]
    t = at.astimezone(first.tzinfo)
    if cycle_years:
        shift = first.year - t.year
        t = t.replace(year=t.year + shift, day=min(t.day, 28) if (t.month, t.day) == (2, 29) else t.day)
        while t >= last:
            t = t.replace(year=t.year - cycle_years)
        while t < first:
            t = t.replace(year=t.year + cycle_years)
    if t < first or t > last:
        return None
    if series.get("interpolation") in _STEP:
        t0, p0 = [(ti, p) for ti, p in pts if ti <= t][-1]
        return {"time": t.isoformat(), "value": p0["value"], "comment": p0["comment"]}
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            f = (t - t0).total_seconds() / ((t1 - t0).total_seconds() or 1)
            v0, v1 = p0["value"], p1["value"]
            if isinstance(v0, list):
                value = [round(a + (b - a) * f, 4) for a, b in zip(v0, v1)]
            else:
                value = round(v0 + (v1 - v0) * f, 4)
            return {"time": t.isoformat(), "value": value, "comment": p0["comment"] if f < 0.5 else p1["comment"]}
    return None


def rgb_hex(value: Any) -> str | None:
    if isinstance(value, list) and len(value) == 3:
        return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in value)
    return None


def read_appearance_dynamizers(conn: Connection, lineage: str | None) -> list[dict[str, Any]]:
    """Dynamizers whose attributeRef points into an appearance (app:...), with their inline
    AtomicTimeseries parsed."""
    rows = conn.execute(text("""
        SELECT c.gmlid, c.name, c.description, c.lineage, d.attributeref, d.starttime, d.endtime,
               tc.gmlid AS ts_gmlid, a.dynamicdatatvp,
               (SELECT jsonb_object_agg(g.attrname, COALESCE(g.strval, g.intval::text, g.realval::text))
                  FROM cityobject_genericattrib g WHERE g.cityobject_id = d.id) AS attributes
        FROM dym_dynamizer d
        JOIN cityobject c ON c.id = d.id
        LEFT JOIN cityobject tc ON tc.id = d.dynamicdata_id
        LEFT JOIN dym_atomictimeseries a ON a.id = d.dynamicdata_id
        WHERE d.attributeref LIKE '//app:%'
          AND (CAST(:lineage AS text) IS NULL OR c.lineage = :lineage)
        ORDER BY c.gmlid"""), {"lineage": lineage}).mappings()
    out = []
    for r in rows:
        m = _TARGET.match(r["attributeref"] or "")
        out.append({
            "gmlid": r["gmlid"],
            "name": r["name"],
            "description": r["description"],
            "lineage": r["lineage"],
            "attributeRef": r["attributeref"],
            "target": {"type": m["type"], "gmlid": m["gmlid"], "attribute": m["attr"]} if m else None,
            "startTime": r["starttime"],
            "endTime": r["endtime"],
            "attributes": r["attributes"] or {},
            "dynamicData": {"gmlid": r["ts_gmlid"], **(parse_tvp(r["dynamicdatatvp"]) or {})},
        })
    return out
