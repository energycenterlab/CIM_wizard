#!/usr/bin/env python3
"""Export project building footprints as an upload file for the solar API.

Source: the project building table env_info_modeler/core_logic/buildings_with_addresses.csv
(one row per building: WKT footprint in lon/lat, integer `building_id`,
`altezza_edificio`, `qt_suolo`, `qt_gronda`). The same buildings are in the project
CityGML (torino_express_v2_urbem_wrw.gml) as <bldg:Building gml:id="b_<building_id>">.

Writes a single-layer GeoPackage accepted by both DSM entry endpoints:

  * /solar/upload-real-dsm           -> buildings_file_input
  * /solar/upload-and-synthetic-dsm  -> buildings_input (height_source_col=height)

Output layer `buildings`:
  bid        the project building_id, unchanged. Pass
             building_id_column_in_footprints=bid to /solar/suitable-areas-parquet;
             every result then carries it as `building_id`.
  gml_id     "b_<building_id>", the CityGML / 3DCityDB object id.
  height     altezza_edificio, metres above ground (synthetic DSM mode).
  ground_z   qt_suolo, ground elevation (m a.s.l.).
  eaves_z    qt_gronda, eaves elevation (m a.s.l.).
  geometry   MultiPolygon reprojected to --epsg (default 32632, the GML's CRS).

The ID column is `bid` rather than `building_id` because the suitable-areas stage
drops and recreates a column named `building_id`.

Select the district with one of --bbox, --aoi or --building-ids (or --all for the
whole city, which is far too large for one pipeline run). Buildings whose footprint
intersects the selection are exported.

Usage (needs geopandas, e.g. the `webgis` conda env):

  python tools/export_project_footprints.py \\
      --csv ../../env_info_modeler/core_logic/buildings_with_addresses.csv \\
      --bbox 7.680,45.050,7.690,45.056 -o san_salvario.gpkg

It also prints the footprint extent plus a buffer, to clip the DSM before upload.
"""

from __future__ import annotations

import argparse
import math
import os
import sys

import geopandas as gpd
import pandas as pd
from shapely import make_valid, wkt
from shapely.geometry import MultiPolygon, Polygon, box

CSV_COLUMNS = {
    "building_id": "bid",
    "altezza_edificio": "height",
    "qt_suolo": "ground_z",
    "qt_gronda": "eaves_z",
}


def to_multipolygon(geom) -> MultiPolygon:
    """Repair a footprint and keep only its polygon parts, as a MultiPolygon."""
    geom = make_valid(geom)
    if isinstance(geom, MultiPolygon):
        return geom
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    parts: list[Polygon] = []
    for part in getattr(geom, "geoms", []):
        if isinstance(part, Polygon):
            parts.append(part)
        elif isinstance(part, MultiPolygon):
            parts.extend(part.geoms)
    return MultiPolygon(parts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        description="Export project building footprints as a GeoPackage for the solar API.",
    )
    ap.add_argument("--csv", required=True, help="Path to buildings_with_addresses.csv.")
    ap.add_argument(
        "--csv-crs", type=int, default=4326, help="EPSG of the CSV geometry column (default: %(default)s)."
    )
    sel = ap.add_mutually_exclusive_group(required=True)
    sel.add_argument("--bbox", help="minx,miny,maxx,maxy of the district, in --bbox-crs.")
    sel.add_argument("--aoi", help="Vector file (GeoPackage, GeoJSON, Shapefile) with the district polygon(s).")
    sel.add_argument(
        "--building-ids",
        help="Comma-separated building_ids, or @file with one building_id per line.",
    )
    sel.add_argument("--all", action="store_true", help="Export every building (whole city).")
    ap.add_argument(
        "--bbox-crs", type=int, default=4326, help="EPSG of --bbox (default: %(default)s, lon/lat)."
    )
    ap.add_argument(
        "--epsg",
        type=int,
        default=32632,
        help="Projected EPSG of the output; must match the DSM (default: %(default)s, UTM 32N).",
    )
    ap.add_argument("-o", "--output", required=True, help="Output GeoPackage path (layer `buildings`).")
    ap.add_argument(
        "--buffer-m",
        type=float,
        default=500.0,
        help="Buffer added to the footprint extent in the printed DSM clip box "
        "(default: %(default)s m; keep it >= the horizon maxdistance_m you plan to use).",
    )
    args = ap.parse_args(argv)
    if not args.output.lower().endswith(".gpkg"):
        ap.error("--output must end with .gpkg")
    if args.bbox:
        try:
            vals = [float(v) for v in args.bbox.split(",")]
        except ValueError:
            ap.error(f"--bbox must be four numbers: {args.bbox!r}")
        if len(vals) != 4 or vals[0] >= vals[2] or vals[1] >= vals[3]:
            ap.error("--bbox must be minx,miny,maxx,maxy with min < max")
        args.bbox = vals
    return args


