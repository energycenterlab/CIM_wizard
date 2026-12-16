"""Hand-written read helpers on top of the generated mapping (view-only: writes go through the generated
relationships, so nothing here can conflict with them)."""

from __future__ import annotations

from sqlalchemy import and_
from sqlalchemy.orm import relationship

from citydb_orm.models._generated import (
    CityObject,
    DymDynamizer,
    Opening,
    SurfaceGeometry,
    ThematicSurface,
    t_cityobject,
    t_dym_dynamizer,
    t_opening,
    t_opening_to_them_surface,
    t_surface_geometry,
    t_thematic_surface,
)

# Dynamizers of a city object, without going through the dym_cityobject hook row.
CityObject.dynamizer_list = relationship(
    DymDynamizer,
    primaryjoin=lambda: t_dym_dynamizer.c.cityobject_dynamizers_id == t_cityobject.c.id,
    foreign_keys=lambda: [t_dym_dynamizer.c.cityobject_dynamizers_id],
    viewonly=True,
    order_by=lambda: t_dym_dynamizer.c.id,
)

# Openings of a boundary surface, through opening_to_them_surface.
ThematicSurface.openings = relationship(
    Opening,
    secondary=lambda: t_opening_to_them_surface,
    primaryjoin=lambda: t_opening_to_them_surface.c.thematic_surface_id == t_thematic_surface.c.id,
    secondaryjoin=lambda: t_opening_to_them_surface.c.opening_id == t_opening.c.id,
    viewonly=True,
    order_by=lambda: t_opening.c.id,
)

# Every geometry under a surface_geometry root (the root included), in id order.
SurfaceGeometry.root_members = relationship(
    SurfaceGeometry,
    primaryjoin=lambda: and_(t_surface_geometry.c.root_id == t_surface_geometry.c.id),
    remote_side=lambda: [t_surface_geometry.c.root_id],
    foreign_keys=lambda: [t_surface_geometry.c.root_id],
    viewonly=True,
    order_by=lambda: t_surface_geometry.c.id,
)


def _polygons(self: SurfaceGeometry) -> list:
    """The leaf geometries (WKBElement) of this root, e.g. the polygons of a MultiSurface."""
    return [g.geometry for g in self.root_members if g.geometry is not None]


SurfaceGeometry.polygons = property(_polygons)
