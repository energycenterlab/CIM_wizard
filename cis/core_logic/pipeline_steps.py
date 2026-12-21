"""Steps of the Torino CIM pipeline: the cells of torino_cim_pipeline.ipynb as functions Snakemake can run.

A step reads named tables, runs the feature calculators of one notebook cell and returns the tables it
writes. `@step(reads=..., writes=...)` registers it, and the Snakefile turns every step into a rule whose
input and output are the fake table files of `pipeline_store` (`.pipeline/tables/<table>.done`), so
Snakemake orders the steps without seeing the data. Exports (`@export`) write the real CityGML files.

What else becomes a rule input is read from each step's code, so nothing is declared twice:
- the `features/*.py` modules the step imports (and the helpers they import): editing one reruns its steps;
- the data files of `config.yaml` `paths` the step uses: replacing a file reruns its steps;
- the config values the step reads, and the step's own code, as rule params: changing them reruns the step.

    python pipeline_steps.py list            # every step with what it reads and writes
    python pipeline_steps.py run <step>      # one step without Snakemake (the tables it reads must exist)

    from pipeline_steps import run_step      # the same from a notebook
    from pipeline_store import read          # any table: read("residential_final")
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
import json
import os
import sys
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import pipeline_store as store  # noqa: E402

EFFECTIVE_CONFIG = store.STATE_DIR / "config.json"   # config.yaml + --config overrides, written by the Snakefile


# --------------------------------------------------------------------------- configuration

class Config(dict):
    """config.yaml (plus Snakemake --config overrides) with path helpers."""

    def __init__(self, raw: dict):
        super().__init__(raw)
        self.repo_root = (HERE / raw.get("repo_root", "../..")).resolve()

    def path(self, key: str) -> Path:
        return self.repo_root / self["paths"][key]

    def out(self, name: str) -> str:
        """An export path, relative to this folder (Snakemake's working directory)."""
        return str(Path(self["out_dir"]) / name)


def load_config(path: str | Path | None = None) -> Config:
    """The config the last Snakemake run used, else config.yaml."""
    if path is None:
        path = EFFECTIVE_CONFIG if EFFECTIVE_CONFIG.exists() else HERE / "config.yaml"
    path = Path(path)
    text = path.read_text()
    return Config(json.loads(text) if path.suffix == ".json" else yaml.safe_load(text))


def save_effective_config(raw: dict) -> None:
    text = json.dumps(raw, indent=2, sort_keys=True, default=str) + "\n"
    if not EFFECTIVE_CONFIG.exists() or EFFECTIVE_CONFIG.read_text() != text:
        EFFECTIVE_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        EFFECTIVE_CONFIG.write_text(text)


# --------------------------------------------------------------------------- registry

@dataclass
class Step:
    name: str
    fn: Callable
    reads: tuple[str, ...]
    writes: tuple[str, ...] = ()     # tables (a computing step)
    output_file: str | None = None   # a file in out_dir (an export)
    mem_mb: int = 1000               # for --resources mem_mb=N; peaks on the sample window are 0.2-0.65 GB
    _scan: tuple | None = field(default=None, repr=False)

    def scan(self) -> tuple[set[str], list[str], str]:
        """(string constants, feature files, normalised code) of the step and the helpers it calls."""
        if self._scan is None:
            strings, modules, code = _scan_function(self.fn, set())
            self._scan = (strings, _feature_closure(modules), code)
        return self._scan


STEPS: dict[str, Step] = {}
HELPERS: dict[str, Callable] = {}


def step(*, reads=(), writes, mem_mb=1000):
    def register(fn):
        STEPS[fn.__name__] = Step(fn.__name__, fn, tuple(reads), tuple(writes), mem_mb=mem_mb)
        return fn
    return register


def export(file_name: str, *, reads, mem_mb=1000):
    def register(fn):
        name = "export_" + Path(file_name).stem
        STEPS[name] = Step(name, fn, tuple(reads), output_file=file_name, mem_mb=mem_mb)
        return fn
    return register


def helper(fn):
    """A function steps call with `cfg`: its config keys and imports count for the steps that call it."""
    HELPERS[fn.__name__] = fn
    return fn


def _scan_function(fn, seen: set) -> tuple[set[str], set[str], str]:
    if id(fn) in seen:
        return set(), set(), ""
    seen.add(id(fn))
    node = ast.parse(textwrap.dedent(inspect.getsource(fn))).body[0]
    node.decorator_list = []
    if node.body and isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], "value", None), ast.Constant):
        node.body = node.body[1:] or [ast.Pass()]              # the docstring does not count as code
    strings, modules, code = set(), set(), [ast.unparse(node)]
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            strings.add(sub.value)
        elif isinstance(sub, ast.ImportFrom) and sub.module and sub.module.startswith("features."):
            modules.add(sub.module.split(".")[1])
        elif isinstance(sub, ast.Name) and sub.id in HELPERS:
            s, m, c = _scan_function(HELPERS[sub.id], seen)
            strings |= s
            modules |= m
            code.append(c)
    return strings, modules, "\n".join(code)


