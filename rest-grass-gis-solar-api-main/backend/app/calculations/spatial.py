from __future__ import annotations
import math
from typing import Dict, Optional, Tuple


M_PER_DEG_DEFAULT = 111_195.0


def parse_grass_key_value_text(text: str) -> Dict[str, str]:
    """Parse GRASS-style `key=value` lines into a dictionary."""
    result: Dict[str, str] = {}
    if not text:
        return result

    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def is_angular_crs_projection(proj_out: str) -> bool:
    """Return True when GRASS projection metadata indicates angular (degree) units."""
    proj_l = (proj_out or "").lower()
    return (
        ("proj=longlat" in proj_l)
        or ("+proj=longlat" in proj_l)
        or ("proj=ll" in proj_l)
        or ("units=degrees" in proj_l)
        or ("unit=degree" in proj_l)
    )


def detect_angular_crs_from_proj_and_region(
    *,
    proj_out: str,
    region_out: str = "",
    region_values: Optional[Dict[str, str]] = None,
) -> bool:
    """
    Robust CRS angular detection using both g.proj and g.region text.

    This keeps compatibility with existing `is_angular_crs_projection` while adding
    support for common g.region hints such as `units=degree` and projection code `3`.
    """
    vals = region_values or parse_grass_key_value_text(region_out or "")
    units_val = (vals.get("units") or vals.get("unit") or "").strip().lower()
    proj_code = (vals.get("projection") or "").strip()

    if units_val in {"degree", "degrees"}:
        return True
    if proj_code == "3":
        return True

    if is_angular_crs_projection(proj_out):
        return True

    txt = ((proj_out or "") + "\n" + (region_out or "")).lower()
    return any(
        token in txt
        for token in (
            "latitude-longitude",
            "latlong",
            "longlat",
            "lat/long",
            "lat-long",
            "unit=degrees",
            "units: degree",
            "units: degrees",
        )
    )


def compute_mean_latitude(north: float, south: float) -> float:
    """Compute the midpoint latitude from north/south bounds."""
    return 0.5 * (float(north) + float(south))


def compute_effective_resolution(
    *,
    res_m: float,
    mean_lat: float,
    is_angular_crs: bool,
    meters_per_degree: float = M_PER_DEG_DEFAULT,
) -> tuple[float, float]:
    """Compute `(nsres, ewres)` for GRASS regions in either metric or angular CRS."""
    if float(res_m) <= 0:
        raise ValueError("res_m must be > 0")
    if float(meters_per_degree) <= 0:
        raise ValueError("meters_per_degree must be > 0")

    if not is_angular_crs:
        val = float(res_m)
        return val, val

    cos_phi = max(1e-6, math.cos(math.radians(float(mean_lat))))
    nsres = float(res_m) / float(meters_per_degree)
    ewres = float(res_m) / (float(meters_per_degree) * cos_phi)
    return nsres, ewres


def compute_buffer_distance_for_angular_crs(
    *,
    step_m: float,
    mean_lat: float,
    is_angular_crs: bool,
    meters_per_degree: float = M_PER_DEG_DEFAULT,
    min_degree_step: float = 5.0e-06,
) -> float:
    """Compute angular buffer distance equivalent for a meter-based step in angular CRS."""
    if float(step_m) <= 0:
        raise ValueError("step_m must be > 0")
    if float(meters_per_degree) <= 0:
        raise ValueError("meters_per_degree must be > 0")
    if float(min_degree_step) <= 0:
        raise ValueError("min_degree_step must be > 0")

    if not is_angular_crs:
        return 0.0

    cos_phi = max(1e-6, math.cos(math.radians(float(mean_lat))))
    d_lat = float(step_m) / float(meters_per_degree)
    d_lon = float(step_m) / (float(meters_per_degree) * cos_phi)
    step_m_const_degree = 0.5 * (d_lat + d_lon)
    return max(step_m_const_degree, float(min_degree_step))


