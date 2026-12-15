"""The guarded convex cut: the converter's pieces when its cut works, a triangulation when not."""

import math

from app.idf import convex, rings

# A Torino flat roof (b_147, EPSG:32632 metres, lowered): the converter's cut never finishes on it.
STUCK_ROOF = [[397236.1803, 4992239.0516, 16.47], [397242.3194, 4992229.1741, 16.47],
              [397255.9939, 4992237.3985, 16.47], [397266.01, 4992243.3483, 16.47],
              [397272.4568, 4992233.0215, 16.47], [397276.2169, 4992226.9605, 16.47],
              [397285.8395, 4992232.9168, 16.47], [397269.0999, 4992259.1883, 16.47]]
L_WALL = [[0, 0, 0], [12, 0, 0], [12, 0, 3], [7, 0, 3], [7, 0, 5], [0, 0, 5]]


def _check(points, pieces, own_corners=True):
    normal = rings.unit_normal(points)
    assert math.isclose(sum(rings.polygon_area(p) for p in pieces), rings.polygon_area(points), rel_tol=1e-9)
    for piece in pieces:
        assert rings.is_convex(piece) and rings.polygon_area(piece) >= convex.MIN_PIECE_AREA
        assert float(rings.unit_normal(piece) @ normal) > 0.999  # faces the same way as the face
        if own_corners:  # the triangulation adds no corner; the converter's cut adds its hit points
            assert all(any(corner == list(map(float, p)) for p in points) for corner in piece)


def test_a_clean_dent_keeps_the_converters_pieces():
    pieces, why = convex.convex_pieces(L_WALL)
    assert why is None
    assert pieces == rings.convex_pieces(L_WALL)
    _check(L_WALL, pieces, own_corners=False)


def test_a_roof_the_converter_never_finishes_is_triangulated():
    assert convex._converter_cut(STUCK_ROOF) is None
    pieces, why = convex.convex_pieces(STUCK_ROOF)
    assert why == "the converter's convex cut does not finish on this face"
    assert 2 <= len(pieces) <= len(STUCK_ROOF) - 2
    _check(STUCK_ROOF, pieces)


def test_triangulation_of_a_comb_merges_back_to_few_pieces():
    comb = [[0, 0, 0], [9, 0, 0], [9, 4, 0], [8, 4, 0], [8, 1, 0], [6, 1, 0], [6, 4, 0], [5, 4, 0],
            [5, 1, 0], [3, 1, 0], [3, 4, 0], [2, 4, 0], [2, 1, 0], [0, 1, 0]]
    pieces = convex._triangulated(comb)
    _check(comb, pieces)
    assert len(pieces) <= 4 * 4  # Hertel-Mehlhorn: at most four times the optimum (4 here)