def _feature_closure(modules: set[str]) -> list[str]:
    """features/*.py files the modules import, directly or through each other."""
    todo, done = list(modules), set()
    while todo:
        name = todo.pop()
        path = HERE / "features" / f"{name}.py"
        if name in done or not path.exists():
            continue
        done.add(name)
        for sub in ast.walk(ast.parse(path.read_text())):
            if isinstance(sub, ast.ImportFrom) and sub.level == 1:
                todo += [sub.module.split(".")[0]] if sub.module else [a.name for a in sub.names]
            elif isinstance(sub, ast.ImportFrom) and sub.module and sub.module.startswith("features."):
                todo.append(sub.module.split(".")[1])
    return [f"features/{name}.py" for name in sorted(done)]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _rel(path: Path) -> str:
    return os.path.relpath(path, HERE)


def rule_specs(cfg: Config) -> list[dict]:
    """Everything the Snakefile needs to write one rule per step (exports switched off are left out)."""
    specs = []
    for s in STEPS.values():
        if s.output_file and not cfg["export"].get(s.output_file, False):
            continue
        strings, feature_files, code = s.scan()
        keys = sorted(k for k in strings if k in cfg and k not in ("paths", "export"))
        path_keys = sorted(k for k in strings if k in cfg["paths"])
        used = {k: cfg[k] for k in keys} | {f"paths.{k}": cfg["paths"][k] for k in path_keys}
        if path_keys:
            used["repo_root"] = cfg["repo_root"]
        specs.append({
            "name": s.name,
            "tables": [_rel(store.flag_path(t)) for t in s.reads],
            "data": [str(cfg.path(k)) for k in path_keys if cfg.path(k).exists()],
            "missing": [str(cfg.path(k)) for k in path_keys if not cfg.path(k).exists()],
            "code": feature_files,
            "output": [cfg.out(s.output_file)] if s.output_file else [_rel(store.flag_path(t)) for t in s.writes],
            "code_hash": _digest(code),
            "config_hash": _digest(json.dumps(used, sort_keys=True, default=str)),
            "mem_mb": s.mem_mb,
        })
    return specs


def table_flags() -> list[str]:
    """Fake files of every table. `all` needs all of them, not only the exports: an export file that is
    already there (e.g. written by the notebook) would otherwise let Snakemake skip the tables behind it."""
    return [_rel(store.flag_path(t)) for s in STEPS.values() for t in s.writes]


def run_step(name: str, cfg: Config | None = None) -> None:
    """Run one step: read its tables from the store, compute, write its tables (or its export file)."""
    s = STEPS[name]
    cfg = cfg or load_config()
    started = time.perf_counter()
    tables = {t: store.read(t) for t in s.reads}
    if s.output_file:
        path = HERE / cfg.out(s.output_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        s.fn(cfg, path, **tables)
        print(f"[{name}] wrote {path} ({path.stat().st_size / 1e6:.1f} MB)")
    else:
        result = s.fn(cfg, **tables)
        if set(result) != set(s.writes):
            raise RuntimeError(f"step {name} returned {sorted(result)}, declared {sorted(s.writes)}")
        for table in s.writes:
            store.write(table, result[table])
        for table in s.writes:
            store.mark_written(table, name, result[table])
    print(f"[{name}] done in {time.perf_counter() - started:.1f} s")


def summarize(out_path: str, gml_paths: list[str]) -> None:
    """Section 15's check of the written CityGML files, as a CSV."""
    from features.summarize_citygml import summarize_citygml

    table = summarize_citygml([Path(p) for p in gml_paths])
    table.to_csv(out_path, index=False)
    print(table.to_string())


# --------------------------------------------------------------------------- helpers

@helper
def bbox_4326(cfg):
    return None if cfg["use_full_torino"] else tuple(cfg["sample_bbox_4326"])


@helper
def bbox_32632(cfg):
    return None if cfg["use_full_torino"] else tuple(cfg["sample_bbox_32632"])


@helper
def clip_4326(gdf, cfg, reset_index=True):
    """The notebook's `.cx[SAMPLE_BBOX_4326]` clip; a no-op on the full municipality."""
    bbox = bbox_4326(cfg)
    if bbox is None:
        return gdf
    clipped = gdf.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]
    return clipped.reset_index(drop=True) if reset_index else clipped.copy()


@helper
def boundary_geojson(cfg):
    if cfg["use_full_torino"]:
        from features.read_geojson_bbox import read_geojson_bbox
        return read_geojson_bbox(cfg.path("boundary_geojson"))
    x0, y0, x1, y1 = cfg["sample_bbox_4326"]
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


@helper
def load_dtm_cached(cfg):
    """The DTM mosaic (168 MB) read in place from its cache, like a raster in the database, not copied into the store."""
    from features.load_dtm import load_dtm
    return load_dtm(dtm_cache=cfg.path("dtm_cache"))


