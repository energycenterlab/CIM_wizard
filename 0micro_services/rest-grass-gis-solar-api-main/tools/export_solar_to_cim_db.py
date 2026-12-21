#!/usr/bin/env python3
"""Export a city run of tools/run_city_tiles.py as SQL for the CIM integrated database.

Writes one gzipped SQL file that loads (or reloads) one run into schema ``cim_solar`` of
``cim_wizard_integrated`` (container cim-integrateddb on eclab3, port 15432). Tables:

  pv_run             one row per run: method, parameters, suitable-area rule, timing
  pv_tile            the run's tiles: status, counts, run time, tile square
  pv_area            one row per suitable roof area: building_id, roof_type, areas, slope,
                     azimuth, yearly clear-sky irradiation and energy, polygon (4326 and 32632)
  pv_area_month      per area and month: representative-day irradiation, monthly
                     irradiation and energy
  pv_building        one row per project building (all of buildings_with_addresses.csv):
                     PV area, yearly irradiation and energy, footprint, PV-area MultiPolygon,
                     and the matching cim_vector.cim_wizard_building (footprint overlap)
  pv_building_month  per building and month: energy
  v_cim_building_pv  view: cim_vector.cim_wizard_building ids with their PV figures

Rows are keyed by run_id, so other runs (e.g. with flat roofs) can be loaded next to this
one; loading a run_id again replaces that run only. Energy = irradiation x inclined area,
since r.sun gives irradiation per m2 of the sloped roof surface.

Usage (webgis env), then load on the server:
  python tools/export_solar_to_cim_db.py \\
      --results results/city_tiles --csv ../../env_info_modeler/core_logic/buildings_with_addresses.csv \\
      --roofs results/citygml_roofs/roofs.parquet --run-id torino_2026_11_pitched \\
      --out cim_solar_torino_2026_11_pitched.sql.gz
  zcat cim_solar_torino_2026_11_pitched.sql.gz | ssh eclabuser@130.192.238.11 \\
      docker exec -i cim-integrateddb psql -U cim_wizard_user -d cim_wizard_integrated -q -v ON_ERROR_STOP=1
"""

from __future__ import annotations

import argparse
import calendar
import csv
import gzip
import io
import json
import math
import os
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import MultiPolygon, box

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_city_tiles import REPRESENTATIVE_DAYS, assign_tiles, load_buildings  # noqa: E402

EPSG = 32632
MONTH_DOY = {month: doy for doy, month in REPRESENTATIVE_DAYS.items()}
DAYS_IN_MONTH = {m: calendar.monthrange(2026, m)[1] for m in range(1, 13)}  # as run_city_tiles


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--results", required=True, help="run folder: areas_city.parquet, suitable_areas_city.parquet, "
                                                     "state.jsonl, tiles.csv (run_city_tiles.py merge)")
    ap.add_argument("--csv", required=True, help="buildings_with_addresses.csv (building_id, footprint)")
    ap.add_argument("--roofs", help="roofs.parquet of tools/citygml_roof_pv.py (marks buildings with CityGML roofs)")
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--title", default="Torino rooftop PV potential, clear sky, solar service city run")
    ap.add_argument("--flat-roofs", action="store_true", help="the run counted flat roofs (run without --no-flat-roofs "
                                                              "on a backend with the flat-roof rule)")
    ap.add_argument("--tile-size", type=float, default=750.0)
    ap.add_argument("--out", required=True, help="output .sql.gz")
    return ap.parse_args(argv)


# ---------------------------------------------------------------------------- helpers

def ewkb(geoms, srid: int) -> list:
    arr = shapely.set_srid(np.asarray(geoms, dtype=object), srid)
    out = shapely.to_wkb(arr, hex=True, include_srid=True)
    return [None if g is None else v for g, v in zip(geoms, out)]


def as_multipolygon(geom):
    if geom is None or geom.is_empty:
        return None
    polys = []
    for part in shapely.get_parts(geom):
        if part.geom_type == "Polygon":
            polys.append(part)
        elif part.geom_type == "MultiPolygon":
            polys.extend(part.geoms)
    return MultiPolygon(polys) if polys else None


