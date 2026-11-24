#!/usr/bin/env python3
"""Roof surfaces and roof PV area per building from the project CityGML.

Streams the CityGML (e.g. torino_express_v2_urbem_wrw.gml, 6 GB, EPSG:32632) and keeps
only the LoD2 <bldg:RoofSurface> polygons of each <bldg:Building gml:id="b_<building_id>">.

Outputs (in --out-dir; all geometries are 2D, in --epsg, default EPSG:32632):
  roofs.parquet           one row per roof polygon (GeoParquet, horizontal projection):
                          building_id, gml_id, roof_id, area_3d_m2, area_2d_m2, tilt_deg,
                          azimuth_deg, z_min, z_max, plane_a/b/c (z = a*x + b*y + c).
                          Used by tools/run_city_tiles.py to rasterize the DSM.
  roof_pv_by_building.csv one row per building_id of --csv (all project buildings):
                          roof areas, PV-suitable areas (pitched and flat), and
                          pv_area_geometry = WKT of the building's PV-suitable faces.
  roof_pv.gpkg            the same results for GIS, three layers:
                          pv_area_by_building  one MultiPolygon per building with PV faces
                          pv_roof_faces        one polygon per PV-suitable roof face
                          buildings            every project footprint with its roof figures

PV-suitable faces follow the solar service's default suitable-areas rule:
  pitched  tilt 10-45 deg and facing 130-220 deg (clockwise from north, i.e. south +-45
           deg; the service's GRASS aspect range 230-320 deg converted with
           azimuth = (90 - aspect) % 360);
  flat     tilt < 10 deg, any orientation (panels on tilted racks), unless --no-flat.
Buildings of --csv without CityGML roofs (the non-residential stock) get their footprint
as one flat roof, as in the service's city run, unless --no-footprint-roofs.
No shading is considered here.

Areas: *_3d is the inclined roof surface, *_2d its horizontal projection. The service's
effective_area_m2 counts 1 m DSM cells, so it compares with *_2d.

Usage (webgis env; streaming, stays well under 1 GB of RAM):
  python tools/citygml_roof_pv.py \\
      --gml ../../env_info_modeler/core_logic/torino_express_v2_urbem_wrw.gml \\
      --csv ../../env_info_modeler/core_logic/buildings_with_addresses.csv \\
      --out-dir results/citygml_roofs
Pass --roofs results/citygml_roofs/roofs.parquet instead of --gml to rebuild the tables
from an earlier extraction without reading the CityGML again.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import sys
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from lxml import etree
from shapely import make_valid, wkt
from shapely.geometry import MultiPolygon, Polygon

NS_BLDG = "http://www.opengis.net/citygml/building/2.0"
NS_GML = "http://www.opengis.net/gml"
BUILDING = f"{{{NS_BLDG}}}Building"
ROOF = f"{{{NS_BLDG}}}RoofSurface"
POLYGON = f"{{{NS_GML}}}Polygon"
GML_ID = f"{{{NS_GML}}}id"
EXTERIOR_POS = f"{{{NS_GML}}}exterior/{{{NS_GML}}}LinearRing/{{{NS_GML}}}posList"
INTERIOR_POS = f"{{{NS_GML}}}interior/{{{NS_GML}}}LinearRing/{{{NS_GML}}}posList"
BUILDING_ID_RE = re.compile(r"^b_(\d+)$")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--gml", help="Project CityGML file.")
    src.add_argument("--roofs", help="roofs.parquet from an earlier run (skips reading the CityGML).")
    ap.add_argument("--csv", required=True,
                    help="buildings_with_addresses.csv (project buildings: building_id and footprint WKT).")
    ap.add_argument("--csv-crs", type=int, default=4326, help="CRS of the CSV footprints (default: %(default)s).")
    ap.add_argument("--out-dir", required=True, help="Output folder.")
    ap.add_argument("--epsg", type=int, default=32632, help="CRS of the CityGML coordinates (default: %(default)s).")
    ap.add_argument("--tilt-min", type=float, default=10.0, help="Min tilt of PV faces, deg (default: %(default)s).")
    ap.add_argument("--tilt-max", type=float, default=45.0, help="Max tilt of PV faces, deg (default: %(default)s).")
    ap.add_argument("--azimuth-min", type=float, default=130.0, help="Min facing azimuth, deg from north (default: %(default)s).")
    ap.add_argument("--azimuth-max", type=float, default=220.0, help="Max facing azimuth, deg from north (default: %(default)s).")
    ap.add_argument("--flat-max", type=float, default=10.0, help="Faces below this tilt count as flat roof (default: %(default)s).")
    ap.add_argument("--no-flat", action="store_true", help="Pitched faces only (flat roofs are not PV-suitable).")
    ap.add_argument("--no-footprint-roofs", action="store_true",
                    help="Do not add a flat footprint roof for buildings missing from the CityGML.")
    return ap.parse_args(argv)


def ring_coords(poslist: str | None) -> np.ndarray | None:
    if not poslist:
        return None
    vals = np.fromstring(poslist, sep=" ")
    if vals.size < 9 or vals.size % 3:
        return None
    return vals.reshape(-1, 3)


def newell_normal(pts: np.ndarray) -> np.ndarray:
    """Newell normal of a 3D ring; its length is twice the ring's area."""
    nxt = np.roll(pts, -1, axis=0)
    return np.array(
        [
            np.sum((pts[:, 1] - nxt[:, 1]) * (pts[:, 2] + nxt[:, 2])),
            np.sum((pts[:, 2] - nxt[:, 2]) * (pts[:, 0] + nxt[:, 0])),
            np.sum((pts[:, 0] - nxt[:, 0]) * (pts[:, 1] + nxt[:, 1])),
        ]
    )


