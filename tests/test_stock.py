import sqlite3

import pytest

from core import records, stock
from core.db import LotStatus, LotType, MovementReason
from core.location import create_location_if_notexist


def test_part_and_vendor_crud(db_conn):
    part = stock.create_part(db_conn, "resistor", category="Passive->Resistors", mpn="R1")
    assert records.get(db_conn, "part", part)["category_id"] is not None
    assert stock.update_part(db_conn, part, {"description": "10k"})["description"] == "10k"
    vendor = stock.create_vendor_part(db_conn, part, "LCSC", "C123")
    assert stock.update_vendor_part(db_conn, vendor, {"url": "https://example.com"})["url"]
    assert len(records.list_records(db_conn, "vendor_part", part_id=part)) == 1
    with pytest.raises(sqlite3.IntegrityError):
        records.delete(db_conn, "part", part)
    records.delete(db_conn, "vendor_part", vendor)
    records.delete(db_conn, "part", part)
    assert records.list_records(db_conn, "part") == []


def test_part_creation_rolls_back_category_if_insert_fails(db_conn):
    with pytest.raises(ValueError):
        stock.create_part(db_conn, "", category="Passive->Resistors")
    assert records.list_records(db_conn, "category") == []


def test_all_lot_changes_are_audited(db_conn):
    part = stock.create_part(db_conn, "resistor")
    home = create_location_if_notexist(db_conn, "Archive->Bin")
    lot = stock.receive_lot(db_conn, part, 100, LotType.REEL, location_id=home)
    stock.write_lot(db_conn, lot, {"location_id": None}, stock.LotChange(MovementReason.MOVE))
    stock.write_lot(db_conn, lot, {"quantity": 90}, stock.LotChange(MovementReason.CONSUME))
    stock.write_lot(db_conn, lot, {"status": LotStatus.DELIVERED},
                    stock.LotChange(MovementReason.STATUS))
    stock.write_lot(db_conn, lot, {"quantity": 95}, stock.LotChange(MovementReason.ADJUST))
    history = stock.lot_history(db_conn, lot)
    assert [row["qty_delta"] for row in history] == [100, 0, -10, 0, 5]
    assert [row["reason"] for row in history] == ["intake", "move", "consume", "status", "adjust"]
    assert history[1]["from_location_id"] == home
    assert history[1]["to_location_id"] is None
    assert history[3]["from_status"] == "active"
    assert history[3]["to_status"] == "delivered"
    assert records.get(db_conn, "part_lot", lot)["quantity"] == sum(
        row["qty_delta"] for row in history
    )


def test_failed_movement_rolls_back_state_and_preserves_outer_transaction(db_conn):
    part = stock.create_part(db_conn, "resistor")
    lot = stock.receive_lot(db_conn, part, 10)
    with pytest.raises(sqlite3.IntegrityError):
        stock.write_lot(db_conn, lot, {"quantity": 5},
                        stock.LotChange(MovementReason.CONSUME, build_session_id=999))
    assert records.get(db_conn, "part_lot", lot)["quantity"] == 10
    assert len(stock.lot_history(db_conn, lot)) == 1
    assert records.get(db_conn, "part", part)["name"] == "resistor"
    db_conn.rollback()
    assert records.list_records(db_conn, "part") == []


def test_retire_preserves_history_and_references(db_conn):
    part = stock.create_part(db_conn, "resistor")
    lot = stock.receive_lot(db_conn, part, 10)
    retired = stock.retire_lot(db_conn, lot)
    assert (retired["quantity"], retired["location_id"], retired["status"]) == (0, None, "expired")
    assert [row["qty_delta"] for row in stock.lot_history(db_conn, lot)] == [10, -10]
    stock.retire_lot(db_conn, lot)
    assert len(stock.lot_history(db_conn, lot)) == 2
    with pytest.raises(sqlite3.IntegrityError):
        records.delete(db_conn, "part", part)
    with pytest.raises(ValueError):
        records.delete(db_conn, "part_lot", lot)


def test_metadata_only_update_does_not_add_spurious_movement(db_conn):
    part = stock.create_part(db_conn, "resistor")
    lot = stock.receive_lot(db_conn, part, 0, status=LotStatus.IN_CART)
    stock.write_lot(db_conn, lot, {"order_ref": "order-1"}, stock.LotChange(MovementReason.ADJUST))
    assert len(stock.lot_history(db_conn, lot)) == 1
    assert stock.lot_history(db_conn, lot)[0]["qty_delta"] == 0


@pytest.mark.parametrize(("values", "reason"), [
    ({"quantity": -1}, MovementReason.ADJUST),
    ({"quantity": 5}, MovementReason.MOVE),
    ({"quantity": 5}, MovementReason.STATUS),
    ({"quantity": 15}, MovementReason.CONSUME),
    ({"status": "invalid"}, MovementReason.STATUS),
    ({"location_id": 999}, MovementReason.MOVE),
    ({"status": "expired"}, MovementReason.MOVE),
    ({"quantity": 5}, MovementReason.INTAKE),
])
def test_invalid_lot_change_is_atomic(db_conn, values, reason):
    part = stock.create_part(db_conn, "resistor")
    lot = stock.receive_lot(db_conn, part, 10)
    before = dict(records.get(db_conn, "part_lot", lot))
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        stock.write_lot(db_conn, lot, values, stock.LotChange(reason))
    assert dict(records.get(db_conn, "part_lot", lot)) == before
    assert len(stock.lot_history(db_conn, lot)) == 1


def test_vendor_must_match_lot_part(db_conn):
    first = stock.create_part(db_conn, "first")
    second = stock.create_part(db_conn, "second")
    vendor = stock.create_vendor_part(db_conn, first, "LCSC", "C1")
    with pytest.raises(sqlite3.IntegrityError):
        stock.receive_lot(db_conn, second, 10, vendor_part_id=vendor)
    assert records.list_records(db_conn, "part_lot") == []


def test_lot_identity_cannot_change(db_conn):
    part = stock.create_part(db_conn, "first")
    other = stock.create_part(db_conn, "second")
    lot = stock.receive_lot(db_conn, part, 10)
    with pytest.raises(ValueError, match="part cannot change"):
        stock.write_lot(db_conn, lot, {"part_id": other}, stock.LotChange(MovementReason.ADJUST))
    assert records.get(db_conn, "part_lot", lot)["part_id"] == part
    assert len(stock.lot_history(db_conn, lot)) == 1


def test_zero_consumption_is_rejected(db_conn):
    part = stock.create_part(db_conn, "IC")
    lot = stock.receive_lot(db_conn, part, 10)
    with pytest.raises(ValueError, match="reduce"):
        stock.write_lot(db_conn, lot, {"quantity": 10}, stock.LotChange(MovementReason.CONSUME))
    assert len(stock.lot_history(db_conn, lot)) == 1


def test_pagination_and_sql_field_guards(db_conn):
    for number in range(3):
        stock.create_part(db_conn, f"part {number}")
    assert records.list_records(db_conn, "part", limit=1, offset=1)[0]["name"] == "part 1"
    with pytest.raises(ValueError):
        records.list_records(db_conn, "part", limit=0)
    with pytest.raises(ValueError):
        stock.update_part(db_conn, 1, {"name = NULL; DROP TABLE part; --": "x"})
