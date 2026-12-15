# Copied unchanged from citygml2idf/geometry/rings.py
# (energycenterlab/Buildings_Models_Plugins, project_EnergyPlus_IDF; MIT License,
# Copyright (c) 2026 Meysam Mirghafoori), so the gateway draws windows and convex pieces exactly as the converter does.
"""
geometry/rings.py — pure math on polygon rings (each a list of (x, y, z) points).

No XML and no EnergyPlus here: the readers hand in points, these functions return numbers,
True/False, or points. A ring's DIRECTION is its vertex order (GML3 / CityGML 2.0: counter-clockwise
seen from the side the normal points to), and EnergyPlus GlobalGeometryRules uses the same rule.
"""

from __future__ import annotations

import numpy as np


# E+ wants each corner once
def drop_closing_point(points):
    """The ring without its repeated last point.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring; CityGML repeats the first vertex at the end, EnergyPlus lists it once.

    Returns
    -------
    list of tuple
        The points, the closing duplicate removed when present.

    Notes
    -----
    Compared with an ABSOLUTE tolerance (rtol=0, 1 micron): a closing point is the exact same
    vertex. numpy's default RELATIVE tolerance would treat points ~50 m apart as equal on a
    5.3e6 m UTM northing and collapse the polygon.
    """
    if len(points) >= 2 and np.allclose(points[0], points[-1], rtol=0.0, atol=1e-6):
        return [tuple(p) for p in points[:-1]]
    return [tuple(p) for p in points]


# get the direction of each surface
def normal_vector(points):
    """The ring's normal by Newell's method, NOT scaled to length 1.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring (closing point optional).

    Returns
    -------
    numpy.ndarray
        3 numbers. Direction = the ring's normal from its vertex order; length = 2 x area.

    Notes
    -----
    Newell's method works for any vertex count and stays stable for slightly non-planar rings.
    It sums coordinate DIFFERENCES, so large site coordinates do not lose precision.
    """
    pts = drop_closing_point(points)
    n = np.zeros(3)
    m = len(pts)
    for i in range(m):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % m]
        n[0] += (y0 - y1) * (z0 + z1)
        n[1] += (z0 - z1) * (x0 + x1)
        n[2] += (x0 - x1) * (y0 + y1)
    return n


def polygon_area(points):
    """The ring's true 3D area.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring (closing point optional).

    Returns
    -------
    float
        Area in the units of the coordinates squared (m2 for metric data).

    Notes
    -----
    Half the length of `normal_vector`, so it is right for tilted roofs and triangular gable
    walls, not just for flat ground.
    """
    return 0.5 * float(np.linalg.norm(normal_vector(points)))


# the direction only (length 1): roof up, floor down, wall sideways
def unit_normal(points):
    """The ring's normal scaled to length 1.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring (closing point optional).

    Returns
    -------
    numpy.ndarray
        3 numbers of length 1; all zeros for a degenerate ring (no area).
    NOTES 
    -------------
    This way we can compare walls in any size together 
    """
    n = normal_vector(points)
    length = np.linalg.norm(n) # the length of an arrow (Pythagoras: √(x² + y² + z²)).
    return n / length if length > 0 else n


#NOTE  the height a building is lowered by: EnergyPlus reads z as the height above the ground
def lowest_z(ring_list):
    """The lowest z over every point of several rings.
    It looks at every corner of every surface of one building 
    and gives back one number

    Parameters
    ----------
    ring_list : list
        A building's rings.

    Returns
    -------
    float
        The height a building is lowered by, so that its lowest point sits at z = 0.
    """
    lowest = None
    for ring in ring_list:
        for point in ring:
            if lowest is None or point[2] < lowest:
                lowest = float(point[2])
    return lowest

#used in Neighbours logic
def shift_z(points, move_by):
    """The same corners moved up by `move_by` metres (down when `move_by` is negative).

    x and y stay as they are. Used to lower a building to its ground, and to put a
    neighbour's faces at the right height next to it.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring of corners, in metres.
    move_by : float
        How far to move every corner along z, in metres (one number for all corners).

    Returns
    -------
    list of [x, y, z]
        New corners; the input is not changed.
    """
    moved = []
    for x, y, z in points:
        moved.append([float(x), float(y), float(z) + move_by])
    return moved


