from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd

from ._tree_phenology import CLASSES, reference_rgb
from ._tree_shapes import GROUPS, TRUNK_RGB, prototype

SRS = "EPSG:32632"
HEADER = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
    'xmlns:veg="http://www.opengis.net/citygml/vegetation/2.0" '
    'xmlns:app="http://www.opengis.net/citygml/appearance/2.0" '
    'xmlns:gen="http://www.opengis.net/citygml/generics/2.0" '
    'xmlns:gml="http://www.opengis.net/gml" '
    'xmlns:xlink="http://www.w3.org/1999/xlink">'
)


def _attr(name: str, value) -> str:
    return f'<gen:stringAttribute name="{name}"><gen:value>{escape(str(value))}</gen:value></gen:stringAttribute>'


def _poly_xml(pid: str, points: list[tuple]) -> str:
    coords = " ".join(f"{x:.4f} {y:.4f} {z:.4f}" for x, y, z in points + [points[0]])
    return (f'<gml:surfaceMember><gml:Polygon gml:id="{pid}"><gml:exterior><gml:LinearRing>'
            f'<gml:posList srsDimension="3">{coords}</gml:posList>'
            "</gml:LinearRing></gml:exterior></gml:Polygon></gml:surfaceMember>")


def _prototype_xml(proto_id: str, group: str) -> tuple[str, list[str], list[str]]:
    trunk, crown = prototype(group)
    trunk_ids = [f"{proto_id}_t{i}" for i in range(len(trunk))]
    crown_ids = [f"{proto_id}_c{i}" for i in range(len(crown))]
    body = "".join(_poly_xml(i, p) for i, p in zip(trunk_ids + crown_ids, trunk + crown))
    return f'<gml:MultiSurface gml:id="{proto_id}">{body}</gml:MultiSurface>', trunk_ids, crown_ids


def _material_xml(material_id: str, rgb, targets: list[str]) -> str:
    tg = "".join(f"<app:target>#{t}</app:target>" for t in targets)
    return (f'<app:surfaceDataMember><app:X3DMaterial gml:id="{material_id}">'
            "<app:ambientIntensity>0.4</app:ambientIntensity>"
            f"<app:diffuseColor>{rgb[0]:.4f} {rgb[1]:.4f} {rgb[2]:.4f}</app:diffuseColor>"
            "<app:specularColor>0 0 0</app:specularColor>"
            f"{tg}</app:X3DMaterial></app:surfaceDataMember>")


def write_trees_citygml(trees: pd.DataFrame, path: str | Path, model_name: str = "torino_v2_trees") -> int:
    """Write trees as CityGML 2.0 `veg:SolitaryVegetationObject` with LoD2 implicit geometry.

    One low-poly prototype per (shape group, colour class) in use, `proto_<group>__<class>`, written
    inline once and referenced by xlink after that; each tree scales it by its crown diameter (x, y)
    and height (z) at its DTM ground point. Crowns use `mat_leaf_<class>` (the class's summer
    colour), trunks `mat_trunk`, in one global appearance `tree_materials`: the same ids the tree
    Dynamizers recolour on 3DCityDB. Needs the columns added by classify_tree_shapes,
    assign_tree_colour_classes, estimate_tree_dimensions and add_tree_ground_height.
    Returns the number of trees written.
    """
    output = Path(path)
    written: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
    hmax = float(trees["tree_height_m"].max())
    with output.open("w", encoding="utf-8") as handle:
        handle.write(HEADER)
        handle.write(f"<gml:name>{escape(model_name)}</gml:name>")
        handle.write(
            f'<gml:boundedBy><gml:Envelope srsName="{SRS}" srsDimension="3">'
            f"<gml:lowerCorner>{trees.x_32632.min() - 15:.4f} {trees.y_32632.min() - 15:.4f} {trees.ground_z.min() - 1:.4f}</gml:lowerCorner>"
            f"<gml:upperCorner>{trees.x_32632.max() + 15:.4f} {trees.y_32632.max() + 15:.4f} {trees.ground_z.max() + hmax:.4f}</gml:upperCorner>"
            "</gml:Envelope></gml:boundedBy>\n"
        )
        for tree in trees.itertuples(index=False):
            group, colour = tree.shape_group, tree.crown_colour_class
            proto_id = f"proto_{group}__{colour}"
            if (group, colour) in written:
                geometry = f'<core:relativeGMLGeometry xlink:href="#{proto_id}"/>'
            else:
                xml, trunk_ids, crown_ids = _prototype_xml(proto_id, group)
                written[(group, colour)] = (trunk_ids, crown_ids)
                geometry = f"<core:relativeGMLGeometry>{xml}</core:relativeGMLGeometry>"
            species = tree.descr_specie.strip() if isinstance(tree.descr_specie, str) and tree.descr_specie.strip() else None
            name = escape(species) if species else "unknown species"
            parts = [
                f'<core:cityObjectMember><veg:SolitaryVegetationObject gml:id="tree_{int(tree.id_posto_pianta)}">',
                f"<gml:name>{name}</gml:name>",
                _attr("id_posto_pianta", int(tree.id_posto_pianta)),
                _attr("shape_group", group),
                _attr("crown_colour_class", colour),
                _attr("age_class", tree.descr_eta) if isinstance(tree.descr_eta, str) and tree.descr_eta else "",
                _attr("site", tree.descr_ambito) if isinstance(tree.descr_ambito, str) and tree.descr_ambito else "",
                _attr("dimension_source", tree.dimension_source),
                _attr("ground_height_source", tree.ground_height_source),
                f"<veg:class>{GROUPS[group]['cls']}</veg:class>",
                f"<veg:species>{name}</veg:species>" if species else "",
                f'<veg:height uom="m">{tree.tree_height_m:.2f}</veg:height>',
                f'<veg:crownDiameter uom="m">{tree.crown_diameter_m:.2f}</veg:crownDiameter>',
                "<veg:lod2ImplicitRepresentation><core:ImplicitGeometry>",
                f"<core:transformationMatrix>{tree.crown_diameter_m:.2f} 0 0 0 0 {tree.crown_diameter_m:.2f} 0 0 "
                f"0 0 {tree.tree_height_m:.2f} 0 0 0 0 1</core:transformationMatrix>",
                geometry,
                f'<core:referencePoint><gml:Point srsName="{SRS}" srsDimension="3">'
                f"<gml:pos>{tree.x_32632:.3f} {tree.y_32632:.3f} {tree.ground_z:.2f}</gml:pos></gml:Point></core:referencePoint>",
                "</core:ImplicitGeometry></veg:lod2ImplicitRepresentation>",
                "</veg:SolitaryVegetationObject></core:cityObjectMember>\n",
            ]
            handle.write("".join(parts))
        handle.write('<app:appearanceMember><app:Appearance gml:id="tree_materials">')
        trunk_targets = [t for trunk_ids, _ in written.values() for t in trunk_ids]
        handle.write(_material_xml("mat_trunk", TRUNK_RGB, trunk_targets))
        for colour in sorted({colour for _, colour in written}):
            crown_targets = [t for (_, c), (_, crown_ids) in written.items() if c == colour for t in crown_ids]
            handle.write(_material_xml(f"mat_leaf_{colour}", reference_rgb(CLASSES[colour]), crown_targets))
        handle.write("</app:Appearance></app:appearanceMember>\n</core:CityModel>\n")
    return len(trees)