def valid_multipolygons(geoms) -> list:
    return [as_multipolygon(shapely.make_valid(geom)) if geom is not None else None for geom in geoms]


def sql_lit(value) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def copy_block(table: str, df: pd.DataFrame) -> str:
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="", quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
    cols = ", ".join(df.columns)
    return f"COPY {table} ({cols}) FROM stdin WITH (FORMAT csv);\n{buf.getvalue()}\\.\n\n"


# ---------------------------------------------------------------------------- data

def build_areas(results: str) -> tuple[pd.DataFrame, gpd.GeoDataFrame]:
    areas = pd.read_parquet(os.path.join(results, "areas_city.parquet"))
    geoms = gpd.read_parquet(os.path.join(results, "suitable_areas_city.parquet"))
    if "roof_type" not in areas.columns:
        areas["roof_type"] = None
    areas["roof_type"] = areas["roof_type"].fillna("pitched")
    g = geoms[["tile", "suitable_area_id", "geometry"]].merge(
        areas, on=["tile", "suitable_area_id"], how="inner", validate="one_to_one")
    g = gpd.GeoDataFrame(g, geometry="geometry", crs=geoms.crs).to_crs(EPSG)
    if len(g) != len(areas) or len(g) != len(geoms):
        raise SystemExit(f"areas ({len(areas)}) and geometries ({len(geoms)}) do not match ({len(g)} joined)")
    # raster outlines can touch themselves at a corner (invalid rings): repair, keep polygons
    g["geometry"] = valid_multipolygons(g.geometry.to_numpy())

    g["area_inclined_m2"] = g["effective_area_m2"] / np.cos(np.radians(g["slope_mean"]))
    month_cols = [f"clearsky_wh_m2_day_m{m:02d}" for m in range(1, 13)]
    kwh_m2_month = np.column_stack([g[c].to_numpy() * DAYS_IN_MONTH[m] / 1000.0 for m, c in enumerate(month_cols, 1)])
    g["clearsky_kwh_m2_yr"] = kwh_m2_month.sum(axis=1)
    g["clearsky_kwh_yr"] = g["clearsky_kwh_m2_yr"] * g["area_inclined_m2"]
    g["building_id"] = g["building_id"].astype("int64")

    month = pd.DataFrame({
        "tile": np.repeat(g["tile"].to_numpy(), 12),
        "suitable_area_id": np.repeat(g["suitable_area_id"].to_numpy(), 12),
        "building_id": np.repeat(g["building_id"].to_numpy(), 12),
        "month": np.tile(np.arange(1, 13), len(g)),
    })
    month["representative_doy"] = month["month"].map(MONTH_DOY)
    month["clearsky_wh_m2_day"] = g[month_cols].to_numpy().ravel()
    month["clearsky_kwh_m2_month"] = kwh_m2_month.ravel()
    month["clearsky_kwh_month"] = kwh_m2_month.ravel() * np.repeat(g["area_inclined_m2"].to_numpy(), 12)
    return month, g