def roof_face(polygon_el) -> dict | None:
    ext = ring_coords(polygon_el.findtext(EXTERIOR_POS))
    if ext is None:
        return None
    holes = [h for h in (ring_coords(el.text) for el in polygon_el.iterfind(INTERIOR_POS)) if h is not None]

    n = newell_normal(ext)
    length = float(np.linalg.norm(n))
    if length <= 1e-9:
        return None
    if n[2] < 0:  # orient the normal upwards
        n = -n
    area_3d = length / 2.0 - sum(float(np.linalg.norm(newell_normal(h))) / 2.0 for h in holes)

    horiz = math.hypot(n[0], n[1])
    tilt = math.degrees(math.atan2(horiz, n[2]))
    azimuth = math.degrees(math.atan2(n[0], n[1])) % 360.0 if horiz > 1e-9 else float("nan")

    geom = Polygon(ext[:, :2], [h[:, :2] for h in holes])
    if not geom.is_valid:
        geom = make_valid(geom)

    if n[2] > 1e-6:  # plane z = a*x + b*y + c through the ring centroid
        xc, yc, zc = ext[:-1].mean(axis=0) if len(ext) > 3 else ext.mean(axis=0)
        a, b = -n[0] / n[2], -n[1] / n[2]
        c = zc - a * xc - b * yc
    else:  # vertical face: no plane for the DSM
        a = b = c = float("nan")

    return {
        "roof_id": polygon_el.get(GML_ID),
        "area_3d_m2": area_3d,
        "area_2d_m2": float(geom.area),
        "tilt_deg": tilt,
        "azimuth_deg": azimuth,
        "z_min": float(ext[:, 2].min()),
        "z_max": float(ext[:, 2].max()),
        "plane_a": a,
        "plane_b": b,
        "plane_c": c,
        "geometry": geom,
    }


def extract_roofs(gml_path: str) -> tuple[list[dict], int, int]:
    rows: list[dict] = []
    n_buildings = 0
    n_bad_ids = 0
    t0 = time.time()
    for _, bldg in etree.iterparse(gml_path, events=("end",), tag=BUILDING, huge_tree=True):
        n_buildings += 1
        gml_id = bldg.get(GML_ID) or ""
        m = BUILDING_ID_RE.match(gml_id)
        if m is None:
            n_bad_ids += 1
        building_id = int(m.group(1)) if m else -1
        for roof in bldg.iter(ROOF):
            for poly in roof.iter(POLYGON):
                face = roof_face(poly)
                if face is not None:
                    face["building_id"] = building_id
                    face["gml_id"] = gml_id
                    rows.append(face)
        # free the parsed building and everything before it
        bldg.clear()
        parent = bldg.getparent()
        while bldg.getprevious() is not None:
            del parent[0]
        if parent is not None and parent.tag.endswith("cityObjectMember"):
            parent.clear()
        if n_buildings % 5000 == 0:
            print(f"  {n_buildings} buildings, {len(rows)} roof faces, {time.time() - t0:.0f} s", flush=True)
    return rows, n_buildings, n_bad_ids


