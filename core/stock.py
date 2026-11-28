"""Inventory writes, with a movement for every quantity/location/status change."""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from core import records
from core.category import create_category_if_notexist
from core.db import LotStatus, LotType, MovementReason


@dataclass(frozen=True)
class LotChange:
    reason: MovementReason
    note: str | None = None
    build_session_id: int | None = None


def create_part(
    conn: sqlite3.Connection, name: str, description: str | None = None,
    manufacturer: str | None = None, category: str | None = None,
    mpn: str | None = None, category_id: int | None = None, no_enrich: bool = False,
) -> int:
    if category is not None and category_id is not None:
        raise ValueError("Supply category or category_id, not both")
    with records.atomic(conn):
        if category is not None:
            category_id = create_category_if_notexist(conn, category)
        return records._insert(conn, "part", {
            "name": name, "description": description, "manufacturer": manufacturer,
            "category_id": category_id, "mpn": mpn, "no_enrich": no_enrich,
        })


def update_part(
    conn: sqlite3.Connection, part_id: int, values: Mapping[str, object],
) -> sqlite3.Row:
    return records._update(conn, "part", part_id, values)


def create_vendor_part(
    conn: sqlite3.Connection, part_id: int, vendor: str, vendor_pn: str,
    url: str | None = None,
) -> int:
    return records._insert(conn, "vendor_part", {
        "part_id": part_id, "vendor": vendor, "vendor_pn": vendor_pn, "url": url,
    })


def update_vendor_part(
    conn: sqlite3.Connection, vendor_part_id: int, values: Mapping[str, object],
) -> sqlite3.Row:
    return records._update(conn, "vendor_part", vendor_part_id, values)


def _movement(
    conn: sqlite3.Connection, lot: sqlite3.Row, previous: sqlite3.Row | None,
    change: LotChange,
) -> None:
    conn.execute(
        "INSERT INTO stock_movement (part_lot_id, reason, qty_delta, "
        "from_location_id, to_location_id, from_status, to_status, "
        "build_session_id, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lot["id"], change.reason,
         lot["quantity"] - (previous["quantity"] if previous else 0),
         previous["location_id"] if previous else None, lot["location_id"],
         previous["status"] if previous else None, lot["status"],
         change.build_session_id, change.note),
    )


def write_lot(
    conn: sqlite3.Connection, lot_id: int | None, values: Mapping[str, object],
    change: LotChange,
) -> sqlite3.Row:
    """The only writer of lot state. Failure rolls back both lot and movement."""
    reason = MovementReason(change.reason)
    with records.atomic(conn):
        previous = records.get(conn, "part_lot", lot_id) if lot_id is not None else None
        if previous is None:
            if change.reason != MovementReason.INTAKE:
                raise ValueError("New lots require an intake movement")
            lot_id = records._insert(conn, "part_lot", values)
        else:
            if "part_id" in values and values["part_id"] != previous["part_id"]:
                raise ValueError("A lot's part cannot change")
            if change.reason == MovementReason.INTAKE:
                raise ValueError("Intake is only valid for a new lot")
            records._update(conn, "part_lot", previous["id"], values)
        assert lot_id is not None
        lot = records.get(conn, "part_lot", lot_id)
        changed = previous is None or any(
            lot[key] != previous[key] for key in ("quantity", "location_id", "status")
        )
        _validate_change(previous, lot, reason)
        if changed:
            _movement(conn, lot, previous, change)
        return lot


def _validate_change(
    previous: sqlite3.Row | None, lot: sqlite3.Row, reason: MovementReason,
) -> None:
    if previous is None:
        return
    delta = lot["quantity"] - previous["quantity"]
    if reason in (MovementReason.MOVE, MovementReason.STATUS) and delta:
        raise ValueError("Quantity changes require adjust or consume")
    if reason == MovementReason.CONSUME and delta >= 0:
        raise ValueError("Consumption must reduce quantity")
    if reason == MovementReason.MOVE and lot["status"] != previous["status"]:
        raise ValueError("Use adjust for a combined move and status change")
    if reason == MovementReason.STATUS and lot["location_id"] != previous["location_id"]:
        raise ValueError("Use adjust for a combined status and location change")


def receive_lot(
    conn: sqlite3.Connection, part_id: int, quantity: int,
    lot_type: LotType = LotType.OTHER, status: LotStatus = LotStatus.ACTIVE,
    location_id: int | None = None, vendor_part_id: int | None = None,
    tape_width_mm: int | None = None, order_ref: str | None = None,
    raw_scan: str | None = None, note: str | None = None,
) -> int:
    return write_lot(conn, None, {
        "part_id": part_id, "quantity": quantity, "lot_type": lot_type,
        "status": status, "location_id": location_id, "vendor_part_id": vendor_part_id,
        "tape_width_mm": tape_width_mm, "order_ref": order_ref, "raw_scan": raw_scan,
    }, LotChange(MovementReason.INTAKE, note))["id"]


def retire_lot(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    return write_lot(conn, lot_id, {
        "quantity": 0, "location_id": None, "status": LotStatus.EXPIRED,
    }, LotChange(MovementReason.ADJUST, "Lot retired"))


def lot_history(conn: sqlite3.Connection, lot_id: int) -> list[sqlite3.Row]:
    records.get(conn, "part_lot", lot_id)
    return conn.execute(
        "SELECT * FROM stock_movement WHERE part_lot_id = ? ORDER BY id", (lot_id,),
    ).fetchall()


_SUBTREE = (
    "WITH RECURSIVE subtree(id) AS ("
    "SELECT id FROM category WHERE id = ? "
    "UNION ALL "
    "SELECT c.id FROM category c JOIN subtree s ON c.parent_id = s.id) "
)


def find_parts(
    conn: sqlite3.Connection, text: str, *, category_id: int | None = None,
    limit: int = 100, offset: int = 0,
) -> list[sqlite3.Row]:
    """Parts whose name, MPN, manufacturer or description contains the text."""
    like = f"%{text}%"
    if category_id is None:
        return conn.execute(
            "SELECT * FROM part WHERE name LIKE ? OR mpn LIKE ? OR manufacturer LIKE ? "
            "OR description LIKE ? ORDER BY id LIMIT ? OFFSET ?",
            (like, like, like, like, limit, offset),
        ).fetchall()
    return conn.execute(
        _SUBTREE + "SELECT * FROM part WHERE (name LIKE ? OR mpn LIKE ? "
        "OR manufacturer LIKE ? OR description LIKE ?) "
        "AND category_id IN (SELECT id FROM subtree) ORDER BY id LIMIT ? OFFSET ?",
        (category_id, like, like, like, like, limit, offset),
    ).fetchall()


def parts_in_category(
    conn: sqlite3.Connection, category_id: int, *, limit: int = 100, offset: int = 0,
) -> list[sqlite3.Row]:
    """Parts in this category or any descendant category."""
    return conn.execute(
        _SUBTREE + "SELECT * FROM part WHERE category_id IN (SELECT id FROM subtree) "
        "ORDER BY id LIMIT ? OFFSET ?",
        (category_id, limit, offset),
    ).fetchall()