def build_buildings(args, g: gpd.GeoDataFrame, tile_status: dict) -> gpd.GeoDataFrame:
    b = load_buildings(args.csv, EPSG)[["bid", "gml_id", "cx", "cy", "geometry"]].rename(columns={"bid": "building_id"})
    b["tile"] = assign_tiles(b, args.tile_size)
    b["tile_status"] = b["tile"].map(tile_status).fillna("not_run")
    if args.roofs:
        in_gml = set(pd.read_parquet(args.roofs, columns=["building_id"])["building_id"].astype("int64"))
        b["in_citygml"] = b["building_id"].isin(in_gml)
    else:
        b["in_citygml"] = None
    b["footprint_area_m2"] = b.geometry.area

    w_incl = g["area_inclined_m2"]
    per = pd.DataFrame({
        "building_id": g["building_id"],
        "pv_areas": 1,
        "pv_area_m2": g["effective_area_m2"],
        "pv_area_inclined_m2": w_incl,
        "pv_areas_ge4": (g["effective_area_m2"] >= 4).astype(int),
        "pv_area_ge4_m2": g["effective_area_m2"].where(g["effective_area_m2"] >= 4, 0.0),
        "pv_area_pitched_m2": g["effective_area_m2"].where(g["roof_type"] == "pitched", 0.0),
        "pv_area_flat_m2": g["effective_area_m2"].where(g["roof_type"] == "flat", 0.0),
        "slope_x_a": g["slope_mean"] * w_incl,
        "azimuth_x_a": g["azimuth_deg"] * w_incl,
        "clearsky_kwh_yr": g["clearsky_kwh_yr"],
    }).groupby("building_id").sum()
    per["mean_slope_deg"] = per.pop("slope_x_a") / per["pv_area_inclined_m2"]
    per["mean_azimuth_deg"] = per.pop("azimuth_x_a") / per["pv_area_inclined_m2"]
    per["clearsky_kwh_m2_yr"] = per["clearsky_kwh_yr"] / per["pv_area_inclined_m2"]
    rng = g.groupby("building_id")["clearsky_kwh_m2_yr"].agg(["min", "max"])
    per["clearsky_kwh_m2_yr_min"], per["clearsky_kwh_m2_yr_max"] = rng["min"], rng["max"]

    b = b.merge(per, left_on="building_id", right_index=True, how="left")
    zero_cols = ["pv_areas", "pv_areas_ge4"]
    b[zero_cols] = b[zero_cols].fillna(0).astype(int)
    for c in ("pv_area_m2", "pv_area_inclined_m2", "pv_area_ge4_m2", "pv_area_pitched_m2", "pv_area_flat_m2",
              "clearsky_kwh_yr"):
        b[c] = b[c].fillna(0.0)
    b["pv_share_of_footprint"] = b["pv_area_m2"] / b["footprint_area_m2"].where(b["footprint_area_m2"] > 0)

    union = g[["building_id", "geometry"]].dissolve(by="building_id").geometry.map(as_multipolygon)
    pv_geom = gpd.GeoSeries(b["building_id"].map(union).to_numpy(), crs=EPSG)
    b["pv_geom"] = valid_multipolygons(pv_geom.to_crs(4326).to_numpy())
    b["footprint"] = valid_multipolygons(b.geometry.to_crs(4326).to_numpy())
    return b


def build_tiles(args, buildings: gpd.GeoDataFrame, state: list[dict]) -> pd.DataFrame:
    x0 = math.floor(buildings["cx"].min() / args.tile_size) * args.tile_size
    y0 = math.floor(buildings["cy"].min() / args.tile_size) * args.tile_size
    counts = pd.read_csv(os.path.join(args.results, "tiles.csv"))
    last = {}
    for rec in state:
        if rec.get("tile"):
            last[rec["tile"]] = rec
    rows = []
    for tile, n in zip(counts["tile"], counts["buildings"]):
        rec = last.get(tile, {})
        status = rec.get("status") or "not_run"
        if status == "failed" and "no_suitable_areas" in str(rec.get("error", "")):
            status = "no_suitable_areas"
        ix, iy = int(tile[1:4]), int(tile[6:9])
        sq = box(x0 + ix * args.tile_size, y0 + iy * args.tile_size,
                 x0 + (ix + 1) * args.tile_size, y0 + (iy + 1) * args.tile_size)
        rows.append({
            "tile": tile, "status": status, "buildings": int(n),
            "suitable_areas": rec.get("suitable_areas"), "seconds": rec.get("seconds"),
            "dsm_cols": rec.get("cols"), "dsm_rows": rec.get("rows"),
            "citygml_roof_faces": rec.get("citygml_faces"), "lod1_flat_roofs": rec.get("lod1_buildings"),
            "finished_at": rec.get("utc"), "geometry": sq,
        })
    t = gpd.GeoDataFrame(rows, geometry="geometry", crs=EPSG)
    t["geom"] = t.geometry.to_crs(4326).to_numpy()
    return t


# ---------------------------------------------------------------------------- SQL