@helper
def clock_time(cfg):
    """`transit_time` as HH:MM (YAML reads an unquoted 08:15 as the sexagesimal integer 495)."""
    value = cfg["transit_time"]
    return f"{value // 60:02d}:{value % 60:02d}" if isinstance(value, int) else str(value)


# --------------------------------------------------------------------------- 1. buildings & addresses

@step(writes=["buildings_raw"])
def buildings_raw(cfg):
    """DBGT buildings (cached CSV or live WFS) with the project's building ids: gml:id b_<n>, as on 65432."""
    import geopandas as gpd
    import pandas as pd
    from features.assign_project_building_ids import assign_project_building_ids
    from features.get_dbgt_buildings import get_dbgt_buildings

    if cfg["download_wfs"]:
        buildings = assign_project_building_ids(get_dbgt_buildings(boundary_geojson(cfg), principal_only=True),
                                                cfg.path("building_ids_csv"))
    else:
        cached = pd.read_csv(cfg.path("buildings_csv"))
        buildings = gpd.GeoDataFrame(
            cached.drop(columns=["geometry"]), geometry=gpd.GeoSeries.from_wkt(cached["geometry"]), crs="EPSG:4326"
        )
        buildings = assign_project_building_ids(buildings, cfg.path("building_ids_csv"))   # whole city, then clip
        buildings = clip_4326(buildings, cfg)
    print(f"Loaded {len(buildings)} buildings", buildings["building_id_method"].str.split(":| ").str[0].value_counts().to_dict())
    return {"buildings_raw": buildings}


@step(reads=["buildings_raw"], writes=["addresses", "addresses_with_buildings", "address_summary"])
def addresses(cfg, buildings_raw):
    """House numbers, the building of each (Voronoi + distance rules) and the per-building summary tables."""
    from features.assign_buildings_to_addresses import assign_buildings_to_addresses
    from features.confidence_from_building_distance import confidence_from_building_distance
    from features.retrieve_torino_addresses import retrieve_torino_addresses
    from features.summarize_building_addresses import summarize_building_addresses

    points = clip_4326(retrieve_torino_addresses(str(cfg.path("addresses_csv"))), cfg)
    matched = assign_buildings_to_addresses(points, buildings_raw)
    rules = confidence_from_building_distance(matched["distance_to_building_m"], matched["second_distance_to_building_m"])
    matched["assignment_rule"] = rules["assignment_rule"]
    matched["rule_confidence"] = rules["rule_confidence"]
    count_tbl, same_conf_tbl, mixed_conf_tbl = summarize_building_addresses(matched, buildings_raw)
    print(f"Matched {matched['building_id'].notna().sum()} / {len(matched)} addresses")
    return {
        "addresses": points,
        "addresses_with_buildings": matched,
        "address_summary": {"count": count_tbl, "same_confidence": same_conf_tbl, "mixed_confidence": mixed_conf_tbl},
    }


@step(reads=["buildings_raw", "addresses"], writes=["buildings_express"])
def buildings_express(cfg, buildings_raw, addresses):
    """Buildings with their addresses on the express schema, with their TABULA size class (start of section 3)."""
    from features.assign_addresses_to_buildings import assign_addresses_to_buildings
    from features.assign_tabula_size_class import assign_tabula_size_class
    from features.to_express_schema import to_express_schema

    express = to_express_schema(assign_addresses_to_buildings(buildings_raw, addresses))
    express = assign_tabula_size_class(express)
    print("Express schema columns:", len(express.columns))
    return {"buildings_express": express}


# --------------------------------------------------------------------------- 2. census check

@step(reads=["buildings_raw", "addresses_with_buildings"], writes=["zone_comparison"])
def census_comparison(cfg, buildings_raw, addresses_with_buildings):
    """Buildings and addresses per ISTAT 2011 census zone against the census counts."""
    import geopandas as gpd
    import pandas as pd
    from features.compare_with_census_zones import compare_with_census_zones

    census_df = pd.read_csv(cfg.path("census_zones_csv"))
    zones = gpd.GeoDataFrame(
        census_df.drop(columns=["geometry"]), geometry=gpd.GeoSeries.from_wkt(census_df["geometry"]), crs="EPSG:4326"
    )
    zones["SEZ2011"] = zones["SEZ2011"].astype(str)
    torino_zones = clip_4326(zones[zones["SEZ2011"].str.startswith("1272")].copy(), cfg, reset_index=False)
    return {"zone_comparison": compare_with_census_zones(buildings_raw, addresses_with_buildings, torino_zones)}


# --------------------------------------------------------------------------- 3–4. archetypes