def as_multipolygon(geom):
    """Polygonal parts of a geometry as one MultiPolygon (None when there are none)."""
    if geom is None or geom.is_empty:
        return None
    polys = []
    for part in shapely.get_parts(geom):
        if part.geom_type == "Polygon":
            polys.append(part)
        elif part.geom_type == "MultiPolygon":
            polys.extend(part.geoms)
    return MultiPolygon(polys) if polys else None


def load_roofs(args: argparse.Namespace) -> gpd.GeoDataFrame:
    if args.roofs:
        roofs = gpd.read_parquet(args.roofs)
        print(f"Read {len(roofs)} roof faces from {args.roofs}")
        return roofs

    print(f"Streaming {args.gml} ...", flush=True)
    t0 = time.time()
    rows, n_buildings, n_bad_ids = extract_roofs(args.gml)
    print(f"Read {n_buildings} buildings, {len(rows)} roof faces in {time.time() - t0:.0f} s")
    if n_bad_ids:
        print(f"  WARNING: {n_bad_ids} buildings without a b_<building_id> gml:id (building_id = -1)")

    roofs = gpd.GeoDataFrame(rows, geometry="geometry", crs=args.epsg)
    roofs = roofs[["building_id", "gml_id", "roof_id", "area_3d_m2", "area_2d_m2", "tilt_deg", "azimuth_deg",
                   "z_min", "z_max", "plane_a", "plane_b", "plane_c", "geometry"]]
    roofs_path = os.path.join(args.out_dir, "roofs.parquet")
    roofs.to_parquet(roofs_path, index=False)
    print(f"Wrote {roofs_path}")
    return roofs


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.makedirs(args.out_dir, exist_ok=True)
    roofs = load_roofs(args)
    roofs = roofs.assign(source="citygml")

    proj = pd.read_csv(args.csv, usecols=["building_id", "geometry"])
    proj["building_id"] = proj["building_id"].astype("int64")
    footprints = gpd.GeoSeries(proj["geometry"].map(wkt.loads), crs=args.csv_crs).to_crs(roofs.crs)
    footprints.index = proj["building_id"].to_numpy()

    if not args.no_footprint_roofs:
        missing = footprints[~footprints.index.isin(roofs["building_id"])]
        fp_roofs = gpd.GeoDataFrame(
            {
                "building_id": missing.index.to_numpy(),
                "gml_id": None,
                "roof_id": None,
                "area_3d_m2": missing.area.to_numpy(),
                "area_2d_m2": missing.area.to_numpy(),
                "tilt_deg": 0.0,
                "azimuth_deg": np.nan,
                "source": "footprint",
            },
            geometry=missing.to_numpy(),
            crs=roofs.crs,
        )
        roofs = pd.concat([roofs, fp_roofs], ignore_index=True)
        print(f"Added {len(fp_roofs)} flat footprint roofs for buildings without CityGML roofs")

    pitched = (
        roofs["tilt_deg"].between(args.tilt_min, args.tilt_max)
        & roofs["azimuth_deg"].between(args.azimuth_min, args.azimuth_max)
    )
    flat = (roofs["tilt_deg"] < args.flat_max) & ~pitched & (not args.no_flat)
    pv = pitched | flat
    roofs["roof_type"] = np.where(pitched, "pitched", np.where(flat, "flat", None))
    agg = pd.DataFrame(
        {
            "building_id": roofs["building_id"],
            "roof_faces": 1,
            "roof_area_3d_m2": roofs["area_3d_m2"],
            "roof_area_2d_m2": roofs["area_2d_m2"],
            "pv_faces": pv.astype(int),
            "pv_area_3d_m2": roofs["area_3d_m2"].where(pv, 0.0),
            "pv_area_2d_m2": roofs["area_2d_m2"].where(pv, 0.0),
            "pv_area_pitched_3d_m2": roofs["area_3d_m2"].where(pitched, 0.0),
            "pv_area_flat_m2": roofs["area_3d_m2"].where(flat, 0.0),
            "pv_tilt_x_area": (roofs["tilt_deg"] * roofs["area_3d_m2"]).where(pitched, 0.0),
        }
    ).groupby("building_id").sum()
    agg["pv_pitched_mean_tilt_deg"] = (
        agg.pop("pv_tilt_x_area") / agg["pv_area_pitched_3d_m2"]
    ).where(agg["pv_area_pitched_3d_m2"] > 0)

    # PV-suitable faces, and their union per building (the building's PV area as one MultiPolygon)
    pv_faces = roofs.loc[pv, ["building_id", "gml_id", "roof_id", "source", "roof_type", "area_3d_m2", "area_2d_m2",
                              "tilt_deg", "azimuth_deg", "geometry"]].copy()
    pv_faces["geometry"] = pv_faces.geometry.map(as_multipolygon)
    pv_faces = pv_faces[pv_faces.geometry.notna()]
    for col in ("area_3d_m2", "area_2d_m2"):
        pv_faces[col] = pv_faces[col].round(2)
    for col in ("tilt_deg", "azimuth_deg"):
        pv_faces[col] = pv_faces[col].round(1)
    pv_union = pv_faces[["building_id", "geometry"]].dissolve(by="building_id").geometry.map(as_multipolygon)

    in_gml = set(roofs.loc[roofs["source"] == "citygml", "building_id"])
    table = proj[["building_id"]].merge(agg, left_on="building_id", right_index=True, how="left")
    table.insert(1, "gml_id", "b_" + table["building_id"].astype(str))
    table.insert(2, "in_citygml", table["building_id"].isin(in_gml))
    count_cols = ["roof_faces", "pv_faces"]
    area_cols = ["roof_area_3d_m2", "roof_area_2d_m2", "pv_area_3d_m2", "pv_area_2d_m2", "pv_area_pitched_3d_m2",
                 "pv_area_flat_m2"]
    table[count_cols] = table[count_cols].fillna(0).astype(int)
    table[area_cols] = table[area_cols].fillna(0.0).round(2)
    table["pv_pitched_mean_tilt_deg"] = table["pv_pitched_mean_tilt_deg"].round(1)
    table = table.sort_values("building_id").reset_index(drop=True)
    pv_geom = table["building_id"].map(pv_union).astype(object)
    pv_geom = pv_geom.where(pv_geom.notna(), None)
    table["pv_area_geometry"] = shapely.to_wkt(pv_geom.to_numpy(), rounding_precision=3)

    out_csv = os.path.join(args.out_dir, "roof_pv_by_building.csv")
    table.to_csv(out_csv, index=False)

    # GeoPackage for GIS
    stats = table.drop(columns="pv_area_geometry")
    has_pv = pv_geom.notna().to_numpy()
    pv_by_building = gpd.GeoDataFrame(stats[has_pv], geometry=pv_geom[has_pv].to_numpy(), crs=roofs.crs)
    buildings = gpd.GeoDataFrame(stats, geometry=footprints.loc[stats["building_id"]].to_numpy(), crs=roofs.crs)
    out_gpkg = os.path.join(args.out_dir, "roof_pv.gpkg")
    if os.path.exists(out_gpkg):
        os.remove(out_gpkg)
    pv_by_building.to_file(out_gpkg, layer="pv_area_by_building", driver="GPKG")
    pv_faces.to_file(out_gpkg, layer="pv_roof_faces", driver="GPKG")
    buildings.to_file(out_gpkg, layer="buildings", driver="GPKG")

    not_in_gml = int((~table["in_citygml"]).sum())
    extra = sorted(set(agg.index) - set(table["building_id"]))
    print(f"Wrote {out_csv}: {len(table)} buildings")
    print(f"Wrote {out_gpkg}: pv_area_by_building {len(pv_by_building)}, pv_roof_faces {len(pv_faces)}, "
          f"buildings {len(buildings)}")
    print(f"  with PV-suitable faces: {int((table['pv_faces'] > 0).sum())}")
    print(f"  PV-suitable roof area: {table['pv_area_3d_m2'].sum() / 1e6:.3f} km2 inclined, "
          f"{table['pv_area_2d_m2'].sum() / 1e6:.3f} km2 projected")
    print(f"    pitched (south +-45 deg): {table['pv_area_pitched_3d_m2'].sum() / 1e6:.3f} km2 inclined")
    print(f"    flat (tilt < {args.flat_max:g} deg): {table['pv_area_flat_m2'].sum() / 1e6:.3f} km2")
    if not_in_gml:
        how = "areas 0" if args.no_footprint_roofs else "footprint counted as a flat roof"
        print(f"  {not_in_gml} CSV buildings have no roof in the CityGML ({how})")
    if extra:
        print(f"  {len(extra)} CityGML building_ids are not in the CSV, e.g. {extra[:5]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