DDL = """
CREATE SCHEMA IF NOT EXISTS cim_solar;
COMMENT ON SCHEMA cim_solar IS 'Rooftop PV potential from the GRASS/Actinia solar service (0micro_services/rest-grass-gis-solar-api-main), city runs of tools/run_city_tiles.py, loaded by tools/export_solar_to_cim_db.py. building_id = project building_id of env_info_modeler buildings_with_addresses.csv (CityGML gml:id b_<building_id>).';

CREATE TABLE IF NOT EXISTS cim_solar.pv_run (
    run_id        text PRIMARY KEY,
    title         text NOT NULL,
    method        text,
    rule          jsonb,
    parameters    jsonb,
    started_at    timestamptz,
    finished_at   timestamptz,
    tiles         integer,
    buildings     integer,
    suitable_areas integer,
    loaded_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cim_solar.pv_tile (
    run_id         text NOT NULL REFERENCES cim_solar.pv_run ON DELETE CASCADE,
    tile           text NOT NULL,
    status         text NOT NULL,
    buildings      integer,
    suitable_areas integer,
    seconds        double precision,
    dsm_cols       integer,
    dsm_rows       integer,
    citygml_roof_faces integer,
    lod1_flat_roofs integer,
    finished_at    timestamptz,
    geom           geometry(Polygon, 4326),
    PRIMARY KEY (run_id, tile)
);

CREATE TABLE IF NOT EXISTS cim_solar.pv_area (
    run_id              text NOT NULL REFERENCES cim_solar.pv_run ON DELETE CASCADE,
    tile                text NOT NULL,
    suitable_area_id    integer NOT NULL,
    building_id         bigint NOT NULL,
    roof_type           text NOT NULL,
    effective_area_m2   double precision NOT NULL,
    area_inclined_m2    double precision NOT NULL,
    slope_deg           double precision,
    aspect_grass_deg    double precision,
    azimuth_deg         double precision,
    clearsky_kwh_m2_yr  double precision,
    clearsky_kwh_yr     double precision,
    geom                geometry(MultiPolygon, 4326) NOT NULL,
    geom_32632          geometry(MultiPolygon, 32632) NOT NULL,
    PRIMARY KEY (run_id, tile, suitable_area_id)
);
CREATE INDEX IF NOT EXISTS pv_area_building_idx ON cim_solar.pv_area (run_id, building_id);
CREATE INDEX IF NOT EXISTS pv_area_geom_gix ON cim_solar.pv_area USING gist (geom);

CREATE TABLE IF NOT EXISTS cim_solar.pv_area_month (
    run_id                text NOT NULL,
    tile                  text NOT NULL,
    suitable_area_id      integer NOT NULL,
    building_id           bigint NOT NULL,
    month                 smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    representative_doy    smallint NOT NULL,
    clearsky_wh_m2_day    double precision,
    clearsky_kwh_m2_month double precision,
    clearsky_kwh_month    double precision,
    PRIMARY KEY (run_id, tile, suitable_area_id, month),
    FOREIGN KEY (run_id, tile, suitable_area_id) REFERENCES cim_solar.pv_area ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS pv_area_month_building_idx ON cim_solar.pv_area_month (run_id, building_id, month);

CREATE TABLE IF NOT EXISTS cim_solar.pv_building (
    run_id                  text NOT NULL REFERENCES cim_solar.pv_run ON DELETE CASCADE,
    building_id             bigint NOT NULL,
    gml_id                  text NOT NULL,
    in_citygml              boolean,
    tile                    text NOT NULL,
    tile_status             text NOT NULL,
    pv_areas                integer NOT NULL,
    pv_area_m2              double precision NOT NULL,
    pv_area_inclined_m2     double precision NOT NULL,
    pv_areas_ge4            integer NOT NULL,
    pv_area_ge4_m2          double precision NOT NULL,
    pv_area_pitched_m2      double precision NOT NULL,
    pv_area_flat_m2         double precision NOT NULL,
    mean_slope_deg          double precision,
    mean_azimuth_deg        double precision,
    clearsky_kwh_m2_yr      double precision,
    clearsky_kwh_m2_yr_min  double precision,
    clearsky_kwh_m2_yr_max  double precision,
    clearsky_kwh_yr         double precision NOT NULL,
    footprint_area_m2       double precision,
    pv_share_of_footprint   double precision,
    cim_building_id         uuid,
    cim_overlap_share       double precision,
    cim_match_iou           double precision,
    footprint               geometry(MultiPolygon, 4326),
    pv_geom                 geometry(MultiPolygon, 4326),
    PRIMARY KEY (run_id, building_id)
);
CREATE INDEX IF NOT EXISTS pv_building_cim_idx ON cim_solar.pv_building (cim_building_id);
CREATE INDEX IF NOT EXISTS pv_building_footprint_gix ON cim_solar.pv_building USING gist (footprint);
CREATE INDEX IF NOT EXISTS pv_building_pv_geom_gix ON cim_solar.pv_building USING gist (pv_geom);

CREATE TABLE IF NOT EXISTS cim_solar.pv_building_month (
    run_id             text NOT NULL,
    building_id        bigint NOT NULL,
    month              smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    clearsky_kwh_month double precision NOT NULL,
    PRIMARY KEY (run_id, building_id, month),
    FOREIGN KEY (run_id, building_id) REFERENCES cim_solar.pv_building ON DELETE CASCADE
);

CREATE OR REPLACE VIEW cim_solar.v_cim_building_pv AS
SELECT a.*, a.clearsky_kwh_yr / NULLIF(a.pv_area_inclined_m2, 0) AS clearsky_kwh_m2_yr, w.building_geometry
FROM (
    SELECT run_id, cim_building_id,
           count(*) AS project_buildings,
           count(*) FILTER (WHERE pv_areas > 0) AS project_buildings_with_pv,
           array_agg(building_id ORDER BY building_id) AS project_building_ids,
           sum(pv_areas) AS pv_areas, sum(pv_area_m2) AS pv_area_m2,
           sum(pv_area_inclined_m2) AS pv_area_inclined_m2, sum(pv_area_ge4_m2) AS pv_area_ge4_m2,
           sum(clearsky_kwh_yr) AS clearsky_kwh_yr
    FROM cim_solar.pv_building
    WHERE cim_building_id IS NOT NULL
    GROUP BY run_id, cim_building_id
) a
JOIN cim_vector.cim_wizard_building w ON w.building_id = a.cim_building_id;
COMMENT ON VIEW cim_solar.v_cim_building_pv IS 'PV figures per cim_vector.cim_wizard_building: sums over the project buildings linked to it (pv_building.cim_building_id). CIM buildings are often blocks of several project buildings.';
"""