@step(reads=["buildings_express"], writes=["ref_tables", "residential_archetypes"])
def tabula_archetypes(cfg, buildings_express):
    """Residential buildings with TABULA / EPISCOPE period, archetype, U-values, systems, refurbishment, cluster."""
    from features.assign_archetype_period_and_class import assign_archetype_period_and_class
    from features.assign_envelope_u_values import assign_envelope_u_values
    from features.assign_performance_cluster import assign_performance_cluster
    from features.assign_refurbishment_distribution import assign_refurbishment_distribution
    from features.assign_system_distribution import assign_system_distribution
    from features.load_reference_tables import load_reference_tables

    seed = cfg["random_seed"]
    residential = buildings_express[buildings_express["tabula_size_class"].isin(["SFH", "MFH", "AB"])].copy()
    ref_tables = load_reference_tables(cfg.path("archetypes_dir"))
    residential = assign_archetype_period_and_class(residential, ref_tables)
    residential = assign_envelope_u_values(residential, ref_tables)
    residential = assign_system_distribution(residential, ref_tables, random_seed=seed)
    residential = assign_refurbishment_distribution(residential, ref_tables, random_seed=seed)
    residential = assign_performance_cluster(residential, ref_tables, random_seed=seed)
    print(f"Residential buildings enriched: {len(residential)}")
    return {"ref_tables": ref_tables, "residential_archetypes": residential}


@step(reads=["buildings_express"], writes=["urbem_catalogue", "urbem_distributed", "urbem_evaluation", "urbem_schedules"])
def urbem_archetypes(cfg, buildings_express):
    """URBEM catalogue spread over the buildings, its evaluation, and the 8760-h schedules."""
    import pandas as pd
    from features.build_urbem_catalogue import build_urbem_catalogue
    from features.distribute_urbem_catalogue import distribute_urbem_catalogue
    from features.evaluate_urbem_distribution import evaluate_urbem_distribution
    from features.load_urbem_schedules import load_urbem_schedules

    csv = cfg.path("urbem_catalogue_csv")
    catalogue = pd.read_csv(csv) if csv.exists() else build_urbem_catalogue(cfg.path("urbem_dir"))
    distributed = distribute_urbem_catalogue(buildings_express, catalogue, seed=0)
    schedules = load_urbem_schedules()
    print(f"URBEM catalogue: {catalogue.shape} | Assigned archetypes: {distributed['archetype_code'].notna().sum()}")
    return {
        "urbem_catalogue": catalogue,
        "urbem_distributed": distributed,
        "urbem_evaluation": evaluate_urbem_distribution(distributed, catalogue),
        "urbem_schedules": schedules,
    }


@step(reads=["residential_archetypes", "urbem_distributed", "ref_tables"], writes=["syntheses"])
def syntheses(cfg, residential_archetypes, urbem_distributed, ref_tables):
    """TABULA and URBEM as two syntheses of the same buildings (Synthesizer ADE), under one attribute vocabulary."""
    from features.build_archetype_syntheses import build_archetype_syntheses

    result = build_archetype_syntheses(residential_archetypes, urbem_distributed, ref_tables["periods"],
                                       tabula_seed=cfg["random_seed"], urbem_seed=0)
    counts = result["estimates"].groupby("synthesis_id")["building_id"].agg(["nunique", "size"])
    print("estimates per synthesis (buildings, values):", counts.to_dict("index"))
    return {"syntheses": result}


# --------------------------------------------------------------------------- 5. 3D geometry & storeys

@step(reads=["residential_archetypes"], writes=["residential_3d"])
def building_geometry(cfg, residential_archetypes):
    """EPSG:32632 footprints, ground height, boxes, roofprints, schematic roofs, corner counts."""
    from features.add_building_boxes import add_building_boxes
    from features.add_ground_to_footprint import add_ground_to_footprint
    from features.add_n_corners import add_n_corners
    from features.add_roofprints import add_roofprints
    from features.add_schematic_roofs import add_schematic_roofs
    from features.reproject_footprints import reproject_footprints

    residential = reproject_footprints(residential_archetypes, n_workers=1)
    residential = add_ground_to_footprint(residential)
    residential = add_building_boxes(residential)
    residential = add_roofprints(residential, distance_m=0.5)
    residential = add_schematic_roofs(residential)
    residential = add_n_corners(residential)
    return {"residential_3d": residential}


@step(reads=["residential_3d"], writes=["footprint_points", "residential_rings", "storey_points", "storey_zones", "storey_surfaces"])
def storeys(cfg, residential_3d):
    """Shared footprint corners, rings, 3D storey points, thermal zones and storey surfaces."""
    from features.assign_footprint_rings import assign_footprint_rings
    from features.assign_storey_surfaces import assign_storey_surfaces
    from features.build_point_table import build_point_table
    from features.extrude_storey_points import extrude_storey_points

    points = build_point_table(residential_3d)
    rings = assign_footprint_rings(residential_3d, points)
    storey_points = extrude_storey_points(rings, points)
    storey_zones, storey_surfaces = assign_storey_surfaces(rings)
    print(f"Distinct 2D corners: {len(points):,} | 3D storey points: {len(storey_points):,} | "
          f"Thermal zones: {len(storey_zones):,} | Storey surfaces: {len(storey_surfaces):,}")
    return {"footprint_points": points, "residential_rings": rings, "storey_points": storey_points,
            "storey_zones": storey_zones, "storey_surfaces": storey_surfaces}


