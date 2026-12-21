import numpy as np
import pandas as pd
import plotly.graph_objects as go
import shapely

from ._street_lamps import _box, prototype as lamp_prototype, rotation_matrix
from ._transit import MODE_COLOURS, VEHICLE_HEIGHT_M, VEHICLE_WIDTH_M
from ._tree_shapes import TRUNK_RGB, prototype

FACADE_COLOURS = {"exposed_opening": "#2E86C1", "exposed_opaque": "#E8DCC8", "party": "#7F8C8D"}
FACADE_NAMES = {"exposed_opening": "window", "exposed_opaque": "wall", "party": "party wall"}
ROOF_COLOURS = {"gable": "#C0392B", "gable_end": "#E8DCC8", "flat": "#95A5A6"}
TRUNK_HEX = "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in TRUNK_RGB))


class _Mesh:
    def __init__(self):
        self.xyz, self.ijk, self.colour = [], [], []
        self.n = 0

    def add(self, points: np.ndarray, triangles, colour=None):
        self.xyz.append(points)
        self.ijk.append(np.asarray(triangles) + self.n)
        if colour is not None:
            self.colour.extend([colour] * len(triangles))
        self.n += len(points)

    def trace(self, name: str, colour: str | None = None) -> go.Mesh3d | None:
        if not self.xyz:
            return None
        xyz, ijk = np.vstack(self.xyz), np.vstack(self.ijk)
        style = {"color": colour} if colour else {"facecolor": self.colour}
        return go.Mesh3d(x=xyz[:, 0], y=xyz[:, 1], z=xyz[:, 2], i=ijk[:, 0], j=ijk[:, 1], k=ijk[:, 2],
                         name=name, showlegend=True, flatshading=True, hoverinfo="name", **style)


def _fan(n: int) -> list[tuple[int, int, int]]:
    return [(0, k, k + 1) for k in range(1, n - 1)]


def _add_polygon(mesh: _Mesh, polygon, origin: np.ndarray, colour=None):
    ring = shapely.get_coordinates(polygon.exterior, include_z=True)[:-1] - origin
    if len(polygon.interiors) == 0 and len(ring) <= 4:
        mesh.add(ring, _fan(len(ring)), colour)
        return
    # flat polygon with holes or many corners: constrained triangulation in plan, z of the ring
    z = float(ring[:, 2].mean())
    for triangle in shapely.get_parts(shapely.constrained_delaunay_triangles(shapely.force_2d(polygon))):
        xy = shapely.get_coordinates(triangle)[:-1] - origin[:2]
        mesh.add(np.column_stack([xy, np.full(3, z)]), [(0, 1, 2)], colour)