COMMENTS = {
    "cim_solar.pv_run": "One row per city run of the solar service. rule = suitable-area rule; parameters = DSM, horizon and r.sun settings.",
    "cim_solar.pv_tile": "Tiles of a run (750 m squares; a building belongs to the tile holding its footprint centroid). status: done, no_suitable_areas (tile had no suitable roof), failed, not_run.",
    "cim_solar.pv_area": "Suitable roof areas: connected 1 m DSM cells of one building that pass the suitable-area rule.",
    "cim_solar.pv_area.effective_area_m2": "Horizontal projection: number of 1 m DSM cells.",
    "cim_solar.pv_area.area_inclined_m2": "Roof surface along the slope: effective_area_m2 / cos(slope_deg).",
    "cim_solar.pv_area.slope_deg": "Mean roof slope of the area's cells, degrees.",
    "cim_solar.pv_area.aspect_grass_deg": "Mean GRASS aspect, degrees counterclockwise from east (270 = south).",
    "cim_solar.pv_area.azimuth_deg": "Facing direction, degrees clockwise from north (180 = south) = (90 - aspect) mod 360.",
    "cim_solar.pv_area.roof_type": "pitched (slope/aspect rule) or flat (flat-roof rule, runs with flat roofs only).",
    "cim_solar.pv_area.clearsky_kwh_m2_yr": "Clear-sky irradiation per m2 of roof surface per year, with shading by the DSM (r.sun beam + diffuse; 12 representative days x 15 min, scaled by days per month). Upper bound: no clouds.",
    "cim_solar.pv_area.clearsky_kwh_yr": "clearsky_kwh_m2_yr x area_inclined_m2.",
    "cim_solar.pv_area_month.clearsky_wh_m2_day": "Irradiation of the month's representative day (representative_doy), Wh/m2 of roof surface.",
    "cim_solar.pv_area_month.clearsky_kwh_m2_month": "clearsky_wh_m2_day x days in month / 1000.",
    "cim_solar.pv_area_month.clearsky_kwh_month": "clearsky_kwh_m2_month x area_inclined_m2.",
    "cim_solar.pv_building": "One row per project building (buildings_with_addresses.csv). Buildings without suitable areas have pv_areas = 0.",
    "cim_solar.pv_building.in_citygml": "The DSM roof came from the CityGML LoD2 roof surfaces; false = flat LoD1 roof at qt_suolo + altezza_edificio.",
    "cim_solar.pv_building.tile_status": "Status of the building's tile; no_suitable_areas and done both mean computed.",
    "cim_solar.pv_building.pv_area_m2": "Sum of effective_area_m2 of the building's areas (horizontal).",
    "cim_solar.pv_building.pv_areas_ge4": "Areas of at least 4 m2 (single-cell areas are mostly roof-edge artefacts).",
    "cim_solar.pv_building.pv_area_ge4_m2": "pv_area_m2 counting areas of at least 4 m2 only.",
    "cim_solar.pv_building.mean_slope_deg": "Slope weighted by inclined area.",
    "cim_solar.pv_building.mean_azimuth_deg": "Azimuth (clockwise from north) weighted by inclined area.",
    "cim_solar.pv_building.clearsky_kwh_m2_yr": "clearsky_kwh_yr / pv_area_inclined_m2.",
    "cim_solar.pv_building.clearsky_kwh_m2_yr_min": "Lowest clearsky_kwh_m2_yr of the building's areas.",
    "cim_solar.pv_building.clearsky_kwh_m2_yr_max": "Highest clearsky_kwh_m2_yr of the building's areas.",
    "cim_solar.pv_building.pv_share_of_footprint": "pv_area_m2 / footprint_area_m2.",
    "cim_solar.pv_building.cim_building_id": "cim_vector.cim_wizard_building holding most of this footprint (largest overlap, covering >= 50% of the footprint). Many project buildings can share one CIM building (CIM buildings are often blocks).",
    "cim_solar.pv_building.cim_overlap_share": "Share of this footprint inside the best-overlapping cim_wizard_building (also when below 0.5).",
    "cim_solar.pv_building.cim_match_iou": "Intersection over union of this footprint and the best-overlapping cim_wizard_building.",
    "cim_solar.pv_building.footprint": "Project footprint (buildings_with_addresses.csv).",
    "cim_solar.pv_building.pv_geom": "Union of the building's suitable areas.",
}

