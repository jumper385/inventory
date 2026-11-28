"""Small SQL helpers. Transactions are committed by the caller."""

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Literal

Table = Literal["category", "location", "part", "vendor_part", "part_lot"]
FIELDS: dict[Table, set[str]] = {
    "category": {"name", "parent_id"},
    "location": {
        "name", "parent_id", "slot_kind", "tape_width_mm", "pnp_slot",
        "accepts_cut_tape", "max_lots",
    },
    "part": {"name", "mpn", "manufacturer", "description", "category_id", "no_enrich"},
    "vendor_part": {"part_id", "vendor", "vendor_pn", "url"},
    "part_lot": {
        "part_id", "vendor_part_id", "location_id", "quantity", "status",
        "lot_type", "tape_width_mm", "order_ref", "raw_scan",
    },
}


class NotFoundError(LookupError):
    pass


@contextmanager
def atomic(conn: sqlite3.Connection) -> Iterator[None]:
    if not conn.in_transaction:
        conn.execute("BEGIN")
    conn.execute("SAVEPOINT inventory_write")
    try:
        yield
    except Exception:
        conn.execute("ROLLBACK TO inventory_write")
        raise
    finally:
        conn.execute("RELEASE inventory_write")


def _validate(table: Table, values: Mapping[str, object]) -> None:
    if table not in FIELDS or not values.keys() <= FIELDS[table]:
        raise ValueError("Unknown table or fields")
    for key in ("name", "vendor", "vendor_pn"):
        if key in values and (
            not isinstance(values[key], str) or not str(values[key]).strip()
        ):
            raise ValueError(f"{key} must not be blank")


def get(conn: sqlite3.Connection, table: Table, record_id: int) -> sqlite3.Row:
    _validate(table, {})
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"{table} {record_id} not found")
    return row


def list_records(
    conn: sqlite3.Connection, table: Table, *, limit: int = 100, offset: int = 0,
    **filters: object,
) -> list[sqlite3.Row]:
    _validate(table, filters)
    if not 1 <= limit <= 1000 or offset < 0:
        raise ValueError("limit must be 1..1000 and offset must be nonnegative")
    where = " AND ".join(f"{key} IS ?" for key in filters) or "1"
    return conn.execute(
        f"SELECT * FROM {table} WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
        (*filters.values(), limit, offset),
    ).fetchall()


def _insert(conn: sqlite3.Connection, table: Table, values: Mapping[str, object]) -> int:
    # An explicit id is allowed on insert only, so imports can keep their original IDs.
    _validate(table, {key: value for key, value in values.items() if key != "id"})
    if not values:
        raise ValueError("No fields supplied")
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    cursor = conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values())
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _update(
    conn: sqlite3.Connection, table: Table, record_id: int, values: Mapping[str, object],
) -> sqlite3.Row:
    _validate(table, values)
    get(conn, table, record_id)
    if values:
        assignments = ", ".join(f"{key} = ?" for key in values)
        conn.execute(
            f"UPDATE {table} SET {assignments}, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (*values.values(), record_id),
        )
    return get(conn, table, record_id)


def delete(conn: sqlite3.Connection, table: Table, record_id: int) -> None:
    if table == "part_lot":
        raise ValueError("Lots must be retired through stock.retire_lot")
    get(conn, table, record_id)
    conn.execute(f"DELETE FROM {table} WHERE id = ?", (record_id,))
