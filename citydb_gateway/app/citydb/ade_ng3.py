"""Load the ADE rows that belong to one batch of exported buildings.

Starting from the core ids of the batch (buildings, boundary surfaces, openings), the
loader follows the schema mapping breadth-first: the property injections first, then
every complex/feature property of every loaded object, one SQL query per (property,
level). Composition/aggregation targets are expanded; association targets are only
identified (their gml:id), and the libraries holding them are loaded in full so the
xlinks resolve inside the exported document. Targets of core CityGML types (e.g. a
ThermalZone's thermalBoundary) are only referenced.

Rows are kept per (table, id): a type's members read the table of the type that
declares them, so every table of an object's type chain is fetched (e.g. a
PhotovoltaicCollector has rows in ng3_device and ng3_solar_collector).

Every table and column name comes from the mapping stored in the database itself and
is checked as a plain identifier (ade_mapping._identifier) before it is placed in SQL.
Measured on 2026-11-18: on 65432 (Torino) every ng3 table is empty, so a batch costs
four empty lookups; on 25432 (Alderaan) 13 buildings carry ng3 data.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.citydb.ade_mapping import AdeMapping, Join, Member, PropertyDef

RowKey = tuple[str, int]  # (table, id)

# Column names the beta-7 mapping gets wrong (also as a prefix: `<bad>_uom`).
COLUMN_ALIASES = {"open_to_surf_ration": "open_to_surf_ratio"}


def resolve_column(row: dict[str, Any], column: str | None) -> str | None:
    if column is None or column in row:
        return column
    for bad, good in COLUMN_ALIASES.items():
        if column.startswith(bad):
            return good + column[len(bad):]
    return column


def column_value(row: dict[str, Any], column: str | None) -> Any:
    resolved = resolve_column(row, column)
    return row.get(resolved) if resolved is not None else None


@dataclass
class AdeData:
    """ADE rows of one batch. Filled by load_ade_rows, then only read by the writer."""

    mapping: AdeMapping
    # buildings of the whole export (all batches); None = unknown
    exported_building_ids: frozenset[int] | None = None
    cityobject_tables: set[str] = field(default_factory=set)
    rows: dict[RowKey, dict[str, Any]] = field(default_factory=dict)
    # (property key, source row key) -> [(target type id, target object id)]
    links: dict[tuple[str, RowKey], list[tuple[str, int]]] = field(default_factory=lambda: defaultdict(list))
    # core:<type> targets -> (table, row) holding their gml:id
    core_rows: dict[int, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    # thematic surfaces owned by no building (e.g. a ThermalZone's PartyWallSurface): the
    # core writer never meets them, so the ADE writer writes them inline
    loose_surfaces: dict[int, dict[str, Any]] = field(default_factory=dict)
    # injection table -> ids that have a row in it
    injected: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    # surface_geometry root id -> [(gmlid, WKB)]
    geometries: dict[int, list[tuple[str | None, bytes]]] = field(default_factory=lambda: defaultdict(list))
    # libraries to write as top-level members: [(type id, object id)]
    libraries: list[tuple[str, int]] = field(default_factory=list)
    # objects some composition/aggregation of this batch writes inline; an association to
    # one of them is an xlink, an association to anything else is written inline
    composed: set[tuple[str, int]] = field(default_factory=set)

    def is_empty(self) -> bool:
        return not self.rows

    def any_row(self, type_id: str, object_id: int) -> dict[str, Any]:
        for table in self.mapping.tables_of(type_id):
            row = self.rows.get((table, object_id))
            if row is not None:
                return row
        return {"id": object_id}


@dataclass(frozen=True)
class _Pending:
    owner: str  # a type id, or "inject:<table>"
    object_id: int


def _fetch_rows(
    conn: Connection, table: str, column: str, values: Iterable[Any], cityobject_tables: set[str] | None = None
) -> list[dict[str, Any]]:
    """Rows of `table` whose `column` is in `values`. For tables whose id is a cityobject id,
    the cityobject gml:id, name, description and objectclass come along; other tables have
    their own id sequences, so joining them to cityobject would pick up unrelated rows."""
    wanted = sorted({value for value in values if value is not None})
    if not wanted:
        return []
    if cityobject_tables is not None and table not in cityobject_tables:
        return _plain_rows(conn, table, column, wanted)
    sql = text(
        f'SELECT t.*, co.gmlid AS "__gmlid", co.name AS "__name", co.description AS "__description", '
        f'co.objectclass_id AS "__co_class" '
        f'FROM "{table}" t LEFT JOIN cityobject co ON co.id = t.id '
        f'WHERE t."{column}" IN :values'
    ).bindparams(bindparam("values", expanding=True))
    return [dict(row) for row in conn.execute(sql, {"values": wanted}).mappings()]


def _plain_rows(conn: Connection, table: str, column: str, values: Iterable[Any]) -> list[dict[str, Any]]:
    wanted = sorted({value for value in values if value is not None})
    if not wanted:
        return []
    sql = text(f'SELECT * FROM "{table}" WHERE "{column}" IN :values').bindparams(bindparam("values", expanding=True))
    return [dict(row) for row in conn.execute(sql, {"values": wanted}).mappings()]


def _row_class(row: dict[str, Any]) -> int | None:
    return row.get("objectclass_id") or row.get("__co_class")


def _store(data: AdeData, table: str, row: dict[str, Any]) -> RowKey:
    key = (table, row["id"])
    data.rows.setdefault(key, row)
    return key


def member_sources(mapping: AdeMapping, owner: str, object_id: int) -> list[tuple[Member, RowKey]]:
    """Each member of `owner` with the (table, id) row it reads."""
    if owner.startswith("inject:"):
        table = owner[len("inject:"):]
        return [(member, (table, object_id)) for member in mapping.injection(table).members]
    return [(member, (table, object_id)) for table, member in mapping.members_with_tables(owner)]


def _follow_join(conn: Connection, data: AdeData, join: Join, sources: list[RowKey]) -> dict[RowKey, list[dict]]:
    source_values = {key: column_value(data.rows.get(key, {}), join.from_column) for key in sources}
    by_value: dict[Any, list[dict]] = defaultdict(list)
    for row in _fetch_rows(conn, join.table, join.to_column, source_values.values(), data.cityobject_tables):
        by_value[row[join.to_column]].append(row)
    return {key: by_value.get(value, []) for key, value in source_values.items()}


def _follow_join_table(conn: Connection, data: AdeData, prop: PropertyDef, sources: list[RowKey]) -> dict[RowKey, list[dict]]:
    join_table = prop.join_table
    source_values = {key: column_value(data.rows.get(key, {}), join_table.join.to_column) for key in sources}
    link_rows = _plain_rows(conn, join_table.table, join_table.join.from_column, source_values.values())
    target_ids = [row[join_table.inverse.from_column] for row in link_rows]
    targets = {
        row[join_table.inverse.to_column]: row
        for row in _fetch_rows(conn, join_table.inverse.table, join_table.inverse.to_column, target_ids, data.cityobject_tables)
    }
    by_source: dict[Any, list[dict]] = defaultdict(list)
    for link in link_rows:
        target = targets.get(link[join_table.inverse.from_column])
        if target is not None:
            by_source[link[join_table.join.from_column]].append(target)
    return {key: by_source.get(value, []) for key, value in source_values.items()}


def _load_chain_rows(conn: Connection, data: AdeData, objects: list[tuple[str, int]]) -> None:
    """Fetch every table of each object's type chain that is not loaded yet."""
    missing: dict[str, set[int]] = defaultdict(set)
    for type_id, object_id in objects:
        for table in data.mapping.tables_of(type_id):
            if (table, object_id) not in data.rows:
                missing[table].add(object_id)
    for table, ids in missing.items():
        for row in _fetch_rows(conn, table, "id", ids, data.cityobject_tables):
            _store(data, table, row)