# Neighbours: a neighbour on lower ground reaches below our ground after its move (shift_z)
def above_ground(points):
    """The part of a ring at or above z = 0, the ground of the building being modelled.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring (closing point optional), e.g. a neighbour's face after its move (shift_z).

    Returns
    -------
    list of [x, y, z]
        The corners at or above z = 0, in the ring's order, plus a new corner at z = 0 where
        an edge crosses the ground; [] when the whole ring is below it.

    Notes
    -----
    One plane cut (Sutherland-Hodgman): walk the edges; keep each corner at or above z = 0,
    and add the point where an edge crosses z = 0. An underground corner is never deleted,
    just never copied. A corner exactly at z = 0 is kept once, with no extra crossing point.
    A plane cut of a convex face stays convex. EnergyPlus warns about a face below the ground
    ("CalcSurfaceCentroid: ... Surfaces have the Z coordinate < 0"); that part is inside the
    soil and casts no shadow.
    """
    corners = drop_closing_point(points)           # the corners, the repeated last one removed
    count = len(corners)
    kept = []                                      # the corners we keep, empty at the start
    for i in range(count):                         # once per edge
        corner = corners[i]                        # where this edge starts
        next_corner = corners[(i + 1) % count]     # where it ends (after the last comes the first again)
        if corner[2] >= 0:                         # corner[2] = its z: at or above the ground?
            kept.append([float(corner[0]), float(corner[1]), float(corner[2])])   # keep it; an underground corner is simply not kept
        if (corner[2] > 0 and next_corner[2] < 0) or (corner[2] < 0 and next_corner[2] > 0):
            # this edge passes THROUGH the ground: one end above, the other below
            fraction = corner[2] / (corner[2] - next_corner[2])   # how far along the edge z = 0 is
            kept.append([corner[0] + fraction * (next_corner[0] - corner[0]),
                         corner[1] + fraction * (next_corner[1] - corner[1]),
                         0.0])                     # add the point where the edge meets the ground
    return kept


# Neighbours: each building's footprint box, and the edge-to-edge distance between two boxes
def footprint_box(ring_list):
    """The footprint box of one building: the smallest rectangle around it, seen from above.

    Every building gets its own box. Distances between buildings are measured between
    these boxes (see distance_between), so each building needs only four numbers, not its
    full outline.

    Parameters
    ----------
    ring_list : list
        The building's rings (one per surface), each a sequence of (x, y, z) in metres.

    Returns
    -------
    tuple of float
        (min_x, min_y, max_x, max_y): the box's west, south, east and north edges.
        z is not used.

    Notes
    -----
    For an L- or U-shaped building, or one turned at an angle, the box also covers some
    empty ground beside it. Distances to that building can then come out a little short:
    at worst one extra neighbour, never a missed one.
    """
    x_values = []                               # one list for every x and one for every y, made ONCE
    y_values = []                               # before the loops: every surface adds to the same two
    for ring in ring_list:                      # each surface of the building
        for point in ring:                      # each corner of that surface
            x_values.append(float(point[0]))    # its x
            y_values.append(float(point[1]))    # its y (z is not used: the building seen from above)
    return min(x_values), min(y_values), max(x_values), max(y_values)   # south-west + north-east corner

# used in Neighbours logic
def distance_between(box_a, box_b):
    """The distance between two buildings seen from above, measured edge to edge.

    Parameters
    ----------
    box_a, box_b : tuple of float
        The two footprint boxes, (min_x, min_y, max_x, max_y), from footprint_box.

    Returns
    -------
    float
        The shortest distance between the two boxes, in metres:
        facing each other (they overlap along x or along y) -> wall to wall;
        diagonal -> corner to corner, sqrt(dx**2 + dy**2);
        touching or overlapping -> 0.

    Notes
    -----
    Measured between the edges, not the middle points, so a big building next to a small
    one is never counted as far away. A building is a neighbour when this distance is at
    most the neighbour limit R.
    """
    min_x_a, min_y_a, max_x_a, max_y_a = box_a
    min_x_b, min_y_b, max_x_b, max_y_b = box_b
    
    # d = √( (x₂ − x₁)² + (y₂ − y₁)² )
    dx = max(0.0, min_x_b - max_x_a, min_x_a - max_x_b)    # distance along x; 0 when they overlap in x
    dy = max(0.0, min_y_b - max_y_a, min_y_a - max_y_b)    # distance along y; 0 when they overlap in y
    return (dx * dx + dy * dy) ** 0.5  # distance = √(dx² + dy²) --> Pythagoras: sqrt(dx² + dy²)