MATCH_SQL = """
-- link project buildings to cim_vector.cim_wizard_building by footprint overlap
WITH cand AS (
    SELECT b.building_id, w.building_id AS cim_id,
           ST_Area(ST_Intersection(g.fb, g.fw)) AS inter, ST_Area(g.fb) AS ab, ST_Area(g.fw) AS aw
    FROM cim_solar.pv_building b
    JOIN cim_vector.cim_wizard_building w ON ST_Intersects(w.building_geometry, b.footprint)
    CROSS JOIN LATERAL (
        SELECT ST_MakeValid(ST_Transform(b.footprint, 32632)) AS fb,
               ST_MakeValid(ST_Transform(w.building_geometry, 32632)) AS fw
    ) g
    WHERE b.run_id = {run}
), best AS (
    SELECT DISTINCT ON (building_id) building_id, cim_id,
           inter / NULLIF(ab, 0) AS share, inter / NULLIF(ab + aw - inter, 0) AS iou
    FROM cand
    ORDER BY building_id, inter DESC
)
UPDATE cim_solar.pv_building b
SET cim_overlap_share = round(best.share::numeric, 4),
    cim_match_iou = round(best.iou::numeric, 4),
    cim_building_id = CASE WHEN best.share >= 0.5 THEN best.cim_id END
FROM best
WHERE b.run_id = {run} AND b.building_id = best.building_id;
"""