def _inject_cityobject(conn: Connection, data: AdeData, ids: Sequence[int], seen: set) -> list[_Pending]:
    """ng3_cityobject properties apply to every city object, ADE ones included."""
    return _inject(conn, data, f"{data.mapping.db_prefix}_cityobject", ids, seen)


def _inject(conn: Connection, data: AdeData, table: str, ids: Sequence[int], seen: set) -> list[_Pending]:
    if data.mapping.injection(table) is None:
        return []
    pending = []
    for row in _fetch_rows(conn, table, "id", ids, data.cityobject_tables):
        _store(data, table, row)
        data.injected[table].add(row["id"])
        marker = (f"inject:{table}", row["id"])
        if marker not in seen:
            seen.add(marker)
            pending.append(_Pending(f"inject:{table}", row["id"]))
    return pending


def _expand_level(
    conn: Connection, data: AdeData, level: list[_Pending], seen: set, library_ids: set[int]
) -> list[_Pending]:
    mapping = data.mapping
    groups: dict[tuple[str, str], tuple[PropertyDef, list[RowKey]]] = {}
    for pending in level:
        for member, source_key in member_sources(mapping, pending.owner, pending.object_id):
            if not isinstance(member, PropertyDef):
                continue
            if member.kind == "geometry":
                root = column_value(data.rows.get(source_key, {}), member.geometry_column)
                if not member.geometry_inline and root is not None:
                    data.geometries.setdefault(root, [])
                continue
            groups.setdefault((source_key[0], member.key), (member, []))[1].append(source_key)

    new_objects: list[tuple[str, int]] = []  # every target seen on this level (rows needed)
    fresh: list[tuple[str, int]] = []  # targets expanded for the first time on this level
    loose_ids: list[int] = []
    for prop, source_keys in groups.values():
        if prop.join is not None:
            targets_by_source = _follow_join(conn, data, prop.join, source_keys)
            table = prop.join.table
        elif prop.join_table is not None:
            targets_by_source = _follow_join_table(conn, data, prop, source_keys)
            table = prop.join_table.inverse.table
        else:
            continue
        for source_key, targets in targets_by_source.items():
            for row in targets:
                if prop.target_type not in mapping.types:
                    data.core_rows[row["id"]] = (table, row)
                    data.links[(prop.key, source_key)].append((f"core:{prop.target_type}", row["id"]))
                    owner = row.get("building_id")
                    outside_export = data.exported_building_ids is not None and owner not in data.exported_building_ids
                    is_loose_surface = table == "thematic_surface" and (owner is None or outside_export)
                    if is_loose_surface and row["id"] not in data.loose_surfaces:
                        data.loose_surfaces[row["id"]] = row
                        loose_ids.append(row["id"])
                        for lod in (2, 3, 4):
                            root = row.get(f"lod{lod}_multi_surface_id")
                            if root is not None:
                                data.geometries.setdefault(root, [])
                    continue
                target_type = mapping.concrete_type(_row_class(row), prop.target_type)
                if target_type is None:
                    continue
                _store(data, table, row)
                data.links[(prop.key, source_key)].append((target_type.id, row["id"]))
                # An association target that no library holds is written inline by the
                # writer (nothing else would write it), so it is expanded like a composition.
                in_library = row.get("library_id") is not None
                owned = prop.kind == "complex" or prop.relation in ("composition", "aggregation")
                if owned:
                    data.composed.add((target_type.id, row["id"]))
                expand = owned or not in_library
                if not expand:
                    new_objects.append((target_type.id, row["id"]))
                    if row.get("library_id") is not None:
                        library_ids.add(row["library_id"])
                    continue
                if (target_type.id, row["id"]) not in seen:
                    seen.add((target_type.id, row["id"]))
                    new_objects.append((target_type.id, row["id"]))
                    fresh.append((target_type.id, row["id"]))

    _load_chain_rows(conn, data, new_objects)
    next_level = [_Pending(type_id, object_id) for type_id, object_id in fresh]
    cityobject_ids = [object_id for type_id, object_id in fresh if mapping.is_cityobject(type_id)]
    next_level.extend(_inject_cityobject(conn, data, [*cityobject_ids, *loose_ids], seen))
    next_level.extend(_inject(conn, data, f"{mapping.db_prefix}_thematic_surface", loose_ids, seen))
    return next_level


