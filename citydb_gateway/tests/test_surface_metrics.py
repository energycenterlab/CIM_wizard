from shapely.geometry import Polygon

from app.exporters.surface_metrics import (
    azimuth_deg,
    orientation_bin,
    polygon_area_3d,
    polygon_normal,
    tilt_deg,
)

# A 10 m x 3 m vertical wall in EPSG:32632-like metres, facing south (outward normal -y).
SOUTH_WALL = Polygon([(400000, 5000000, 200), (400010, 5000000, 200), (400010, 5000000, 203), (400000, 5000000, 203)])
FLAT_ROOF = Polygon([(0, 0, 10), (4, 0, 10), (4, 5, 10), (0, 5, 10)])


def test_vertical_wall_area_is_true_3d_area():
    assert round(polygon_area_3d(SOUTH_WALL), 6) == 30.0


def test_hole_area_is_subtracted():
    outer = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
    hole = [(2, 2, 0), (2, 4, 0), (4, 4, 0), (4, 2, 0)]
    assert round(polygon_area_3d(Polygon(outer, [hole])), 6) == 96.0


def test_wall_normal_faces_south_and_is_vertical():
    normal = polygon_normal(SOUTH_WALL)
    assert round(azimuth_deg(normal)) == 180
    assert round(tilt_deg(normal)) == 90
    assert orientation_bin(azimuth_deg(normal)) == "S"


def test_flat_roof_has_no_azimuth_and_zero_tilt():
    normal = polygon_normal(FLAT_ROOF)
    assert azimuth_deg(normal) is None
    assert orientation_bin(None) is None
    assert round(tilt_deg(normal)) == 0


def test_degenerate_ring_has_no_normal():
    line_like = Polygon([(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 0, 0)])
    assert polygon_normal(line_like) is None


def test_orientation_bins_wrap_around_north():
    assert orientation_bin(350.0) == "N"
    assert orientation_bin(22.4) == "N"
    assert orientation_bin(22.6) == "NE"
