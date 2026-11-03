import numpy as np

from backend.app.services.solar.photovoltaic.fast_horizon_pv_engine import (
    FastHorizonPVEngine,
    grass_aspect_to_pvlib_azimuth,
)
from backend.app.services.solar.photovoltaic.fast_horizon_pv_azimuth import (
    grass_angle_to_pvlib_azimuth,
    local_horizon_profile_points_in_pvlib_order,
)


def test_grass_horizon_angle_to_pvlib_azimuth_cardinals():
    assert grass_angle_to_pvlib_azimuth(270) == 180
    assert grass_angle_to_pvlib_azimuth(0) == 90
    assert grass_angle_to_pvlib_azimuth(90) == 0
    assert grass_angle_to_pvlib_azimuth(180) == 270


def test_grass_aspect_to_pvlib_azimuth_cardinals():
    assert grass_aspect_to_pvlib_azimuth(270) == 180
    assert grass_aspect_to_pvlib_azimuth(0) == 90


def test_solar_south_azimuth_uses_local_south_horizon_not_west():
    points = local_horizon_profile_points_in_pvlib_order(
        grass_angles_deg=[0, 90, 180, 270],
        # East, North, West, South in GRASS r.horizon order.
        local_horizon_profile=[10.0, 20.0, 30.0, 40.0],
    )

    azimuths_pvlib = [int(point[0]) for point in points]
    profile_pvlib = [float(point[1]) for point in points]

    assert azimuths_pvlib == [0, 90, 180, 270]
    assert profile_pvlib == [20.0, 10.0, 40.0, 30.0]

    engine = FastHorizonPVEngine()
    assert engine._interpolate_profile_to_azimuths(
        azimuths_deg=azimuths_pvlib,
        profile_deg=profile_pvlib,
        target_azimuths_deg=[180.0],
        np_module=np,
    ) == [40.0]
