"""Base classes of the Pydantic schemas.

`CityDBRead` mirrors what is stored: lenient, built from ORM objects (`from_attributes`).
`CityDBCreate` is the input contract: extra keys are refused and the domain rules of citydb_orm.schemas.rules
run on every instance (units, ranges, time intervals).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator


class CityDBRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class CityDBCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, validate_assignment=True)

    @model_validator(mode="after")
    def _domain_rules(self) -> CityDBCreate:
        from citydb_orm.schemas.rules import check

        check(self)
        return self

    def orm_values(self, orm_class: type) -> dict[str, Any]:
        """Constructor values for `orm_class`: the fields that were set and are mapped attributes of the class
        (nested documents and other extra fields are left to the caller)."""
        mapped = set(orm_class.__mapper__.column_attrs.keys()) | {"objectclass_name"}
        data = self.model_dump(exclude_unset=True)
        if "objectclass_name" in type(self).model_fields:
            data["objectclass_name"] = self.objectclass_name   # a default counts too
        return {k: v for k, v in data.items() if k in mapped}