# E+ windows have at most 4 corners: a bigger window becomes a same-area rectangle
def same_area_quad(points):
    """A window ring with more than 4 corners turned into a rectangle of the same area.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A window ring (closing point optional).

    Returns
    -------
    list of tuple
        The ring itself when it has 3 or 4 corners (or no area). Otherwise the 4 corners of a
        rectangle in the window's own plane: centred on the box around the window, with the
        window's own area, facing the same way.

    Notes
    -----
    EnergyPlus FenestrationSurface:Detailed allows 3 or 4 vertices (IDD N3, maximum 4).
    Keeping the area keeps the glass area the file states. A big window under a sloped
    edge can reach past the edge of its wall.
    """
    corners = drop_closing_point(points)
    normal = unit_normal(corners)
    if len(corners) <= 4 or float(np.linalg.norm(normal)) == 0.0:   # allowed already, or no area
        return [(float(x), float(y), float(z)) for (x, y, z) in corners]

    # 1. two directions lying flat in the window's plane: "across" (level) and "up"
    across = np.cross([0.0, 0.0, 1.0], normal)
    if float(np.linalg.norm(across)) < 1e-9:          # a flat window (skylight): use the x axis
        across = np.array([1.0, 0.0, 0.0])
    across = across / np.linalg.norm(across)
    up = np.cross(normal, across)

    # 2. how far each corner lies along "across" and "up", measured from the first corner
    start = np.array(corners[0], dtype=float)
    across_values = []
    up_values = []
    for corner in corners:
        offset = np.array(corner, dtype=float) - start
        across_values.append(float(np.dot(offset, across)))
        up_values.append(float(np.dot(offset, up)))

    # 3. the box around the window: its width, height and centre
    width = max(across_values) - min(across_values)
    height = max(up_values) - min(up_values)
    centre = start + across * (min(across_values) + width / 2) + up * (min(up_values) + height / 2)

    # 4. shrink the box about its centre until it has the window's own area
    scale = float(np.sqrt(polygon_area(corners) / (width * height)))
    half_across = across * (scale * width / 2)
    half_up = up * (scale * height / 2)
    rectangle = [centre - half_across - half_up,
                 centre + half_across - half_up,
                 centre + half_across + half_up,
                 centre - half_across + half_up]

    # 5. face the same way as the window
    if float(np.dot(unit_normal(rectangle), normal)) < 0.0:
        rectangle = list(reversed(rectangle))
    return [(float(x), float(y), float(z)) for (x, y, z) in rectangle]


# only for LoD3 windows: reverse the corners if the window faces against its wall
def face_like(points, reference_normal):
    """The ring wound so that its normal agrees with a reference normal.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A window or door ring (closing point optional).
    reference_normal : sequence of 3 floats
        The normal of the wall the window sits in.

    Returns
    -------
    (list of tuple, numpy.ndarray)
        The ring (reversed only if it faced the other way) and its unit normal.

    Notes
    -----
    A window lies inside its wall and must face the same way: EnergyPlus reads every polygon
    as counter-clockwise seen from OUTSIDE (GlobalGeometryRules), and a window facing against
    its wall crashes EnergyPlus.
    """
    pts = drop_closing_point(points)
    n = unit_normal(pts)
    if float(np.dot(n, np.asarray(reference_normal, dtype=float))) < 0.0:
        pts = list(reversed(pts))
        n = -n
    return pts, n


# left or right? shared by is_convex, holds and the convex cut
def _turn(first, second, normal):
    """How far direction `second` turns to the LEFT of direction `first`, seen from the normal's side.

    Parameters
    ----------
    first, second : numpy array (3,)
        Two directions in the ring's plane, e.g. two edges, or an edge and a corner-to-point line.
    normal : numpy array (3,)
        The ring's unit normal (unit_normal).

    Returns
    -------
    float
        Above 0: left. Below 0: right. 0: straight on.
    """
    return float(np.dot(np.cross(first, second), normal))