@step(reads=["residential_3d"], writes=["residential_base"])
def dsm_roofs(cfg, residential_3d):
    """DSM roof meshes from PostGIS cim_raster.dsm when `run_dsm` is true; otherwise the buildings pass through."""
    if not cfg["run_dsm"]:
        return {"residential_base": residential_3d}
    from sqlalchemy import create_engine
    from features.add_dsm_roof_meshes import add_dsm_roof_meshes
    from features.crop_dsm_by_footprints import crop_dsm_by_footprints
    from features.load_dsm_mosaic import load_dsm_mosaic

    url = os.environ.get("CIM_DSM_DB_URL")
    if not url:
        raise SystemExit("run_dsm: true needs CIM_DSM_DB_URL=postgresql+psycopg2://user:password@host:port/database")
    dsm_mosaic, dsm_transform = load_dsm_mosaic(create_engine(url))
    residential = crop_dsm_by_footprints(residential_3d, dsm_mosaic, dsm_transform)
    residential = add_dsm_roof_meshes(residential)
    print("DSM roof meshes built:", residential["roof_mesh"].notna().sum())
    return {"residential_base": residential}


# --------------------------------------------------------------------------- 6. walls, roofs, windows

@step(reads=["residential_base", "buildings_express"], writes=["neighbours", "walls", "wall_classes"])
def wall_classes(cfg, residential_base, buildings_express):
    """Footprint edges cut into party / blind / free-facade pieces against every building of the window."""
    from features.build_wall_segments import build_wall_segments
    from features.classify_wall_exposure import classify_wall_exposure
    from features.reproject_footprints import reproject_footprints

    neighbours = reproject_footprints(buildings_express)
    walls = build_wall_segments(residential_base, min_edge_m=0.5)
    classes = classify_wall_exposure(walls, neighbours, gap_m=0.5, min_shared_m=1.0, height_tol_m=1.0)
    print(f"{len(walls):,} footprint edges -> {len(classes):,} classified wall pieces")
    return {"neighbours": neighbours, "walls": walls, "wall_classes": classes}


@step(reads=["residential_base"], writes=["residential_rect", "roofs"])
def rectangle_roofs(cfg, residential_base):
    """Minimum rotated rectangles, and a 30° gable on well-fitted buildings (flat roofs on the others)."""
    from features.add_minimum_rotated_rectangles import add_minimum_rotated_rectangles
    from features.build_rectangle_roofs import build_rectangle_roofs

    residential = add_minimum_rotated_rectangles(residential_base, fill_threshold=0.85)
    roofs = build_rectangle_roofs(residential, pitch_deg=30.0)
    roof_kind = roofs.groupby("building_id")["roof_type"].first().map({"gable": "gabled", "flat": "flat"})
    residential["roof_type"] = residential["building_id"].map(roof_kind)   # -> bldg:roofType in the CityGML
    print("buildings by roof:", roof_kind.value_counts().to_dict())
    return {"residential_rect": residential, "roofs": roofs}


@step(reads=["wall_classes", "residential_rect"], writes=["facades"])
def facade_openings(cfg, wall_classes, residential_rect):
    """One window per 5 m bay and floor on exposed walls, 20 % window-to-wall ratio."""
    from features.generate_facade_openings import generate_facade_openings

    facades = generate_facade_openings(wall_classes, residential_rect, bay_m=5.0, window_wall_ratio=0.20,
                                       window_height_share=0.90)
    windows = facades[facades["wall_class"].eq("exposed_opening")]
    print(f"{len(windows):,} windows on {windows['building_id'].nunique()} buildings")
    return {"facades": facades}


# --------------------------------------------------------------------------- 7. LoD2 surfaces & devices

@step(reads=["residential_rect", "ref_tables", "wall_classes", "roofs", "facades"], writes=["devices", "lod2_surfaces"])
def lod2_surfaces(cfg, residential_rect, ref_tables, wall_classes, roofs, facades):
    """EuReCa heating devices and the LoD2 wall / roof / ground surfaces with their openings."""
    from features.assign_heating_devices import assign_heating_devices
    from features.build_lod2_surfaces import build_lod2_surfaces

    devices = assign_heating_devices(residential_rect, ref_tables["energy_systems"], random_seed=cfg["random_seed"])
    surfaces = build_lod2_surfaces(residential_rect, wall_classes=wall_classes, roofs=roofs, openings=facades)
    print(f"LoD2 surfaces: {len(surfaces):,}", surfaces.groupby("surface_type").size().to_dict())
    return {"devices": devices, "lod2_surfaces": surfaces}


# --------------------------------------------------------------------------- 8. relief, roads, water

@step(writes=["mesh", "ground_classes"], mem_mb=1500)
def terrain_mesh(cfg):
    """20 m terrain mesh from the DTM with BDTRE ground classes."""
    from features.build_terrain_mesh import build_terrain_mesh

    mesh, ground_classes = build_terrain_mesh(load_dtm_cached(cfg), gpkg_path=cfg.path("bdtre_gpkg"), bbox=bbox_32632(cfg))
    print(f"Terrain: {len(mesh.tri):,} triangles")
    return {"mesh": mesh, "ground_classes": ground_classes}


