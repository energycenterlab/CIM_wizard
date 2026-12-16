"""Vertical slice: a building with its Energy ADE attributes, boundary surfaces, openings, generic
attributes and Dynamizers, as one input document (BuildingIn) and one output document (BuildingOut).

    BuildingIn.model_validate(payload)          -> checked input (shape, lengths, domain rules)
    BuildingRepository(session).add(building_in) -> rows in cityobject, building, ng3_building, thematic_surface,
                                                    ng3_thematic_surface, opening, ..., dym_dynamizer
    BuildingOut.model_validate(orm_building)    -> the same document read back
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from citydb_orm.schemas._generated import (
    BuildingCreate,
    BuildingRead,
    DymDynamizerCreate,
    DymDynamizerRead,
    DymSensorConnectionCreate,
    DymSensorConnectionRead,
    Ng3BuildingCreate,
    Ng3BuildingRead,
    Ng3OpeningCreate,
    Ng3OpeningRead,
    Ng3ThematicSurfaceCreate,
    Ng3ThematicSurfaceRead,
    OpeningCreate,
    OpeningRead,
    ThematicSurfaceCreate,
    ThematicSurfaceRead,
)
from citydb_orm.schemas.base import CityDBCreate, CityDBRead
from citydb_orm.schemas.geometry import Geometry, to_ewkt

BoundarySurfaceClass = Literal[
    "BuildingWallSurface", "BuildingRoofSurface", "BuildingGroundSurface", "BuildingClosureSurface",
    "OuterBuildingCeilingSurface", "OuterBuildingFloorSurface", "BuildingCeilingSurface",
    "InteriorBuildingWallSurface", "BuildingFloorSurface",
    # Energy ADE 3.0 additions
    "AtticFloorSurface", "BasementCeilingSurface", "IntermediateFloorSurface", "PartyWallSurface",
]
OpeningClass = Literal["BuildingWindow", "BuildingDoor"]

# cityobject_genericattrib.datatype codes of 3DCityDB 4.x
GENERIC_TYPES = {"string": 1, "integer": 2, "real": 3, "uri": 4, "date": 5, "measure": 6}


# ------------------------------------------------------------------------------------------------ input
class GenericAttributeIn(CityDBCreate):
    """A CityGML generic attribute. `kind` defaults from the value's type."""

    name: Annotated[str, Field(max_length=256)]
    value: int | float | datetime | str
    kind: Literal["string", "integer", "real", "uri", "date", "measure"] | None = None
    unit: Annotated[str, Field(max_length=4000)] | None = None

    @model_validator(mode="after")
    def _kind(self) -> GenericAttributeIn:
        if self.kind is None:
            k = ("integer" if isinstance(self.value, int) and not isinstance(self.value, bool) else
                 "measure" if isinstance(self.value, float) and self.unit else
                 "real" if isinstance(self.value, float) else
                 "date" if isinstance(self.value, datetime) else "string")
            object.__setattr__(self, "kind", k)
        if self.kind == "measure" and not self.unit:
            raise ValueError("a measure needs its unit")
        return self

    def columns(self) -> dict[str, Any]:
        col = {"string": "strval", "integer": "intval", "real": "realval", "uri": "urival", "date": "dateval",
               "measure": "realval"}[self.kind]
        return {"attrname": self.name, "datatype": GENERIC_TYPES[self.kind], col: self.value, "unit": self.unit}


class OpeningIn(OpeningCreate):
    objectclass_name: OpeningClass = "BuildingWindow"
    energy: Ng3OpeningCreate | None = None
    lod3_polygons: list[Geometry] = []


class BoundarySurfaceIn(ThematicSurfaceCreate):
    objectclass_name: BoundarySurfaceClass
    energy: Ng3ThematicSurfaceCreate | None = None
    lod2_polygons: list[Geometry] = Field(default=[], description="lod2MultiSurface polygons (EWKT, WKT, GeoJSON)")
    openings: list[OpeningIn] = []


class DynamizerIn(DymDynamizerCreate):
    """A Dynamizer overriding `attributeref` of its city object, fed by a SensorConnection (here nested as
    `sensor`) or by a time series stored in the database (`dynamicdata_id`)."""

    sensor: DymSensorConnectionCreate | None = None


class BuildingIn(BuildingCreate):
    objectclass_name: Literal["Building", "BuildingPart"] = "Building"
    energy: Ng3BuildingCreate | None = None
    boundary_surfaces: list[BoundarySurfaceIn] = []
    generic_attributes: list[GenericAttributeIn] = []
    dynamizers: list[DynamizerIn] = []
    building_parts: list[BuildingIn] = []


# ------------------------------------------------------------------------------------------------ output
class GenericAttributeOut(CityDBRead):
    name: str
    kind: str | None
    value: Any = None
    unit: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _from_row(cls, row: Any) -> Any:
        if isinstance(row, dict):
            return row
        kinds = {v: k for k, v in GENERIC_TYPES.items()}
        value = next((getattr(row, c) for c in ("strval", "intval", "realval", "urival", "dateval")
                      if getattr(row, c) is not None), None)
        return {"name": row.attrname, "kind": kinds.get(row.datatype), "value": value, "unit": row.unit}


class OpeningOut(OpeningRead):
    ng3_opening: Ng3OpeningRead | None = None


class BoundarySurfaceOut(ThematicSurfaceRead):
    ng3_thematic_surface: Ng3ThematicSurfaceRead | None = None
    lod2_polygons: list[Geometry] = []
    openings: list[OpeningOut] = []

    @model_validator(mode="before")
    @classmethod
    def _polygons(cls, obj: Any) -> Any:
        if isinstance(obj, dict) or getattr(obj, "lod2_multi_surface", None) is None:
            return obj
        return _with(obj, lod2_polygons=[to_ewkt(g) for g in obj.lod2_multi_surface.polygons])


class DynamizerOut(DymDynamizerRead):
    linktosensor: DymSensorConnectionRead | None = None


class BuildingOut(BuildingRead):
    ng3_building: Ng3BuildingRead | None = None
    boundary_surfaces: list[BoundarySurfaceOut] = []
    generic_attributes: list[GenericAttributeOut] = []
    dynamizers: list[DynamizerOut] = Field(default=[], validation_alias="dynamizer_list")
    building_parts: list[BuildingOut] = []


class _with:
    """An ORM object seen through from_attributes, with some attributes added."""

    def __init__(self, obj: Any, **extra: Any) -> None:
        self._obj, self._extra = obj, extra

    def __getattr__(self, name: str) -> Any:
        if name in self._extra:
            return self._extra[name]
        return getattr(self._obj, name)


__all__ = ["BoundarySurfaceClass", "BoundarySurfaceIn", "BoundarySurfaceOut", "BuildingIn", "BuildingOut",
           "DynamizerIn", "DynamizerOut", "GenericAttributeIn", "GenericAttributeOut", "OpeningClass", "OpeningIn",
           "OpeningOut"]