# Used by model/convex.py: which outside faces must be cut into convex pieces
def is_convex(points):
    """True when the ring has no dent (no corner pointing into the shape).

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring (closing point optional).

    Returns
    -------
    bool
        True = convex: walking around the ring, every corner turns the same way
        (a rectangle, a triangle, a gable wall). False = concave: at least one corner
        turns the other way, into the shape (an L-shaped roof). Corners on one straight
        line count as convex.

    Notes
    -----
    EnergyPlus casts shadows only with convex faces, and a LoD2 window drawn by shrinking its
    surface stays inside it only when the surface is convex: model/convex.py cuts every dented
    outside face into convex pieces (convex_pieces).
    """
    normal = unit_normal(points)
    corners = [np.array(p, dtype=float) for p in drop_closing_point(points)]
    return _first_dent(corners, normal) is None


# Used for LoD3 windows on a wall written as several polygons: which part holds the window?
def holds(outline, points):
    """True when every point lies inside a convex outline, its edges included.

    Parameters
    ----------
    outline : sequence of (x, y, z)
        A convex ring (closing point optional), e.g. one part of a wall.
    points : sequence of (x, y, z)
        Points in the outline's plane, e.g. a window's corners.

    Returns
    -------
    bool
        False when a point lies outside one edge of the outline.

    Notes
    -----
    Walking around a ring in its own order, the inside is always on the LEFT of every edge
    (seen from the side the normal points to):

        D <------- C
        |          ^      p: left of all 4 edges   -> inside
        |    p     |      q: right of edge B -> C  -> outside
        v          |
        A -------> B   q

    This holds only for a ring with no dent: for a dented outline a point inside can still be
    reported outside.
    """
    normal = unit_normal(outline)
    corners = drop_closing_point(outline)
    count = len(corners)
    for i in range(count):
        a = np.array(corners[i])
        b = np.array(corners[(i + 1) % count])
        for point in points:
            if _turn(b - a, np.array(point) - a, normal) < -1e-9:   # right of this edge: outside
                return False
    return True


# The convex cut (model/convex.py): find a dent, cut there, repeat until no piece has a dent
def _first_dent(corners, normal):
    """The index of the first corner that turns RIGHT, into the shape.

    Parameters
    ----------
    corners : list of numpy array (3,)
        A ring's corners in its own order, the closing point dropped.
    normal : numpy array (3,)
        The ring's unit normal (unit_normal).

    Returns
    -------
    int or None
        The index of the first dent corner; None when the ring has no dent (convex). A corner
        on a straight line is not a dent.
    """
    count = len(corners)
    for i in range(count):
        incoming = corners[i] - corners[i - 1] #  the step it took to arrive at the corner
        outgoing = corners[(i + 1) % count] - corners[i] # the step it takes to leave
        if _turn(incoming, outgoing, normal) < -1e-9:      # turns right: a dent
            return i  # → this corner is a dent
    return None


def _clean_ring(corners, normal):
    """The ring without repeated corners and without corners on a straight line.

    Parameters
    ----------
    corners : list of numpy array (3,)
        A ring's corners, e.g. one side of a cut.
    normal : numpy array (3,)
        The ring's unit normal.

    Returns
    -------
    list of numpy array (3,)
        The same outline, every corner a real corner (a cut can end on an existing corner, or
        leave a corner in the middle of a straight edge).
    """
    unique = []
    for corner in corners:
        if not unique or np.linalg.norm(corner - unique[-1]) > 1e-6:
            unique.append(corner)
    if len(unique) > 1 and np.linalg.norm(unique[0] - unique[-1]) <= 1e-6:
        unique.pop()                                       # the last one repeats the first
    kept = []
    for i in range(len(unique)):
        incoming = unique[i] - unique[i - 1]
        outgoing = unique[(i + 1) % len(unique)] - unique[i]
        if abs(_turn(incoming, outgoing, normal)) > 1e-9:  # a real corner, not a straight line
            kept.append(unique[i])
    return kept