@step(writes=["roads", "water"])
def roads_water(cfg):
    """BDTRE road and water polygons (draped on the mesh by their exports)."""
    from features.write_roads_citygml import load_bdtre_roads
    from features.write_water_citygml import load_bdtre_water

    roads = load_bdtre_roads(cfg.path("bdtre_gpkg"), bbox=bbox_32632(cfg))
    water = load_bdtre_water(cfg.path("bdtre_gpkg"), bbox=bbox_32632(cfg))
    print(f"Roads: {len(roads):,} polygons | water: {len(water):,} polygons")
    return {"roads": roads, "water": water}


# --------------------------------------------------------------------------- 9. trees

@step(writes=["trees"], mem_mb=1500)
def trees(cfg):
    """Street trees with shape group, seasonal colour class, size and ground height."""
    from features.add_tree_ground_height import add_tree_ground_height
    from features.assign_tree_colour_classes import assign_tree_colour_classes
    from features.classify_tree_shapes import classify_tree_shapes
    from features.estimate_tree_dimensions import estimate_tree_dimensions
    from features.get_torino_trees import get_torino_trees
    from features.load_torino_trees import load_torino_trees, normalise_tree_fields

    if cfg["download_trees_wfs"]:
        result = normalise_tree_fields(get_torino_trees(boundary_geojson(cfg)))   # only the boundary's trees
    else:
        result = load_torino_trees(cfg.path("trees_csv"))                         # whole city
    result = classify_tree_shapes(result)
    result = assign_tree_colour_classes(result)
    result = estimate_tree_dimensions(result)                                     # on the whole city, then clipped
    result = add_tree_ground_height(clip_4326(result, cfg), load_dtm_cached(cfg))
    print(f"{len(result):,} trees | dimensions {result['dimension_source'].value_counts().to_dict()}")
    return {"trees": result}


# --------------------------------------------------------------------------- 10. street lamps

@step(writes=["lit_roads", "city_boundary"])
def lit_roads(cfg):
    """OSM ways tagged `lit`, and the municipal boundary that comes with them."""
    from features.load_lit_roads import load_lit_roads

    roads, boundary, _skipped = load_lit_roads(cfg.path("lit_roads_json"), bbox_32632=bbox_32632(cfg))
    print(f"{len(roads):,} lit ways ({roads.length.sum() / 1000:.1f} km)")
    return {"lit_roads": roads, "city_boundary": boundary}


@step(reads=["lit_roads", "city_boundary", "mesh", "roads"], writes=["lamps"], mem_mb=1500)
def street_lamps(cfg, lit_roads, city_boundary, mesh, roads):
    """OSM street lamps plus estimated lamps along lit roads, on the ground."""
    from features.add_lamp_ground_height import add_lamp_ground_height
    from features.load_osm_street_lamps import load_osm_street_lamps
    from features.place_street_lamps import place_street_lamps

    osm_lamps = load_osm_street_lamps(cfg.path("osm_lamps_json"), bbox_32632=bbox_32632(cfg))
    lamps = place_street_lamps(lit_roads, osm_lamps, city_boundary, bbox_32632=bbox_32632(cfg))
    lamps = add_lamp_ground_height(lamps, mesh, roads, load_dtm_cached(cfg))
    print(f"{len(lamps):,} lamps {lamps['source'].value_counts().to_dict()}")
    return {"lamps": lamps}


# --------------------------------------------------------------------------- 11. window lights

@step(writes=["weather", "lighting", "lamp_calendar"])
def weather(cfg):
    """Torino EPW weather, EUReCA lighting schedules, and the dusk-to-dawn street lamp calendar."""
    from features.load_epw_weather import load_epw_weather
    from features.load_eureca_lighting import load_eureca_lighting
    from features.street_lamp_light_calendar import street_lamp_light_calendar

    epw = load_epw_weather(cfg.path("epw"), year=cfg["dynamizer_year"])
    return {
        "weather": epw,
        "lighting": load_eureca_lighting(cfg.path("eureca_lighting_csv")),
        "lamp_calendar": street_lamp_light_calendar(epw),
    }


@step(reads=["residential_rect", "weather", "lighting"], writes=["residential_final", "window_calendar"])
def window_lights(cfg, residential_rect, weather, lighting):
    """A window light class per building and the day / lights-on / lights-off calendar of each class."""
    from features.assign_window_light_classes import assign_window_light_classes
    from features.window_light_calendar import window_light_calendar

    residential = assign_window_light_classes(residential_rect)
    calendar = window_light_calendar(weather, lighting, light_classes=residential["window_light_class"])
    return {"residential_final": residential, "window_calendar": calendar}


# --------------------------------------------------------------------------- 12. dynamizers

@step(reads=["trees", "window_calendar", "residential_final", "weather", "lamp_calendar", "lamps"],
      writes=["tree_calendar", "dynamizers"])
