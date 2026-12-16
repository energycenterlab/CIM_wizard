"""Repositories: the multi-table work behind one call (load a building with its energy data, store a
validated BuildingIn, find objects in a bounding box, delete through the 3DCityDB functions).

Writes need a 3DCityDB 4.x whose ADEs were installed with the 3DCityDB ADE Manager: deletes call
`citydb.del_cityobject(bigint[], 0)`, which the ADE Manager extends to the ADE tables.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Generic, TypeVar

from sqlalchemy import Select, bindparam, func, select, text
from sqlalchemy.orm import Session, selectinload

from citydb_orm.models import (
    Building,
    CityObject,
    CityObjectGenericAttrib,
    DymCityObject,
    DymDynamizer,
    DymSensorConnection,
    Ng3Building,
    Ng3Opening,
    Ng3ThematicSurface,
    Opening,
    OpeningToThemSurface,
    SurfaceGeometry,
    ThematicSurface,
)
from citydb_orm.models import extras as _extras  # noqa: F401  (view-only helpers used by the loaders)
from citydb_orm.schemas.building import BoundarySurfaceIn, BuildingIn, BuildingOut, DynamizerIn, OpeningIn
from citydb_orm.schemas.geometry import to_ewkt
from citydb_orm.snapshot import SRID

T = TypeVar("T", bound=CityObject)


class CityObjectRepository(Generic[T]):
    """Queries shared by every CityObject class."""

    model: type[T] = CityObject  # type: ignore[assignment]

    def __init__(self, session: Session, model: type[T] | None = None) -> None:
        self.session = session
        if model is not None:
            self.model = model

    def get(self, id: int) -> T | None:
        return self.session.get(self.model, id)

    def by_gmlid(self, gmlid: str) -> T | None:
        return self.session.scalars(self._select().where(self.model.gmlid == gmlid).limit(1)).first()

    def within(self, bbox: tuple[float, float, float, float], srid: int = SRID, limit: int | None = 1000) -> list[T]:
        """Objects whose envelope intersects the 2D box (xmin, ymin, xmax, ymax) given in `srid`."""
        box = func.ST_MakeEnvelope(*bbox, srid)
        if srid != SRID:
            box = func.ST_Transform(box, SRID)
        q = self._select().where(self.model.envelope.op("&&")(box)).order_by(self.model.id)
        return list(self.session.scalars(q.limit(limit) if limit else q))

    def update_envelope(self, id: int) -> None:
        """Recompute cityobject.envelope from the stored geometry (citydb.env_cityobject)."""
        self.session.flush()
        self.session.execute(text("select citydb.env_cityobject(:id, 1, 0)"), {"id": id})
        self.session.expire_all()

    def delete(self, ids: int | Iterable[int]) -> list[int]:
        """Delete objects and everything they own with citydb.del_cityobject; returns the deleted ids.
        Pending changes are flushed first, and every object is then detached from the session."""
        ids = [ids] if isinstance(ids, int) else list(ids)
        self.session.flush()
        q = text("select citydb.del_cityobject(:ids, 0)").bindparams(bindparam("ids", type_=_bigint_array()))
        deleted = list(self.session.scalars(q, {"ids": ids}))
        # the function also removed owned rows (surfaces, geometry, ADE rows) the session may hold
        self.session.expunge_all()
        return deleted

    def _select(self) -> Select:
        return select(self.model)


class BuildingRepository(CityObjectRepository[Building]):
    model = Building

    LOAD = (
        selectinload(Building.ng3_building),
        selectinload(Building.generic_attributes),
        selectinload(Building.dynamizer_list).selectinload(DymDynamizer.linktosensor),
        selectinload(Building.boundary_surfaces).selectinload(ThematicSurface.ng3_thematic_surface),
        selectinload(Building.boundary_surfaces).selectinload(ThematicSurface.lod2_multi_surface)
        .selectinload(SurfaceGeometry.root_members),
        selectinload(Building.boundary_surfaces).selectinload(ThematicSurface.openings)
        .selectinload(Opening.ng3_opening),
        selectinload(Building.building_parts),
    )

    def _select(self) -> Select:
        return select(Building).options(*self.LOAD)

    def get(self, id: int) -> Building | None:
        return self.session.scalars(self._select().where(Building.id == id)).first()

    def read(self, id: int) -> BuildingOut | None:
        b = self.get(id)
        return BuildingOut.model_validate(b) if b is not None else None

    # ------------------------------------------------------------------------------------------- writes
    def add(self, doc: BuildingIn, *, envelope: bool = True) -> Building:
        """Store a validated building document; returns the flushed Building (ids assigned)."""
        b = self._building(doc, parent=None)
        self.session.add(b)
        self.session.flush()
        if b.building_root_id is None:            # the importer's convention: a root points to itself
            b.building_root_id = b.id
        self._geometry_and_links(doc, b)
        self.session.flush()
        if envelope:
            for part in [b, *b.building_parts]:
                self.update_envelope(part.id)
        return b

    def upsert(self, doc: BuildingIn) -> Building:
        """Replace the building with the same gmlid (deleted with del_cityobject), or add it."""
        if not doc.gmlid:
            raise ValueError("upsert needs a gmlid")
        old = self.by_gmlid(doc.gmlid)
        if old is not None:
            self.delete(old.id)
        return self.add(doc)

    def _building(self, doc: BuildingIn, parent: Building | None) -> Building:
        b = Building(**doc.orm_values(Building))
        if parent is not None:
            b.building_parent = parent
            b.building_root = parent.building_root or parent
        if doc.energy is not None:
            b.ng3_building = Ng3Building(**doc.energy.orm_values(Ng3Building))
        for ga in doc.generic_attributes:
            b.generic_attributes.append(CityObjectGenericAttrib(**ga.columns()))
        for s in doc.boundary_surfaces:
            b.boundary_surfaces.append(self._surface(s))
        for d in doc.dynamizers:
            add_dynamizer(b, d)
        for part in doc.building_parts:
            self._building(part, parent=b)        # building_parent= adds it to b.building_parts
        return b

    def _surface(self, doc: BoundarySurfaceIn) -> ThematicSurface:
        s = ThematicSurface(**doc.orm_values(ThematicSurface))
        if doc.energy is not None:
            s.ng3_thematic_surface = Ng3ThematicSurface(**doc.energy.orm_values(Ng3ThematicSurface))
        return s

    def _opening(self, doc: OpeningIn) -> Opening:
        o = Opening(**doc.orm_values(Opening))
        if doc.energy is not None:
            o.ng3_opening = Ng3Opening(**doc.energy.orm_values(Ng3Opening))
        return o

    def _geometry_and_links(self, doc: BuildingIn, b: Building) -> None:
        # surfaces were appended in document order, and building parts likewise
        for sdoc, s in zip(doc.boundary_surfaces, b.boundary_surfaces, strict=True):
            if sdoc.lod2_polygons:
                s.lod2_multi_surface = multi_surface(self.session, sdoc.lod2_polygons, cityobject_id=s.id)
            for odoc in sdoc.openings:
                o = self._opening(odoc)
                self.session.add(o)
                self.session.flush()
                if odoc.lod3_polygons:
                    o.lod3_multi_surface = multi_surface(self.session, odoc.lod3_polygons, cityobject_id=o.id)
                self.session.add(OpeningToThemSurface(opening_id=o.id, thematic_surface_id=s.id))
        for pdoc, p in zip(doc.building_parts, b.building_parts, strict=True):
            self._geometry_and_links(pdoc, p)


def add_dynamizer(obj: CityObject, doc: DynamizerIn) -> DymDynamizer:
    """Attach a Dynamizer to any city object (creates the dym_cityobject hook row when missing)."""
    if obj.dym_cityobject is None:
        obj.dym_cityobject = DymCityObject()
    d = DymDynamizer(**doc.orm_values(DymDynamizer))
    if doc.sensor is not None:
        d.linktosensor = DymSensorConnection(**doc.sensor.orm_values(DymSensorConnection))
    obj.dym_cityobject.dynamizers.append(d)
    return d


def multi_surface(session: Session, polygons: Sequence[str], *, cityobject_id: int | None = None,
                  gmlid: str | None = None) -> SurfaceGeometry:
    """A MultiSurface in surface_geometry: one root row (no geometry) and one row per polygon, as the
    3DCityDB importer writes it. Returns the flushed root."""
    root = SurfaceGeometry(gmlid=gmlid, is_solid=False, is_composite=False, is_triangulated=False,
                           is_xlink=False, is_reverse=False, cityobject_id=cityobject_id)
    session.add(root)
    session.flush()
    root.root_id = root.id
    for poly in polygons:
        session.add(SurfaceGeometry(parent_id=root.id, root_id=root.id, geometry=to_ewkt(poly), is_solid=False,
                                    is_composite=False, is_triangulated=False, is_xlink=False, is_reverse=False,
                                    cityobject_id=cityobject_id))
    session.flush()
    return root


def _bigint_array():
    from sqlalchemy import BigInteger
    from sqlalchemy.dialects.postgresql import ARRAY

    return ARRAY(BigInteger)