def compute_max_distance_m(
    *,
    north: float,
    south: float,
    east: float,
    west: float,
    mean_lat: float,
    is_angular_crs: bool,
    meters_per_degree: float = M_PER_DEG_DEFAULT,
) -> float:
    """Compute maximum domain span in meters for either metric or angular CRS extents."""
    if float(meters_per_degree) <= 0:
        raise ValueError("meters_per_degree must be > 0")

    if not is_angular_crs:
        return max(abs(float(north) - float(south)), abs(float(east) - float(west)))

    lat_range_m = abs(float(north) - float(south)) * float(meters_per_degree)
    cos_phi = max(1e-6, math.cos(math.radians(float(mean_lat))))
    lon_range_m = abs(float(east) - float(west)) * (float(meters_per_degree) * cos_phi)
    return max(lat_range_m, lon_range_m)


def compute_progressive_buffer_steps(*, max_distance_m: float, step_m: float) -> int:
    """Compute the number of progressive buffer iterations needed to cover max distance."""
    if float(step_m) <= 0:
        raise ValueError("step_m must be > 0")
    if float(max_distance_m) < 0:
        raise ValueError("max_distance_m must be >= 0")
    return max(1, int(math.ceil(float(max_distance_m) / float(step_m))))


def compute_cell_area_from_region(*, nsres: float, ewres: float) -> float:
    """Compute cell area from GRASS region north-south/east-west resolution values."""
    if float(nsres) <= 0 or float(ewres) <= 0:
        raise ValueError("nsres and ewres must be > 0")
    return float(nsres) * float(ewres)


def compute_cell_metrics_from_grass_outputs(
    *,
    proj_out: str,
    region_out: str,
    meters_per_degree: float = M_PER_DEG_DEFAULT,
) -> Tuple[float, bool, Optional[float], float, float]:
    """
    Compute cell metrics from `g.proj` and `g.region -g` outputs.

    Returns:
        (cell_area_m2, is_angular_crs, mean_latitude, cell_height_m, cell_width_m)
    """
    if float(meters_per_degree) <= 0:
        raise ValueError("meters_per_degree must be > 0")

    vals = parse_grass_key_value_text(region_out or "")
    nsres_str = vals.get("nsres") or vals.get("ns_res") or vals.get("nsresolution")
    ewres_str = vals.get("ewres") or vals.get("ew_res") or vals.get("ewresolution")

    if nsres_str is None or ewres_str is None:
        raise RuntimeError(
            f"cell_area: missing nsres/ewres in region output (keys: {list(vals.keys())})"
        )

    try:
        nsres_val = float(nsres_str)
        ewres_val = float(ewres_str)
    except ValueError as ex:
        raise RuntimeError(
            "cell_area: cannot parse nsres/ewres values "
            f"nsres={nsres_str!r}, ewres={ewres_str!r}"
        ) from ex

    north_str = vals.get("north") or vals.get("n")
    south_str = vals.get("south") or vals.get("s")
    mean_lat: Optional[float] = None
    if north_str is not None and south_str is not None:
        try:
            mean_lat = compute_mean_latitude(float(north_str), float(south_str))
        except ValueError:
            mean_lat = None

    is_angular_crs = detect_angular_crs_from_proj_and_region(
        proj_out=proj_out,
        region_out=region_out,
        region_values=vals,
    )

    if is_angular_crs:
        cos_phi = 1.0 if mean_lat is None else max(1e-6, math.cos(math.radians(mean_lat)))
        cell_height_m = nsres_val * float(meters_per_degree)
        cell_width_m = ewres_val * float(meters_per_degree) * cos_phi
    else:
        cell_height_m = nsres_val
        cell_width_m = ewres_val

    cell_area_m2 = cell_height_m * cell_width_m
    return cell_area_m2, is_angular_crs, mean_lat, cell_height_m, cell_width_m
