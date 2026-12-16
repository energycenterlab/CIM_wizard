"""Domain rules of the input contract (*Create schemas), by column name, so they apply to every table.

Rules apply to input only: data already in a database is read as it is (CityDBRead does not check them).

- Measures with units: a value in `<x>` needs its unit in `<x>_uom` (Energy ADE gml:MeasureType requires
  uom), when the table has that column.
- Non-negative quantities: areas, volumes, thicknesses, capacities, densities, powers, counts, heights.
- Ratios and efficiencies: 0..1 (uom empty, "1", "ratio", "-") or 0..100 (uom "%").
- Angles: azimuth 0..360, inclination 0..180 (degrees: uom empty or "deg"/"degree"/"°").
- Time order: year_of_construction <= year_of_demolition, creation_date <= termination_date,
  period_begin <= period_end, starttime <= endtime (Dynamizer, ISO 8601 text).
- Dynamizer ADE: a Dynamizer has exactly one data source (dynamicdata_id or linktosensor_id, or a nested
  `sensor`), names the attribute it overrides (attributeref); a TimeseriesComponent repeats at least once
  and its additionalgap is an ISO 8601 duration.
- Repetition counts (Energy ADE ScheduleComponent) are at least 1; time intervals are positive.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

NON_NEGATIVE = re.compile(
    r"(^|_)(area|volume|thickness|heat_capacity|density|thm_conductivity|spec_heat_capacity|installed_power|"
    r"power_capacity|maximum_load|num_of_\w+|storeys_\w+|measured_height|u_value|r_value|permeance|"
    r"infiltration_rate|time_interval|temporal_extent|yearly_value|embodied_\w+|thermal_losses_factor|"
    r"value_column_number|num_of_header_lines)$"
)
RATIO = re.compile(r"(_ratio|_view_factor|^fraction|_efficiency|^g_value|^porosity|^max_cover_ratio)$")
UNITLESS = {None, "", "1", "ratio", "-", "dimensionless"}
PERCENT = {"%", "percent"}
DEGREES = {None, "", "deg", "degree", "degrees", "°", "urn:ogc:def:uom:EPSG::9102"}
ISO_DURATION = re.compile(r"^-?P(?!$)(\d+(\.\d+)?Y)?(\d+(\.\d+)?M)?(\d+(\.\d+)?W)?(\d+(\.\d+)?D)?"
                          r"(T(?=\d)(\d+(\.\d+)?H)?(\d+(\.\d+)?M)?(\d+(\.\d+)?S)?)?$")
ORDERED = [("year_of_construction", "year_of_demolition"), ("creation_date", "termination_date"),
           ("period_begin", "period_end"), ("starttime", "endtime"), ("start_date", "end_date"),
           ("issue_date", "expiration_date")]


class RuleError(ValueError):
    pass


def check(model: BaseModel) -> None:
    fields = type(model).model_fields
    v: dict[str, Any] = {k: getattr(model, k) for k in fields}
    errors: list[str] = []
    for name, value in v.items():
        if value is None or isinstance(value, (BaseModel, list, bool)):
            continue
        uom_field = f"{name}_uom"
        uom = v.get(uom_field)
        if uom_field in fields and isinstance(value, (int, float)) and not uom:
            errors.append(f"{name}: a value needs its unit in {uom_field}")
        if not isinstance(value, (int, float)):
            continue
        if NON_NEGATIVE.search(name) and value < 0:
            errors.append(f"{name}: must be >= 0, got {value}")
        if RATIO.search(name):
            top = 100 if uom in PERCENT else 1 if uom in UNITLESS else None
            if top is not None and not 0 <= value <= top:
                errors.append(f"{name}: must be within 0..{top} ({uom or 'no unit'}), got {value}")
        if name.endswith("azimuth") and uom in DEGREES and not 0 <= value <= 360:
            errors.append(f"{name}: degrees 0..360, got {value}")
        if name.endswith("inclination") and uom in DEGREES and not 0 <= value <= 180:
            errors.append(f"{name}: degrees 0..180, got {value}")
        if name in ("repetitions",) and value < 1:
            errors.append(f"{name}: at least 1, got {value}")
    for a, b in ORDERED:
        x, y = _time(v.get(a)), _time(v.get(b))
        if a in ("starttime",) and v.get(a) is not None and x is None:
            errors.append(f"{a}: not an ISO 8601 date or date-time: {v.get(a)!r}")
        if b in ("endtime",) and v.get(b) is not None and y is None:
            errors.append(f"{b}: not an ISO 8601 date or date-time: {v.get(b)!r}")
        if x is not None and y is not None and _cmp(x) > _cmp(y):
            errors.append(f"{a} must not be after {b}")
    errors += _dynamizer(model, v)
    if errors:
        raise RuleError("; ".join(errors))


def _dynamizer(model: BaseModel, v: dict[str, Any]) -> list[str]:
    errors = []
    name = type(model).__name__
    if name.startswith("DymDynamizer") or name.startswith("Dynamizer"):
        sources = [k for k in ("dynamicdata_id", "linktosensor_id", "sensor", "timeseries") if v.get(k) is not None]
        if len(sources) != 1:
            errors.append("a Dynamizer needs exactly one data source (dynamicdata_id, linktosensor_id, sensor or "
                          f"timeseries), got {sources or 'none'}")
        if not v.get("attributeref"):
            errors.append("attributeref: the Dynamizer must name the attribute it overrides")
    if "additionalgap" in v and v["additionalgap"] is not None and not ISO_DURATION.match(v["additionalgap"]):
        errors.append(f"additionalgap: not an ISO 8601 duration: {v['additionalgap']!r}")
    return errors


def _time(value: Any) -> date | datetime | int | None:
    if value is None:
        return None
    if isinstance(value, (date, datetime, int)):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                return date.fromisoformat(value)
            except ValueError:
                return None
    return None


def _cmp(x: date | datetime | int) -> Any:
    if isinstance(x, datetime):
        return x.timestamp() if x.tzinfo else x.replace(tzinfo=None).timestamp()
    if isinstance(x, date):
        return datetime(x.year, x.month, x.day).timestamp()
    return x
