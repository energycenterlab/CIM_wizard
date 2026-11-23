from __future__ import annotations


def grass_angle_to_pvlib_azimuth(angle: float) -> float:
    """
    Convert GRASS horizon/aspect angle to pvlib/PVGIS azimuth.

    GRASS r.horizon directions are counterclockwise from east:
    0=East, 90=North, 180=West, 270=South. The aspect values used by this
    workflow follow the same cardinal convention. pvlib/PVGIS azimuths are
    clockwise from north: 0=North, 90=East, 180=South, 270=West.
    """
    return (90.0 - float(angle)) % 360.0


def local_horizon_profile_points_in_pvlib_order(
    *,
    local_horizon_profile: list[float],
    grass_angles_deg: list[int],
) -> list[tuple[float, float, int]]:
    if len(local_horizon_profile) != len(grass_angles_deg):
        raise ValueError("Local horizon profile length does not match GRASS direction grid.")

    points = [
        (
            grass_angle_to_pvlib_azimuth(grass_angle),
            float(elevation),
            int(grass_angle),
        )
        for grass_angle, elevation in zip(grass_angles_deg, local_horizon_profile)
    ]
    return sorted(points, key=lambda item: item[0])
