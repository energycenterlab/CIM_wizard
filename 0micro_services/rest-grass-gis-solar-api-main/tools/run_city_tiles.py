#!/usr/bin/env python3
"""Run the solar service over the whole city, tile by tile, and collect PV areas per building.

Runs next to the deployment, in a one-off container of the backend image (it needs the
Compose network, the shared ./data folder and the Docker socket); see docs/city_tiles.md.

Per tile (square of --tile-size metres; each building belongs to the tile holding its
footprint centroid, so every building is processed exactly once):
  1. footprints.gpkg  the tile's buildings from buildings_with_addresses.csv
                      (bid = project building_id).
  2. dsm.tif          1 m DSM over the footprints + --buffer metres (neighbours shade the
                      tile): CityGML LoD2 roof planes from roofs.parquet
                      (tools/citygml_roof_pv.py), flat roofs at qt_suolo + altezza_edificio
                      for buildings without CityGML roofs, ground interpolated from qt_suolo.
  3. service steps    login -> upload-real-dsm -> dsm-smooth-and-slope-aspect -> horizon
                      -> solar-radiation -> points-static-parquet -> suitable-areas-parquet
                      (building_id_column_in_footprints=bid; pitched faces facing south +-45
                      deg and, unless --no-flat-roofs, flat roofs) -> area-clearsky-means-parquet
  4. results          tiles/<tile>/suitable_areas.parquet (areas with geometry) and
                      tiles/<tile>/areas.parquet (per area: building_id, roof_type, area,
                      slope, azimuth, clear-sky irradiation per representative day and per year).
  5. cleanup          the session's GRASS mapset and intermediate files are deleted, so
                      disk use stays at one tile's worth.

State is kept on disk (tiles/<tile>/DONE or FAILED), so a stopped run resumes where it
left off. `merge` combines all finished tiles into pv_by_building.csv / .gpkg.

  python run_city_tiles.py run   --csv ... --roofs ... --credentials ... --out ...
  python run_city_tiles.py merge --out ...
"""

from __future__ import annotations

import argparse
import calendar
import glob
import json
import math
import os
import re
import shutil
import sys
import time
import traceback
from datetime import datetime, timezone

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from osgeo import gdal, ogr, osr
from scipy.interpolate import griddata
import shapely
from shapely.geometry import MultiPolygon, box

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from export_project_footprints import read_buildings, to_multipolygon  # noqa: E402

gdal.UseExceptions()
ogr.UseExceptions()