def main(argv=None) -> int:
    args = parse_args(argv)
    run = sql_lit(args.run_id)

    month, g = build_areas(args.results)
    with open(os.path.join(args.results, "state.jsonl"), encoding="utf-8") as fh:
        state = [json.loads(line) for line in fh if line.strip()]
    last = {}
    for rec in state:
        if rec.get("tile"):
            last[rec["tile"]] = rec
    tile_status = {}
    for tile, rec in last.items():
        status = rec.get("status")
        if status == "failed" and "no_suitable_areas" in str(rec.get("error", "")):
            status = "no_suitable_areas"
        tile_status[tile] = status
    b = build_buildings(args, g, tile_status)
    tiles = build_tiles(args, b, state)

    # buildings of tiles that failed for another reason, or never ran, are not computed
    computed = b["tile_status"].isin(["done", "no_suitable_areas"])
    done_times = pd.to_datetime([r["utc"] for r in last.values() if r.get("utc")], utc=True)
    starts = [pd.Timestamp(r["utc"]) - pd.Timedelta(seconds=float(r.get("seconds") or 0))
              for r in last.values() if r.get("utc")]

    rule = {
        "roof_mask": "cells whose centre lies in a project footprint",
        "pitched": {"slope_deg": [10, 45], "aspect_grass_deg": [230, 320], "azimuth_deg": [130, 220]},
        "flat": {"slope_deg_below": 10, "any_aspect": True} if args.flat_roofs else None,
        "split": "areas split at footprint edges; one area = one building",
        "min_area_m2": None,
    }
    parameters = {
        "dsm": {"resolution_m": 1.0, "epsg": EPSG, "source": "CityGML LoD2 roof planes (torino_express_v2_urbem_wrw.gml); "
                "flat LoD1 roofs at qt_suolo + altezza_edificio for buildings without CityGML roofs; ground "
                "interpolated from qt_suolo", "smoothing": "none"},
        "tiling": {"tile_size_m": args.tile_size, "buffer_m": 250.0, "assignment": "footprint centroid"},
        "horizon": {"step_deg": 20.0, "maxdistance_m": 250.0, "distance": 0.5},
        "r_sun": {"representative_days_doy": {str(m): d for m, d in MONTH_DOY.items()}, "timestep_min": 15,
                  "steps_per_day": 73, "albedo": 0.2,
                  "linke_turbidity_by_month": [3.5, 4.3, 4.0, 4.2, 4.6, 4.6, 4.4, 4.5, 4.3, 4.0, 4.4, 4.4],
                  "sky": "clear sky (no clouds)"},
        "monthly_scaling": "representative-day irradiation x days in month (2026 calendar)",
        "energy": "irradiation per m2 of roof surface x inclined area",
    }
    method = ("GRASS r.sun clear-sky beam + diffuse irradiation on a 1 m DSM with horizon shading (250 m), "
              "via the solar service steps upload-real-dsm, dsm-smooth-and-slope-aspect, horizon, "
              "solar-radiation, points-static-parquet, suitable-areas-parquet, area-clearsky-means-parquet.")

    out = []
    out.append("\\set ON_ERROR_STOP on\nSET client_min_messages = warning;\nBEGIN;\n")
    out.append(DDL)
    for target, text in COMMENTS.items():
        kind = "COLUMN" if target.count(".") == 2 else "TABLE"
        out.append(f"COMMENT ON {kind} {target} IS {sql_lit(text)};\n")
    out.append(f"\nDELETE FROM cim_solar.pv_run WHERE run_id = {run};\n")
    out.append(
        "INSERT INTO cim_solar.pv_run (run_id, title, method, rule, parameters, started_at, finished_at, tiles, "
        "buildings, suitable_areas) VALUES ("
        f"{run}, {sql_lit(args.title)}, {sql_lit(method)}, {sql_lit(json.dumps(rule))}::jsonb, "
        f"{sql_lit(json.dumps(parameters))}::jsonb, {sql_lit(min(starts).isoformat())}, "
        f"{sql_lit(done_times.max().isoformat())}, {len(tiles)}, {int(computed.sum())}, {len(g)});\n\n"
    )

    t = tiles.drop(columns="geometry").copy()
    t.insert(0, "run_id", args.run_id)
    t["geom"] = ewkb(t["geom"].to_numpy(), 4326)
    for c in ("suitable_areas", "dsm_cols", "dsm_rows", "citygml_roof_faces", "lod1_flat_roofs"):
        t[c] = t[c].astype("Int64")
    out.append(copy_block("cim_solar.pv_tile", t))

    a = pd.DataFrame({
        "run_id": args.run_id, "tile": g["tile"], "suitable_area_id": g["suitable_area_id"].astype(int),
        "building_id": g["building_id"], "roof_type": g["roof_type"],
        "effective_area_m2": g["effective_area_m2"].round(3), "area_inclined_m2": g["area_inclined_m2"].round(3),
        "slope_deg": g["slope_mean"].round(3), "aspect_grass_deg": g["aspect_mean"].round(3),
        "azimuth_deg": g["azimuth_deg"].round(3), "clearsky_kwh_m2_yr": g["clearsky_kwh_m2_yr"].round(3),
        "clearsky_kwh_yr": g["clearsky_kwh_yr"].round(3),
        "geom": ewkb(valid_multipolygons(g.geometry.to_crs(4326).to_numpy()), 4326),
        "geom_32632": ewkb(g.geometry.to_numpy(), EPSG),
    })
    out.append(copy_block("cim_solar.pv_area", a))

    m = month.copy()
    m.insert(0, "run_id", args.run_id)
    for c in ("clearsky_wh_m2_day", "clearsky_kwh_m2_month", "clearsky_kwh_month"):
        m[c] = m[c].round(4)
    out.append(copy_block("cim_solar.pv_area_month", m))

    bt = pd.DataFrame({
        "run_id": args.run_id, "building_id": b["building_id"], "gml_id": b["gml_id"], "in_citygml": b["in_citygml"],
        "tile": b["tile"], "tile_status": b["tile_status"], "pv_areas": b["pv_areas"],
        "pv_area_m2": b["pv_area_m2"].round(3), "pv_area_inclined_m2": b["pv_area_inclined_m2"].round(3),
        "pv_areas_ge4": b["pv_areas_ge4"], "pv_area_ge4_m2": b["pv_area_ge4_m2"].round(3),
        "pv_area_pitched_m2": b["pv_area_pitched_m2"].round(3), "pv_area_flat_m2": b["pv_area_flat_m2"].round(3),
        "mean_slope_deg": b["mean_slope_deg"].round(3), "mean_azimuth_deg": b["mean_azimuth_deg"].round(3),
        "clearsky_kwh_m2_yr": b["clearsky_kwh_m2_yr"].round(3),
        "clearsky_kwh_m2_yr_min": b["clearsky_kwh_m2_yr_min"].round(3),
        "clearsky_kwh_m2_yr_max": b["clearsky_kwh_m2_yr_max"].round(3),
        "clearsky_kwh_yr": b["clearsky_kwh_yr"].round(3), "footprint_area_m2": b["footprint_area_m2"].round(3),
        "pv_share_of_footprint": b["pv_share_of_footprint"].round(5),
        "footprint": ewkb(b["footprint"].to_numpy(), 4326), "pv_geom": ewkb(b["pv_geom"].to_numpy(), 4326),
    })
    out.append(copy_block("cim_solar.pv_building", bt))

    bm = month.groupby(["building_id", "month"], as_index=False)["clearsky_kwh_month"].sum()
    bm.insert(0, "run_id", args.run_id)
    bm["clearsky_kwh_month"] = bm["clearsky_kwh_month"].round(4)
    out.append(copy_block("cim_solar.pv_building_month", bm))

    out.append(MATCH_SQL.format(run=run))
    out.append("\nANALYZE cim_solar.pv_tile, cim_solar.pv_area, cim_solar.pv_area_month, cim_solar.pv_building, "
               "cim_solar.pv_building_month;\nCOMMIT;\n")

    with gzip.open(args.out, "wt", encoding="utf-8", compresslevel=6) as fh:
        for part in out:
            fh.write(part)

    print(f"{args.out}: run {args.run_id}")
    print(f"  tiles {len(tiles)} ({tiles['status'].value_counts().to_dict()})")
    print(f"  pv_area {len(a)}, pv_area_month {len(m)}, pv_building {len(bt)} "
          f"({int((bt['pv_areas'] > 0).sum())} with PV), pv_building_month {len(bm)}")
    print(f"  PV area {a['effective_area_m2'].sum() / 1e6:.3f} km2 horizontal, "
          f"{a['area_inclined_m2'].sum() / 1e6:.3f} km2 inclined; clear-sky "
          f"{a['clearsky_kwh_yr'].sum() / 1e6:.1f} GWh/yr")
    return 0


if __name__ == "__main__":
    sys.exit(main())