def plot_block_3d(
    facades: pd.DataFrame,
    roofs: pd.DataFrame | None = None,
    trees: pd.DataFrame | None = None,
    centre_building_id=None,
    radius_m: float = 60.0,
    title: str | None = None,
    window_hex: pd.Series | None = None,
    lamps: pd.DataFrame | None = None,
    lamps_on: bool = False,
    transit: dict | None = None,
    vehicles: pd.DataFrame | None = None,
) -> go.Figure:
    """Interactive 3D view of the buildings around one building: facade pieces, roofs, trees and lamps.

    `facades` from `generate_facade_openings` (windows, walls, party walls), `roofs` from
    `build_rectangle_roofs`, `trees` with the tree columns (crowns use `crown_hex` when
    `tree_crown_colours_on` was applied, else the summer colour). `window_hex` (building_id -> colour,
    `window_states_at`) colours each building's windows for one moment; `lamps` (with ground_z) are
    drawn with lit heads when `lamps_on`. `transit` (`drape_transit_network`) adds the route curves
    in their mode's colour (the metro's at rail level) and `vehicles` (`scheduled_vehicle_positions` or
    `fetch_live_vehicle_positions`) draws each bus, tram or metro train as a box of its length along its
    heading. Everything within `radius_m` of the centre building is drawn; heights are kept, shifted
    to the lowest ground.
    """
    if centre_building_id is None:
        centre_building_id = facades["building_id"].iloc[0]
    centre = shapely.centroid(shapely.union_all(
        facades.loc[facades["building_id"].eq(centre_building_id), "line_2d"].to_numpy()
    ))
    near = shapely.distance(shapely.centroid(facades["line_2d"].to_numpy()), centre) <= radius_m
    block_ids = set(facades.loc[near, "building_id"])
    portion = facades.loc[facades["building_id"].isin(block_ids)]
    origin = np.array([centre.x, centre.y, float(portion["z_bottom"].min())])

    figure = go.Figure()
    for wall_class, colour in FACADE_COLOURS.items():
        mesh = _Mesh()
        pieces = portion.loc[portion["wall_class"].eq(wall_class)]
        per_building = wall_class == "exposed_opening" and window_hex is not None
        colours = pieces["building_id"].map(window_hex).fillna(colour) if per_building else [None] * len(pieces)
        for polygon, face_colour in zip(pieces.geometry, colours):
            _add_polygon(mesh, polygon, origin, face_colour)
        if (trace := mesh.trace(FACADE_NAMES[wall_class], None if per_building else colour)) is not None:
            figure.add_trace(trace)

    if roofs is not None:
        block_roofs = roofs.loc[roofs["building_id"].isin(block_ids)]
        for roof_type, colour in ROOF_COLOURS.items():
            mesh = _Mesh()
            for polygon in block_roofs.loc[block_roofs["roof_type"].eq(roof_type)].geometry:
                _add_polygon(mesh, polygon, origin)
            if (trace := mesh.trace(f"roof: {roof_type}", colour)) is not None:
                figure.add_trace(trace)

    if trees is not None and len(trees):
        distance = np.hypot(trees["x_32632"].to_numpy() - centre.x, trees["y_32632"].to_numpy() - centre.y)
        nearby = trees.loc[distance <= radius_m]
        colour_column = "crown_hex" if "crown_hex" in nearby.columns else "crown_summer_hex"
        trunks, crowns = _Mesh(), _Mesh()
        shapes = {}
        for tree in nearby.itertuples(index=False):
            if tree.shape_group not in shapes:
                shapes[tree.shape_group] = prototype(tree.shape_group)
            scale = np.array([tree.crown_diameter_m, tree.crown_diameter_m, tree.tree_height_m])
            base = np.array([tree.x_32632, tree.y_32632, tree.ground_z]) - origin
            trunk, crown = shapes[tree.shape_group]
            for face in trunk:
                trunks.add(np.asarray(face) * scale + base, _fan(len(face)))
            for face in crown:
                crowns.add(np.asarray(face) * scale + base, _fan(len(face)), getattr(tree, colour_column))
        for trace in (trunks.trace("tree trunks", TRUNK_HEX), crowns.trace("tree crowns")):
            if trace is not None:
                figure.add_trace(trace)

    if lamps is not None and len(lamps):
        distance = np.hypot(lamps["x_32632"].to_numpy() - centre.x, lamps["y_32632"].to_numpy() - centre.y)
        poles, heads = _Mesh(), _Mesh()
        for lamp in lamps.loc[distance <= radius_m].itertuples(index=False):
            parts = lamp_prototype(lamp.mount, float(lamp.height_m))
            turn = np.array(rotation_matrix(lamp.azimuth_deg)).reshape(4, 4)[:3, :3]
            base = np.array([lamp.x_32632, lamp.y_32632, lamp.ground_z]) - origin
            for face in parts["pole"]:
                poles.add(np.asarray(face) @ turn.T + base, _fan(len(face)))
            for face in parts["head"]:
                heads.add(np.asarray(face) @ turn.T + base, _fan(len(face)))
        for trace in (poles.trace("lamp poles", "#3a3d42"),
                      heads.trace("lamp heads (on)" if lamps_on else "lamp heads (off)", "#ffdb99" if lamps_on else "#d9d9d1")):
            if trace is not None:
                figure.add_trace(trace)

    if transit is not None:
        for mode, colour in MODE_COLOURS.items():
            xs, ys, zs = [], [], []
            for curves in transit["routes"].loc[transit["routes"]["mode"].eq(mode), "curve_3d"]:
                for curve in curves:
                    near_centre = np.hypot(curve[:, 0] - centre.x, curve[:, 1] - centre.y) <= radius_m
                    if near_centre.sum() < 2:
                        continue
                    part = curve[near_centre] - origin
                    xs += list(part[:, 0]) + [None]
                    ys += list(part[:, 1]) + [None]
                    zs += list(part[:, 2]) + [None]
            if xs:
                figure.add_trace(go.Scatter3d(x=xs, y=ys, z=zs, mode="lines", line=dict(color=colour, width=4),
                                              name=f"{mode} routes", hoverinfo="name"))

    if vehicles is not None and len(vehicles):
        distance = np.hypot(vehicles["x"].to_numpy() - centre.x, vehicles["y"].to_numpy() - centre.y)
        for mode, group in vehicles.loc[distance <= radius_m].groupby("mode"):
            mesh = _Mesh()
            for v in group.itertuples(index=False):
                half_l, half_w = v.length_m / 2, VEHICLE_WIDTH_M.get(mode, 2.5) / 2
                theta = np.radians(90.0 - (v.heading_deg if v.heading_deg == v.heading_deg else 0.0))
                turn = np.array([[np.cos(theta), -np.sin(theta), 0], [np.sin(theta), np.cos(theta), 0], [0, 0, 1]])
                base = np.array([v.x, v.y, v.z]) - origin
                for face in _box(-half_l, half_l, -half_w, half_w, 0.0, VEHICLE_HEIGHT_M.get(mode, 3.2)):
                    mesh.add(np.asarray(face) @ turn.T + base, _fan(len(face)))
            if (trace := mesh.trace(f"{mode} vehicles", MODE_COLOURS.get(mode, "#444"))) is not None:
                figure.add_trace(trace)

    figure.update_layout(
        scene=dict(aspectmode="data", xaxis_title="x (m)", yaxis_title="y (m)", zaxis_title="z (m)"),
        margin=dict(l=0, r=0, t=40, b=0),
        legend_title_text="layer",
        title=title or f"{len(block_ids)} buildings within {radius_m:.0f} m of building {centre_building_id}",
    )
    return figure