def dynamizers(cfg, trees, window_calendar, residential_final, weather, lamp_calendar, lamps):
    """Dynamizers for tree crowns, windows and lamp heads."""
    from features.street_lamp_dynamizers import street_lamp_dynamizers
    from features.tree_phenology_calendar import tree_phenology_calendar
    from features.tree_phenology_dynamizers import tree_phenology_dynamizers
    from features.window_light_dynamizers import window_light_dynamizers

    tree_calendar = tree_phenology_calendar(trees["crown_colour_class"], year=cfg["dynamizer_year"])
    result = (
        tree_phenology_dynamizers(tree_calendar, trees)
        + window_light_dynamizers(window_calendar, residential_final, weather.attrs["file"])
        + street_lamp_dynamizers(lamp_calendar, lamps, weather.attrs["file"])
    )
    print(f"{len(result)} Dynamizers")
    return {"tree_calendar": tree_calendar, "dynamizers": result}


# --------------------------------------------------------------------------- 13. Energy Center

@step(writes=["ec_model"])
def energy_center(cfg):
    """The Energy Center's EnergyPlus IDF, placed on its two footprints in Torino."""
    from features.load_building_footprints import load_building_footprints
    from features.place_idf_model import place_idf_model
    from features.read_idf_model import read_idf_model

    footprints = load_building_footprints(cfg.path("principal_buildings_csv"), cfg["ec_footprint_ids"])
    model = place_idf_model(read_idf_model(cfg.path("ec_idf")), footprints)
    print(f"{len(model['zones'])} zones, IoU {model['placement']['iou']:.3f}")
    return {"ec_model": model}


# --------------------------------------------------------------------------- 14. public transport

@step(writes=["gtfs", "transit_day"], mem_mb=2500)
def gtfs(cfg):
    """GTT static GTFS and its reference day (the feed's first Tuesday)."""
    from features.load_gtfs_feed import load_gtfs_feed
    from features.select_transit_network import reference_weekday

    feed = load_gtfs_feed(cfg.path("gtfs_zip"), download=cfg["download_gtfs"])
    day = reference_weekday(feed)
    print(f"{len(feed['routes'])} lines, {len(feed['trips']):,} trips, {len(feed['stop_times']):,} stop times; "
          f"reference day {day:%a %d %b %Y}")
    return {"gtfs": feed, "transit_day": day}


@step(reads=["gtfs", "transit_day", "city_boundary", "mesh"], writes=["transit"], mem_mb=2500)
def transit_network(cfg, gtfs, transit_day, city_boundary, mesh):
    """Lines, routes, stops, tram and metro tracks in the area, draped on the relief."""
    from shapely import box
    from features.drape_transit_network import drape_transit_network
    from features.load_osm_transit import load_osm_transit
    from features.select_transit_network import select_transit_network

    bbox = bbox_32632(cfg)
    area = box(*bbox) if bbox else city_boundary
    network = select_transit_network(gtfs, area, transit_day)
    metro_stops = network["stops"].loc[network["stops"]["modes"].eq("metro")]
    metro_shapes = network["routes"].loc[network["routes"]["mode"].eq("metro"), "geometry"]
    osm_transit = load_osm_transit(cfg.path("osm_transit_json"), area,
                                   metro_line=metro_shapes.iloc[0] if len(metro_shapes) else None, metro_stops=metro_stops)
    transit = drape_transit_network(network, osm_transit, mesh, load_dtm_cached(cfg))
    print(f"{len(transit['routes'])} route variants, {len(transit['stops'])} stops, {len(transit['stations'])} metro stations")
    return {"transit": transit}


@step(reads=["gtfs", "transit", "transit_day", "mesh"], writes=["vehicles", "live_vehicles"], mem_mb=2500)
def vehicles(cfg, gtfs, transit, transit_day, mesh):
    """Every bus, tram and metro train at `transit_time` from the timetable (+ one live GPS snapshot if asked)."""
    import pandas as pd
    from features.fetch_live_vehicle_positions import fetch_live_vehicle_positions
    from features.scheduled_vehicle_positions import scheduled_vehicle_positions

    dtm = load_dtm_cached(cfg)
    moment = pd.Timestamp(f"{transit_day} {clock_time(cfg)}", tz="Europe/Rome")
    scheduled = scheduled_vehicle_positions(gtfs, transit, moment, mesh, dtm)
    live = fetch_live_vehicle_positions(gtfs, transit, mesh, dtm) if cfg["live_gtfs_rt"] else None
    print(f"Timetable at {moment:%a %d %b %Y %H:%M}: {len(scheduled)} vehicles {scheduled['mode'].value_counts().to_dict()}")
    return {"vehicles": scheduled, "live_vehicles": live}


@step(reads=["gtfs", "transit"], writes=["line_dynamizers", "vehicles_in_service"], mem_mb=2500)
def line_dynamizers(cfg, gtfs, transit):
    """Vehicles in service per line through the day, as Dynamizers with a GTFS-RT SensorConnection."""
    from features.transit_line_dynamizers import transit_line_dynamizers

    result = transit_line_dynamizers(gtfs, transit, step_min=10)
    in_service = {d["attributes"]["routeId"]: d["attributes"]["peakVehicles"] for d in result}
    print(f"{len(result)} line Dynamizers")
    return {"line_dynamizers": result, "vehicles_in_service": in_service}