DATA_ROOT = "/app/data/actinia-data"
USERDATA = f"{DATA_ROOT}/userdata"
REPRESENTATIVE_DAYS = {17: 1, 47: 2, 75: 3, 105: 4, 135: 5, 162: 6, 198: 7, 228: 8, 258: 9, 288: 10, 318: 11, 344: 12}
TIMESTEP_HOURS = 0.25  # r.sun runs every 15 minutes


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def append_state(out: str, **event) -> None:
    event["utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(os.path.join(out, "state.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")


def read_credentials(path: str) -> tuple[str, str]:
    values = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            key, sep, val = line.strip().partition("=")
            if sep and not key.startswith("#"):
                values[key] = val
    return values["username"], values["password"]


def free_gb(path: str) -> float:
    return shutil.disk_usage(path).free / 1e9


def give_to_out_owner(out: str, *paths: str) -> None:
    """The container runs as root; hand results to the owner of the --out folder."""
    st = os.stat(out)

    def _chown(p: str) -> None:
        try:
            os.chown(p, st.st_uid, st.st_gid)
        except OSError:
            pass

    for path in paths:
        if os.path.isdir(path):
            _chown(path)
            for root, dirs, files in os.walk(path):
                for name in dirs + files:
                    _chown(os.path.join(root, name))
        elif os.path.exists(path):
            _chown(path)


# ---------------------------------------------------------------------------
# tiles and inputs
# ---------------------------------------------------------------------------

def load_buildings(csv_path: str, epsg: int) -> gpd.GeoDataFrame:
    gdf = read_buildings(csv_path, 4326).to_crs(epsg=epsg)
    gdf["geometry"] = gdf.geometry.map(to_multipolygon)
    gdf = gdf[~gdf.geometry.is_empty].copy()
    gdf["gml_id"] = "b_" + gdf["bid"].astype(str)
    cent = gdf.geometry.centroid
    gdf["cx"], gdf["cy"] = cent.x, cent.y
    return gdf


def assign_tiles(gdf: gpd.GeoDataFrame, tile_size: float) -> pd.Series:
    x0 = math.floor(gdf["cx"].min() / tile_size) * tile_size
    y0 = math.floor(gdf["cy"].min() / tile_size) * tile_size
    ix = ((gdf["cx"] - x0) // tile_size).astype(int)
    iy = ((gdf["cy"] - y0) // tile_size).astype(int)
    return "x" + ix.map("{:03d}".format) + "_y" + iy.map("{:03d}".format)


def tile_order(gdf: gpd.GeoDataFrame, first_center: tuple[float, float] | None) -> list[str]:
    centers = gdf.groupby("tile")[["cx", "cy"]].mean()
    if first_center is None:
        first_center = (gdf["cx"].median(), gdf["cy"].median())
    dist = np.hypot(centers["cx"] - first_center[0], centers["cy"] - first_center[1])
    return list(dist.sort_values().index)


# ---------------------------------------------------------------------------
# DSM
# ---------------------------------------------------------------------------

def _write_geotiff(path: str, arr: np.ndarray, minx: float, maxy: float, res: float, epsg: int) -> None:
    rows, cols = arr.shape
    ds = gdal.GetDriverByName("GTiff").Create(
        path, cols, rows, 1, gdal.GDT_Float32, options=["COMPRESS=DEFLATE", "TILED=YES", "PREDICTOR=3"]
    )
    ds.SetGeoTransform((minx, res, 0.0, maxy, 0.0, -res))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetProjection(srs.ExportToWkt())
    band = ds.GetRasterBand(1)
    band.WriteRaster(0, 0, cols, rows, arr.astype(np.float32).tobytes())
    band.FlushCache()
    ds = None


def _rasterize_index(geoms, minx: float, maxy: float, cols: int, rows: int, res: float, epsg: int) -> np.ndarray:
    """Burn 1-based feature indices; later features overwrite earlier ones."""
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    vds = ogr.GetDriverByName("Memory").CreateDataSource("")
    lyr = vds.CreateLayer("faces", srs, ogr.wkbUnknown)
    lyr.CreateField(ogr.FieldDefn("idx", ogr.OFTInteger))
    for i, geom in enumerate(geoms, start=1):
        feat = ogr.Feature(lyr.GetLayerDefn())
        feat.SetField("idx", i)
        feat.SetGeometry(ogr.CreateGeometryFromWkb(geom.wkb))
        lyr.CreateFeature(feat)
    rds = gdal.GetDriverByName("MEM").Create("", cols, rows, 1, gdal.GDT_Int32)
    rds.SetGeoTransform((minx, res, 0.0, maxy, 0.0, -res))
    rds.SetProjection(srs.ExportToWkt())
    gdal.RasterizeLayer(rds, [1], lyr, options=["ATTRIBUTE=idx"])
    raw = rds.GetRasterBand(1).ReadRaster(0, 0, cols, rows, buf_type=gdal.GDT_Int32)
    return np.frombuffer(raw, dtype=np.int32).reshape(rows, cols)


def build_dsm(
    path: str,
    extent: tuple[float, float, float, float],
    roofs: gpd.GeoDataFrame,
    buildings: gpd.GeoDataFrame,
    res: float,
    epsg: int,
) -> dict:
    minx, miny, maxx, maxy = extent
    cols, rows = int(round((maxx - minx) / res)), int(round((maxy - miny) / res))
    xs = minx + (np.arange(cols) + 0.5) * res
    ys = maxy - (np.arange(rows) + 0.5) * res
    gx, gy = np.meshgrid(xs, ys)

    # ground: qt_suolo of nearby buildings, linear between them, nearest outside
    area = box(minx - 500, miny - 500, maxx + 500, maxy + 500)
    near = buildings.iloc[buildings.sindex.query(area, predicate="intersects")]
    pts = near[near["ground_z"].notna()]
    if len(pts) >= 3:
        xy = np.column_stack([pts["cx"], pts["cy"]])
        ground = griddata(xy, pts["ground_z"].to_numpy(), (gx, gy), method="linear")
        missing = np.isnan(ground)
        if missing.any():
            ground[missing] = griddata(xy, pts["ground_z"].to_numpy(), (gx[missing], gy[missing]), method="nearest")
    else:
        ground = np.full((rows, cols), float(buildings["ground_z"].median()))

    # roof faces: CityGML planes, plus flat LoD1 roofs for buildings without CityGML roofs
    ext_box = box(minx, miny, maxx, maxy)
    faces = roofs.iloc[roofs.sindex.query(ext_box, predicate="intersects")]
    faces = faces[faces["plane_c"].notna()][["building_id", "geometry", "plane_a", "plane_b", "plane_c", "z_max"]]
    inside = buildings.iloc[buildings.sindex.query(ext_box, predicate="intersects")]
    lod1 = inside[~inside["bid"].isin(set(roofs["building_id"])) & inside["ground_z"].notna() & (inside["height"] > 0)]
    flat = gpd.GeoDataFrame(
        {
            "building_id": lod1["bid"].to_numpy(),
            "geometry": lod1.geometry.to_numpy(),
            "plane_a": 0.0,
            "plane_b": 0.0,
            "plane_c": (lod1["ground_z"] + lod1["height"]).to_numpy(),
        },
        crs=roofs.crs,
    )
    flat["z_max"] = flat["plane_c"]
    allf = pd.concat([faces, flat], ignore_index=True).sort_values("z_max", kind="stable")  # higher faces win

    dsm = ground
    if len(allf):
        idx = _rasterize_index(allf.geometry.to_numpy(), minx, maxy, cols, rows, res, epsg)
        a = np.concatenate([[0.0], allf["plane_a"].to_numpy()])
        b = np.concatenate([[0.0], allf["plane_b"].to_numpy()])
        c = np.concatenate([[np.nan], allf["plane_c"].to_numpy()])
        roof_z = a[idx] * gx + b[idx] * gy + c[idx]
        dsm = np.where(idx > 0, roof_z, ground)
    _write_geotiff(path, dsm, minx, maxy, res, epsg)
    return {"cols": cols, "rows": rows, "citygml_faces": int(len(faces)), "lod1_buildings": int(len(flat))}


# ---------------------------------------------------------------------------
# service calls
# ---------------------------------------------------------------------------

class Service:
    def __init__(self, api: str, username: str, password: str):
        self.api = api.rstrip("/")
        self.username = username
        self.password = password
        self.token: str | None = None

    def login(self) -> None:
        r = requests.post(f"{self.api}/auth/login", data={"username": self.username, "password": self.password}, timeout=120)
        r.raise_for_status()
        self.token = r.json()["access_token"]

    def post(self, step: str, path: str, *, data=None, files=None, params=None) -> dict:
        t0 = time.time()
        r = requests.post(
            f"{self.api}{path}",
            headers={"Authorization": f"Bearer {self.token}"},
            data=data,
            files=files,
            params=params,
            timeout=None,
        )
        dt = time.time() - t0
        if r.status_code >= 300:
            raise RuntimeError(f"{step}: HTTP {r.status_code} after {dt:.0f} s: {r.text[:2000]}")
        log(f"    {step}: HTTP {r.status_code} in {dt:.0f} s")
        return r.json()


# ---------------------------------------------------------------------------
# results and cleanup
# ---------------------------------------------------------------------------

def summarize_areas(suitable_path: str, means_dir: str, out_path: str) -> int:
    areas = gpd.read_parquet(suitable_path)
    rows = []
    for part in glob.glob(os.path.join(means_dir, "suitable_area_id*", "*.parquet")):
        df = pd.read_parquet(part)
        if df.empty:
            continue
        doy = df["timestamp_clear"].astype(str).str.split("_", n=1).str[0].astype(int)
        irr = df["beam_clear_area_mean"].fillna(0.0) + df["diff_clear_area_mean"].fillna(0.0)
        daily = (irr * TIMESTEP_HOURS).groupby(doy).sum()  # Wh/m2/day for each representative day
        row = {"suitable_area_id": int(df["suitable_area_id"].iloc[0])}
        annual = 0.0
        for d, month in REPRESENTATIVE_DAYS.items():
            wh = float(daily.get(d, np.nan))
            row[f"clearsky_wh_m2_day_m{month:02d}"] = round(wh, 1)
            annual += wh * calendar.monthrange(2026, month)[1]
        row["clearsky_kwh_m2_yr"] = round(annual / 1000.0, 1)
        rows.append(row)
    irr_df = pd.DataFrame(rows)
    out = pd.DataFrame(areas.drop(columns="geometry"))
    out["azimuth_deg"] = ((90.0 - out["aspect_mean"]) % 360.0).round(1)  # GRASS aspect -> from north
    if not irr_df.empty:
        out = out.merge(irr_df, on="suitable_area_id", how="left")
    out.to_parquet(out_path, index=False)
    return len(out)


def cleanup_session(location: str, mapset: str) -> list[str]:
    if not re.fullmatch(r"session_\d+", mapset) or not re.fullmatch(r"[A-Za-z0-9_]+", location):
        raise ValueError(f"refusing to clean unexpected location/mapset {location!r}/{mapset!r}")
    candidates = []
    for root in (USERDATA, f"{DATA_ROOT}/grassdb", f"{DATA_ROOT}/workspace/temp_db"):
        for path in glob.glob(f"{root}/*/{location}/{mapset}") + glob.glob(f"{root}/{location}/{mapset}"):
            if os.path.isdir(os.path.join(os.path.dirname(path), "PERMANENT")):  # a GRASS mapset
                candidates.append(path)
    for artifact in ("points_clearsky", "area_clearsky_means", "suitable_areas", "uploads"):
        candidates.append(f"{USERDATA}/{artifact}/{location}/{mapset}")
    candidates += [
        f"{DATA_ROOT}/workspace/tmp/{mapset}",
        f"{DATA_ROOT}/workspace/tmp/{location}/{mapset}",
        f"{DATA_ROOT}/workspace/tmp/superadmin/{mapset}",
    ]
    removed = []
    for path in candidates:
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            removed.append(path)
    return removed


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

def run_tile(tile: str, tdir: str, args, buildings, roofs, service: Service) -> dict:
    fp = buildings[buildings["tile"] == tile]
    fp_path = os.path.join(tdir, "footprints.gpkg")
    if os.path.exists(fp_path):
        os.remove(fp_path)
    fp[["bid", "gml_id", "height", "ground_z", "eaves_z", "geometry"]].to_file(fp_path, layer="buildings", driver="GPKG")

    minx, miny, maxx, maxy = fp.total_bounds
    b, r = args.buffer, args.res
    extent = (
        math.floor((minx - b) / r) * r,
        math.floor((miny - b) / r) * r,
        math.ceil((maxx + b) / r) * r,
        math.ceil((maxy + b) / r) * r,
    )
    dsm_path = os.path.join(tdir, "dsm.tif")
    dsm_info = build_dsm(dsm_path, extent, roofs, buildings, r, args.epsg)
    log(f"  {tile}: {len(fp)} buildings, DSM {dsm_info['cols']}x{dsm_info['rows']} "
        f"({dsm_info['citygml_faces']} CityGML roof faces, {dsm_info['lod1_buildings']} flat LoD1 roofs)")

    session = {}
    try:
        service.login()
        with open(dsm_path, "rb") as dsm_f, open(fp_path, "rb") as fp_f:
            up = service.post(
                "upload-real-dsm",
                "/solar/upload-real-dsm",
                files={"dsm_file_input": ("dsm.tif", dsm_f), "buildings_file_input": (f"{tile}.gpkg", fp_f)},
                data={"epsg": str(args.epsg)},
            )
        session = {"location": up["location"], "mapset": up["mapset"], "session_id": up.get("session_id")}
        with open(os.path.join(tdir, "session.json"), "w", encoding="utf-8") as fh:
            json.dump(session, fh)

        service.post("smooth", "/solar/dsm-smooth-and-slope-aspect", data={"smoothing": args.smoothing})
        service.post(
            "horizon", "/solar/horizon",
            data={"step": args.horizon_step, "maxdistance_m": args.buffer, "distance": 0.5, "nprocs": args.horizon_nprocs},
        )
        service.post(
            "solar-radiation", "/solar/solar-radiation",
            data={"horizon_step": args.horizon_step, "albedo_value": args.albedo, "nprocs": args.rsun_nprocs,
                  "linke_values_str": args.linke},
        )
        service.post("points-static", "/solar/points-static-parquet", params={"nprocs": args.points_nprocs})
        suit = service.post(
            "suitable-areas", "/solar/suitable-areas-parquet",
            data={"building_id_column_in_footprints": "bid", "slope_min": args.slope_min, "slope_max": args.slope_max,
                  "aspect_min": args.aspect_min, "aspect_max": args.aspect_max,
                  "include_flat_roofs": "false" if args.no_flat_roofs else "true",
                  "flat_slope_max": args.flat_slope_max},
        )
        means = service.post("area-clearsky-means", "/solar/area-clearsky-means-parquet")

        loc, ms = session["location"], session["mapset"]
        suitable_src = f"{USERDATA}/suitable_areas/{loc}/{ms}/suitable_areas.parquet"
        shutil.copyfile(suitable_src, os.path.join(tdir, "suitable_areas.parquet"))
        n_areas = summarize_areas(
            suitable_src, f"{USERDATA}/area_clearsky_means/{loc}/{ms}", os.path.join(tdir, "areas.parquet")
        )
        return {
            "buildings": int(len(fp)),
            "suitable_areas": int(suit.get("suitable_areas_count") or n_areas),
            "roof_type_counts": suit.get("roof_type_counts") or {},
            "finalized_areas": means.get("finalized_areas"),
            **session,
            **dsm_info,
        }
    finally:
        if session:
            removed = cleanup_session(session["location"], session["mapset"])
            log(f"  {tile}: cleaned {len(removed)} folders of {session['mapset']}")
        if not args.keep_dsm and os.path.exists(dsm_path):
            os.remove(dsm_path)


def cmd_run(args) -> int:
    os.makedirs(os.path.join(args.out, "tiles"), exist_ok=True)
    username, password = read_credentials(args.credentials)
    service = Service(args.api, username, password)

    log("loading buildings and roofs")
    buildings = load_buildings(args.csv, args.epsg)
    buildings["tile"] = assign_tiles(buildings, args.tile_size)
    roofs = gpd.read_parquet(args.roofs)
    first = tuple(float(v) for v in args.first_center.split(",")) if args.first_center else None
    order = tile_order(buildings, first)
    counts = buildings.groupby("tile").size()
    pd.DataFrame({"tile": order, "buildings": [int(counts[t]) for t in order]}).to_csv(
        os.path.join(args.out, "tiles.csv"), index=False
    )
    if args.only_tile:
        order = [t for t in order if t in set(args.only_tile.split(","))]
    log(f"{len(buildings)} buildings in {len(counts)} tiles of {args.tile_size:g} m; running {len(order)} tiles")

    done_now = 0
    for tile in order:
        tdir = os.path.join(args.out, "tiles", tile)
        if os.path.exists(os.path.join(tdir, "DONE")):
            continue
        if os.path.exists(os.path.join(tdir, "FAILED")) and not args.retry_failed:
            continue
        if args.max_tiles and done_now >= args.max_tiles:
            break
        if os.path.exists(os.path.join(args.out, "STOP")):
            log("STOP file found, stopping before the next tile")
            break
        while free_gb(DATA_ROOT) < args.min_free_gb:
            log(f"only {free_gb(DATA_ROOT):.1f} GB free (< {args.min_free_gb:g}); waiting 30 min")
            time.sleep(1800)

        os.makedirs(tdir, exist_ok=True)
        for marker in ("FAILED",):
            if os.path.exists(os.path.join(tdir, marker)):
                os.remove(os.path.join(tdir, marker))
        log(f"tile {tile} ({int(counts[tile])} buildings), {free_gb(DATA_ROOT):.1f} GB free")
        t0 = time.time()
        try:
            stats = run_tile(tile, tdir, args, buildings, roofs, service)
            stats["seconds"] = round(time.time() - t0)
            with open(os.path.join(tdir, "DONE"), "w", encoding="utf-8") as fh:
                json.dump(stats, fh)
            append_state(args.out, tile=tile, status="done", **stats)
            log(f"tile {tile} done in {stats['seconds'] / 60:.0f} min: {stats['suitable_areas']} suitable areas")
        except Exception as ex:  # keep going with the next tile
            with open(os.path.join(tdir, "FAILED"), "w", encoding="utf-8") as fh:
                fh.write(traceback.format_exc())
            append_state(args.out, tile=tile, status="failed", error=str(ex)[:500], seconds=round(time.time() - t0))
            log(f"tile {tile} FAILED: {str(ex)[:300]}")
        give_to_out_owner(
            args.out, tdir, os.path.join(args.out, "tiles"), os.path.join(args.out, "state.jsonl"),
            os.path.join(args.out, "tiles.csv"),
        )
        done_now += 1
    log("finished")
    return 0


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


def cmd_merge(args) -> int:
    tiles_dir = os.path.join(args.out, "tiles")
    area_frames, building_frames, geom_frames = [], [], []
    for tdir in sorted(glob.glob(os.path.join(tiles_dir, "*"))):
        if not os.path.exists(os.path.join(tdir, "DONE")):
            continue
        tile = os.path.basename(tdir)
        fp = gpd.read_file(os.path.join(tdir, "footprints.gpkg"))
        building_frames.append(
            gpd.GeoDataFrame({"building_id": fp["bid"], "gml_id": fp["gml_id"], "tile": tile},
                             geometry=fp.geometry.to_numpy(), crs=fp.crs)
        )
        areas = pd.read_parquet(os.path.join(tdir, "areas.parquet")).assign(tile=tile)
        area_frames.append(areas)
        geom_frames.append(gpd.read_parquet(os.path.join(tdir, "suitable_areas.parquet")).assign(tile=tile))
    if not building_frames:
        print("no finished tiles yet")
        return 1

    footprints = pd.concat(building_frames, ignore_index=True)
    blds = pd.DataFrame(footprints.drop(columns="geometry"))
    areas = pd.concat(area_frames, ignore_index=True)
    if "roof_type" not in areas.columns:  # tiles computed before flat roofs were added
        areas["roof_type"] = None
    areas["roof_type"] = areas["roof_type"].fillna("pitched")
    areas["area_inclined_m2"] = areas["effective_area_m2"] / np.cos(np.radians(areas["slope_mean"]))
    # r.sun irradiation is per m2 of the sloped roof surface
    areas["clearsky_kwh_yr"] = areas["clearsky_kwh_m2_yr"] * areas["area_inclined_m2"]
    areas["pitched_m2"] = areas["effective_area_m2"].where(areas["roof_type"] == "pitched", 0.0)
    areas["flat_m2"] = areas["effective_area_m2"].where(areas["roof_type"] == "flat", 0.0)
    per_b = areas.groupby("building_id").agg(
        pv_areas=("suitable_area_id", "size"),
        pv_area_m2=("effective_area_m2", "sum"),
        pv_area_pitched_m2=("pitched_m2", "sum"),
        pv_area_flat_m2=("flat_m2", "sum"),
        pv_area_inclined_m2=("area_inclined_m2", "sum"),
        clearsky_kwh_yr=("clearsky_kwh_yr", "sum"),
    )
    areas = areas.drop(columns=["pitched_m2", "flat_m2"])
    per_b["clearsky_kwh_m2_yr"] = per_b["clearsky_kwh_yr"] / per_b["pv_area_inclined_m2"]
    w = areas["effective_area_m2"]
    per_b["mean_slope_deg"] = (areas["slope_mean"] * w).groupby(areas["building_id"]).sum() / per_b["pv_area_m2"]

    table = blds.merge(per_b, left_on="building_id", right_index=True, how="left")
    table[["pv_areas"]] = table[["pv_areas"]].fillna(0).astype(int)
    for col in ("pv_area_m2", "pv_area_pitched_m2", "pv_area_flat_m2", "pv_area_inclined_m2", "clearsky_kwh_yr"):
        table[col] = table[col].fillna(0.0).round(1)
    for col in ("clearsky_kwh_m2_yr", "mean_slope_deg"):
        table[col] = table[col].round(1)
    table = table.sort_values("building_id").reset_index(drop=True)

    # Geometry: every suitable area with its figures, and their union per building
    geoms = gpd.GeoDataFrame(pd.concat(geom_frames, ignore_index=True), geometry="geometry", crs=geom_frames[0].crs)
    crs = geoms.crs
    area_cols = ["tile", "suitable_area_id", "roof_type", "azimuth_deg", "area_inclined_m2", "clearsky_kwh_m2_yr",
                 "clearsky_kwh_yr"]
    suitable = geoms.drop(columns=["latitude", "longitude", "roof_type"], errors="ignore").merge(
        areas[area_cols], on=["tile", "suitable_area_id"], how="left"
    )
    pv_union = (
        suitable.loc[suitable["building_id"].notna(), ["building_id", "geometry"]]
        .dissolve(by="building_id").geometry.map(as_multipolygon)
    )
    pv_geom = table["building_id"].map(pv_union).astype(object)
    pv_geom = pv_geom.where(pv_geom.notna(), None)
    table["pv_area_geometry"] = shapely.to_wkt(pv_geom.to_numpy(), rounding_precision=3)

    out_csv = os.path.join(args.out, "pv_by_building.csv")
    table.to_csv(out_csv, index=False)

    stats = table.drop(columns="pv_area_geometry")
    has_pv = pv_geom.notna().to_numpy()
    fp_geom = footprints.set_index("building_id").geometry.to_crs(crs)
    out_gpkg = os.path.join(args.out, "pv_by_building.gpkg")
    if os.path.exists(out_gpkg):
        os.remove(out_gpkg)
    gpd.GeoDataFrame(stats[has_pv], geometry=pv_geom[has_pv].to_numpy(), crs=crs).to_file(
        out_gpkg, layer="pv_area_by_building", driver="GPKG")
    suitable.to_file(out_gpkg, layer="suitable_areas", driver="GPKG")
    gpd.GeoDataFrame(stats, geometry=fp_geom.loc[stats["building_id"]].to_numpy(), crs=crs).to_file(
        out_gpkg, layer="buildings", driver="GPKG")

    geoms.to_parquet(os.path.join(args.out, "suitable_areas_city.parquet"), index=False)
    areas.to_parquet(os.path.join(args.out, "areas_city.parquet"), index=False)
    give_to_out_owner(
        args.out, out_csv, out_gpkg, os.path.join(args.out, "suitable_areas_city.parquet"),
        os.path.join(args.out, "areas_city.parquet"),
    )
    print(f"{len(building_frames)} tiles, {len(table)} buildings, {int((table['pv_areas'] > 0).sum())} with PV areas, "
          f"{table['pv_area_m2'].sum() / 1e6:.3f} km2 -> {out_csv}, {out_gpkg}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the solar service over the city tile by tile.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="process tiles (resumable)")
    run.add_argument("--api", default="http://backend:8000")
    run.add_argument("--csv", required=True, help="buildings_with_addresses.csv")
    run.add_argument("--roofs", required=True, help="roofs.parquet from tools/citygml_roof_pv.py")
    run.add_argument("--credentials", required=True, help="file with username= and password= lines")
    run.add_argument("--out", required=True, help="results folder")
    run.add_argument("--epsg", type=int, default=32632)
    run.add_argument("--tile-size", type=float, default=750.0, help="tile edge in m (default: %(default)s)")
    run.add_argument("--buffer", type=float, default=250.0,
                     help="DSM margin around the tile's buildings and horizon search distance, m (default: %(default)s)")
    run.add_argument("--res", type=float, default=1.0, help="DSM resolution in m (default: %(default)s)")
    run.add_argument("--first-center", help="x,y in --epsg: tiles nearest to this point run first")
    run.add_argument("--only-tile", help="comma-separated tile ids to run")
    run.add_argument("--max-tiles", type=int, default=0, help="stop after this many tiles (0 = all)")
    run.add_argument("--retry-failed", action="store_true", help="rerun tiles marked FAILED")
    run.add_argument("--keep-dsm", action="store_true", help="keep tiles/<tile>/dsm.tif")
    run.add_argument("--min-free-gb", type=float, default=15.0, help="wait while less disk is free (default: %(default)s)")
    run.add_argument(
        "--smoothing",
        default="none",
        help="DSM smoothing before slope/aspect (default: %(default)s). The DSM holds exact CityGML roof "
        "planes; the service default 'average:7,median:3' blurs small roofs into wrong slopes.",
    )
    run.add_argument("--horizon-step", type=float, default=20.0)
    run.add_argument("--horizon-nprocs", type=int, default=8)
    run.add_argument("--rsun-nprocs", type=int, default=12)
    run.add_argument("--points-nprocs", type=int, default=10)
    run.add_argument("--albedo", type=float, default=0.2)
    run.add_argument("--linke", default="3.5,4.3,4.0,4.2,4.6,4.6,4.4,4.5,4.3,4.0,4.4,4.4")
    run.add_argument("--slope-min", type=float, default=10.0)
    run.add_argument("--slope-max", type=float, default=45.0)
    run.add_argument("--aspect-min", type=float, default=230.0, help="GRASS aspect (ccw from east; 270 = south)")
    run.add_argument("--aspect-max", type=float, default=320.0)
    run.add_argument("--no-flat-roofs", action="store_true",
                     help="pitched roofs only (old rule); by default flat roofs count too, any orientation")
    run.add_argument("--flat-slope-max", type=float, default=10.0,
                     help="roof cells below this slope (deg) are flat roofs (default: %(default)s)")
    merge = sub.add_parser("merge", help="combine finished tiles into pv_by_building.csv and .gpkg")
    merge.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    return cmd_run(args) if args.cmd == "run" else cmd_merge(args)


if __name__ == "__main__":
    sys.exit(main())