def read_buildings(path: str, csv_crs: int) -> gpd.GeoDataFrame:
    df = pd.read_csv(path, usecols=["geometry", *CSV_COLUMNS], dtype={"building_id": "Int64"})
    if df["building_id"].isna().any():
        raise SystemExit(f"{int(df['building_id'].isna().sum())} rows without building_id in {path}")
    dup = df["building_id"][df["building_id"].duplicated()]
    if len(dup):
        raise SystemExit(f"duplicate building_id values in {path}, e.g. {dup.head(5).tolist()}")
    for col in ("altezza_edificio", "qt_suolo", "qt_gronda"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    geom = df.pop("geometry").map(wkt.loads)
    gdf = gpd.GeoDataFrame(df.rename(columns=CSV_COLUMNS), geometry=geom, crs=csv_crs)
    gdf["bid"] = gdf["bid"].astype("int64")
    return gdf


def select(gdf: gpd.GeoDataFrame, args: argparse.Namespace) -> gpd.GeoDataFrame:
    if args.all:
        return gdf
    if args.building_ids:
        raw = args.building_ids
        if raw.startswith("@"):
            with open(raw[1:], encoding="utf-8") as fh:
                raw = ",".join(line.strip() for line in fh if line.strip())
        wanted = {int(v) for v in raw.split(",") if v.strip()}
        out = gdf[gdf["bid"].isin(wanted)]
        missing = wanted - set(out["bid"])
        if missing:
            print(f"  {len(missing)} requested building_ids not in the CSV, e.g. {sorted(missing)[:5]}")
        return out
    if args.bbox:
        area = gpd.GeoSeries([box(*args.bbox)], crs=args.bbox_crs).to_crs(gdf.crs)
    else:
        aoi = gpd.read_file(args.aoi)
        if aoi.crs is None:
            raise SystemExit(f"--aoi file has no CRS: {args.aoi}")
        area = gpd.GeoSeries([aoi.to_crs(gdf.crs).union_all()], crs=gdf.crs)
    idx = gdf.sindex.query(area.iloc[0], predicate="intersects")
    return gdf.iloc[sorted(idx)]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    gdf = read_buildings(args.csv, args.csv_crs)
    print(f"Read {len(gdf)} buildings from {args.csv}")

    gdf = select(gdf, args).copy()
    if gdf.empty:
        print("No buildings in the selection.", file=sys.stderr)
        return 1

    gdf = gdf.to_crs(epsg=args.epsg)
    gdf["geometry"] = gdf.geometry.map(to_multipolygon)
    n_empty = int(gdf.geometry.is_empty.sum())
    gdf = gdf[~gdf.geometry.is_empty]

    gdf["gml_id"] = "b_" + gdf["bid"].astype(str)
    gdf = gdf[["bid", "gml_id", "height", "ground_z", "eaves_z", "geometry"]].sort_values("bid")

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    if os.path.exists(args.output):
        os.remove(args.output)  # one layer per file: never append to an old GeoPackage
    gdf.to_file(args.output, layer="buildings", driver="GPKG")

    bad_height = int((gdf["height"].isna() | (gdf["height"] <= 0)).sum())
    counts = gdf["height"].dropna().round(2).value_counts()
    minx, miny, maxx, maxy = gdf.total_bounds
    b = args.buffer_m
    clip = (math.floor(minx - b), math.floor(miny - b), math.ceil(maxx + b), math.ceil(maxy + b))

    print(f"Wrote {len(gdf)} footprints to {args.output} (layer 'buildings', EPSG:{args.epsg})")
    print(f"  bid = project building_id, {int(gdf['bid'].min())}..{int(gdf['bid'].max())}")
    if n_empty:
        print(f"  dropped {n_empty} footprints with empty geometry after make_valid")
    if bad_height:
        print(f"  {bad_height} footprints have no height or height <= 0; the synthetic DSM mode drops them")
    if len(counts) and counts.iloc[0] >= max(10, 0.2 * len(gdf)):
        print(
            f"  WARNING: {int(counts.iloc[0])} of {len(gdf)} footprints have height {counts.index[0]:g} m, "
            "probably a fallback value; a synthetic DSM from these heights will be unrealistic."
        )
    print(
        f"Footprint extent: {minx:.1f} {miny:.1f} {maxx:.1f} {maxy:.1f} "
        f"({(maxx - minx) / 1000:.2f} x {(maxy - miny) / 1000:.2f} km)"
    )
    print(f"DSM clip box with {b:g} m buffer (EPSG:{args.epsg}): {clip[0]} {clip[1]} {clip[2]} {clip[3]}")
    print(
        f"  gdalwarp -t_srs EPSG:{args.epsg} -te {clip[0]} {clip[1]} {clip[2]} {clip[3]} "
        "-r bilinear -co COMPRESS=DEFLATE <your_dsm.tif> dsm_clip.tif"
    )
    name = os.path.basename(args.output)
    print("Upload examples:")
    print(f"  real DSM:      -F dsm_file_input=@dsm_clip.tif -F buildings_file_input=@{name} -F epsg={args.epsg}")
    print(
        f"  synthetic DSM: -F buildings_input=@{name} -F height_source_col=height "
        f"-F epsg={args.epsg} -F res_m=1 -F step_m=1"
    )
    print("  then /solar/suitable-areas-parquet with -F building_id_column_in_footprints=bid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