# --------------------------------------------------------------------------- 15. CityGML export

@export("torino_buildings_ade.gml", reads=["residential_final", "lod2_surfaces", "devices", "facades"])
def export_buildings_ade(cfg, path, residential_final, lod2_surfaces, devices, facades):
    from features.write_buildings_citygml import write_buildings_citygml
    write_buildings_citygml(residential_final, lod2_surfaces, devices, path, energy_ade=True, openings=facades,
                            window_classes=residential_final.set_index("building_id")["window_light_class"])


@export("torino_buildings_core.gml", reads=["residential_final", "lod2_surfaces", "devices", "facades"])
def export_buildings_core(cfg, path, residential_final, lod2_surfaces, devices, facades):
    from features.write_buildings_citygml import write_buildings_citygml
    write_buildings_citygml(residential_final, lod2_surfaces, devices, path, energy_ade=False, openings=facades,
                            window_classes=residential_final.set_index("building_id")["window_light_class"])


@export("torino_energy_synthesis_dynamizer.gml",
        reads=["residential_final", "lod2_surfaces", "devices", "facades", "syntheses", "dynamizers"])
def export_energy_synthesis_dynamizer(cfg, path, residential_final, lod2_surfaces, devices, facades, syntheses, dynamizers):
    """One file: CityGML 2.0 buildings + Energy ADE 3.0 + Synthesizer ADE 1.0 (TS_tabula, TS_urbem) +
    Dynamizer ADE 1.0 (the window Dynamizers, whose materials are in this file)."""
    from features.write_buildings_citygml import write_buildings_citygml
    write_buildings_citygml(residential_final, lod2_surfaces, devices, path, energy_ade=True, openings=facades,
                            window_classes=residential_final.set_index("building_id")["window_light_class"],
                            city_model_name="torino_dt_v2.5", syntheses=syntheses, dynamizers=dynamizers)


@export("torino_relief.gml", reads=["mesh", "ground_classes"])
def export_relief(cfg, path, mesh, ground_classes):
    from features.write_relief_citygml import write_relief_citygml
    write_relief_citygml(mesh, ground_classes, path)


@export("torino_roads.gml", reads=["mesh", "roads"])
def export_roads(cfg, path, mesh, roads):
    from features.write_roads_citygml import write_roads_citygml
    write_roads_citygml(mesh, roads, path)


@export("torino_water.gml", reads=["mesh", "water"])
def export_water(cfg, path, mesh, water):
    from features.write_water_citygml import write_water_citygml
    write_water_citygml(mesh, water, path)


@export("torino_trees.gml", reads=["trees"])
def export_trees(cfg, path, trees):
    from features.write_trees_citygml import write_trees_citygml
    write_trees_citygml(trees, path)


@export("torino_street_lamps.gml", reads=["lamps"])
def export_street_lamps(cfg, path, lamps):
    from features.write_street_lamps_citygml import write_street_lamps_citygml
    write_street_lamps_citygml(lamps, path)


@export("torino_transit.gml", reads=["transit", "vehicles_in_service"])
def export_transit(cfg, path, transit, vehicles_in_service):
    from features.write_transit_citygml import write_transit_citygml
    write_transit_citygml(transit, path, vehicles_in_service)


@export("torino_dynamizers.gml", reads=["dynamizers", "line_dynamizers"])
def export_dynamizers(cfg, path, dynamizers, line_dynamizers):
    from features.write_dynamizers_citygml import write_dynamizers_citygml
    write_dynamizers_citygml(dynamizers + line_dynamizers, path)


@export("energy_center_idf.gml", reads=["ec_model"])
def export_energy_center(cfg, path, ec_model):
    from features.write_idf_building_citygml import write_idf_building_citygml
    write_idf_building_citygml(ec_model, path)


# --------------------------------------------------------------------------- command line

def main(argv=None) -> None:
    os.chdir(HERE)   # relative paths (out_dir, features) work from wherever this is started
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="every step with what it reads and writes")
    run = sub.add_parser("run", help="run one step")
    run.add_argument("step", choices=sorted(STEPS))
    run.add_argument("--config", help="config file (default: the last Snakemake run's, else config.yaml)")
    summary = sub.add_parser("summary", help="check written CityGML files")
    summary.add_argument("out")
    summary.add_argument("gml", nargs="+")
    args = parser.parse_args(argv)

    if args.command == "list":
        for s in STEPS.values():
            target = s.output_file and f"{s.output_file} (file)" or ", ".join(s.writes)
            print(f"{s.name:28s} {', '.join(s.reads) or '-':60s} -> {target}")
    elif args.command == "run":
        run_step(args.step, load_config(args.config))
    else:
        summarize(args.out, args.gml)


if __name__ == "__main__":
    main()