def _cut_at(corners, dent, normal):
    """The ring cut in two at its dent corner, along the SHORTER of its two possible cuts.

    Parameters
    ----------
    corners : list of numpy array (3,)
        A ring's corners in its own order.
    dent : int
        The index of a dent corner (_first_dent).
    normal : numpy array (3,)
        The ring's unit normal.

    Returns
    -------
    tuple of list
        The two halves, each a list of corners in the ring's own order (so both face the same
        way as the ring), cleaned by _clean_ring.

    Notes
    -----
    1. Turn the list so the dent is the first corner: no wrapping around is needed after.
    2. Two ways to cut, each continuing an edge that meets at the dent: walk ON the way the
       ring arrived at the dent, or walk BACK the way it would leave.
    3. Walk each way until it meets another edge; keep the nearest meeting point. Where the
       walk meets an edge's line: dent + distance * direction = edge start + position * edge;
       _turn (two cross products) gives `distance` (metres) and `position` (0 = the edge's
       start, 1 = its end).
    4. The two halves: from the dent up to the hit edge, and from the hit point back to the dent.
    """
    # 1. the corners, starting at the dent
    from_dent = corners[dent:] + corners[:dent]
    dent_corner = from_dent[0]                                     # where the cut starts

    # 2. the two ways to cut: walk ON the way we arrived, or walk BACK the way we would leave
    cut_directions = [dent_corner - from_dent[-1], dent_corner - from_dent[1]]

    # 3. walk each way until it meets an edge; keep the nearest meeting point
    shortest_distance = None
    hit_edge = None
    hit_point = None
    for direction in cut_directions:
        unit_direction = direction / np.linalg.norm(direction)     # 1 m long: distances in metres
        for i in range(1, len(from_dent) - 1):                     # every edge except the 2 at the dent
            edge_start = from_dent[i]
            edge = from_dent[i + 1] - edge_start
            crossing = _turn(unit_direction, edge, normal)
            if abs(crossing) < 1e-9:
                continue                                           # parallel: they never meet
            distance = _turn(edge_start - dent_corner, edge, normal) / crossing
            position = _turn(edge_start - dent_corner, unit_direction, normal) / crossing
            if distance <= 1e-9 or position < -1e-9 or position > 1 + 1e-9:
                continue                                           # behind us, or past the edge's ends
            if shortest_distance is None or distance < shortest_distance - 1e-9:
                shortest_distance = distance
                hit_edge = i
                hit_point = dent_corner + distance * unit_direction

    # 4. the two halves: the dent ... up to the hit edge, and the hit point ... back to the dent
    first_half = from_dent[:hit_edge + 1] + [hit_point]
    second_half = [hit_point] + from_dent[hit_edge + 1:] + [dent_corner]
    return _clean_ring(first_half, normal), _clean_ring(second_half, normal)


def convex_pieces(points):
    """A dented ring cut into convex pieces that cover it exactly.

    Parameters
    ----------
    points : sequence of (x, y, z)
        A ring with at least one dent (closing point optional).

    Returns
    -------
    list of list
        The pieces, each a list of [x, y, z] corners in the ring's own order (so each piece
        faces the same way as the ring), always in the same order for the same ring.

    Notes
    -----
    Cut at the first dent (_cut_at), then cut each side again until no piece has a dent.
    EnergyPlus Engineering Reference, Shading Module: "only convex shading surfaces are
    currently supported by EnergyPlus".
    """
    normal = unit_normal(points)
    waiting = [[np.array(p, dtype=float) for p in drop_closing_point(points)]]
    pieces = []
    while waiting:
        corners = waiting.pop(0)
        dent = _first_dent(corners, normal)
        if dent is None:                                   # no dent left: a finished piece
            pieces.append([[float(x), float(y), float(z)] for x, y, z in corners])
            continue
        first, second = _cut_at(corners, dent, normal)
        waiting.append(first)
        waiting.append(second)
    return pieces


# NOTE multizone: finds the face on the other side of a face between zones (stacked or
# side by side) when the file has no relatedTo — the second way to find the pair.
def same_corners(points_a, points_b):
    """True when two rings have the same corner points, in any order.

    Parameters
    ----------
    points_a, points_b : sequence of (x, y, z)
        Two rings (closing point optional).

    Returns
    -------
    bool
        True when both rings have exactly the same corners, compared to the millimetre,
        whatever their order or starting corner.

    Notes
    -----
    Each zone writes its own face of a shared wall or slab, pointing out of its own zone, so
    the two faces have the same corners in opposite order (CityGML 2.0 / GML3 ring
    orientation). Sorting removes the order; rounding to the millimetre removes tiny
    floating-point differences.
    """
    corners_a = []
    for x, y, z in drop_closing_point(points_a):
        corners_a.append((round(x, 3), round(y, 3), round(z, 3)))
    corners_b = []
    for x, y, z in drop_closing_point(points_b):
        corners_b.append((round(x, 3), round(y, 3), round(z, 3)))
    return sorted(corners_a) == sorted(corners_b)