def _expand(conn: Connection, data: AdeData, level: list[_Pending], seen: set, library_ids: set[int], max_levels: int) -> None:
    for _ in range(max_levels):
        if not level:
            return
        level = _expand_level(conn, data, level, seen, library_ids)


def _load_libraries(conn: Connection, data: AdeData, seen: set, library_ids: set[int], max_levels: int) -> None:
    """Load and expand the libraries holding association targets; repeat while library
    members point into further libraries."""
    mapping = data.mapping
    table = f"{mapping.db_prefix}_library"
    abstract_library = f"{mapping.db_prefix}_AbstractLibraryType"
    loaded: set[int] = set()
    while library_ids - loaded:
        wanted = sorted(library_ids - loaded)
        loaded.update(wanted)
        level: list[_Pending] = []
        for row in _fetch_rows(conn, table, "id", wanted, data.cityobject_tables):
            library_type = mapping.concrete_type(_row_class(row), abstract_library)
            if library_type is None:
                continue
            _store(data, table, row)
            data.libraries.append((library_type.id, row["id"]))
            seen.add((library_type.id, row["id"]))
            level.append(_Pending(library_type.id, row["id"]))
        _load_chain_rows(conn, data, [(pending.owner, pending.object_id) for pending in level])
        level.extend(_inject_cityobject(conn, data, wanted, seen))
        _expand(conn, data, level, seen, library_ids, max_levels)


def _load_geometries(conn: Connection, data: AdeData) -> None:
    roots = list(data.geometries)
    if not roots:
        return
    sql = text(
        "SELECT root_id, gmlid, ST_AsBinary(geometry) AS wkb FROM surface_geometry "
        "WHERE root_id IN :roots AND geometry IS NOT NULL ORDER BY root_id, id"
    ).bindparams(bindparam("roots", expanding=True))
    for row in conn.execute(sql, {"roots": roots}):
        data.geometries[row.root_id].append((row.gmlid, bytes(row.wkb)))


def load_ade_rows(
    conn: Connection,
    mapping: AdeMapping,
    core_ids: dict[str, Sequence[int]],
    max_levels: int = 12,
    exported_building_ids: frozenset[int] | None = None,
) -> AdeData:
    """`core_ids` maps an injection table (e.g. "ng3_building") to the core ids it extends.
    `exported_building_ids` (every building of the export) lets a thermal boundary owned by
    a building outside the export be written inline instead of left as a dangling xlink."""
    data = AdeData(mapping, exported_building_ids, mapping.cityobject_tables())
    seen: set = set()
    library_ids: set[int] = set()
    level: list[_Pending] = []
    for table, ids in core_ids.items():
        if mapping.injection(table) is None or not ids:
            continue
        for row in _fetch_rows(conn, table, "id", ids, data.cityobject_tables):
            _store(data, table, row)
            data.injected[table].add(row["id"])
            seen.add((f"inject:{table}", row["id"]))
            level.append(_Pending(f"inject:{table}", row["id"]))

    _expand(conn, data, level, seen, library_ids, max_levels)
    _load_libraries(conn, data, seen, library_ids, max_levels)
    _load_geometries(conn, data)
    return data
