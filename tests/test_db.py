import sqlite3
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum

import pytest

from core import db, records


def initialized_conn() -> sqlite3.Connection:
    conn = db.connect(":memory:")
    db.init_db(conn)
    return conn


def insert_part(conn: sqlite3.Connection, name: str = "Part") -> int:
    cursor = conn.execute("INSERT INTO part (name) VALUES (?)", (name,))
    return cursor.lastrowid


def insert_lot(conn: sqlite3.Connection, part_id: int, **overrides: object) -> int:
    values = {
        "part_id": part_id,
        "quantity": 5,
        "status": "active",
        "lot_type": "other",
        **overrides,
    }
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    cursor = conn.execute(
        f"INSERT INTO part_lot ({columns}) VALUES ({placeholders})",
        tuple(values.values()),
    )
    return cursor.lastrowid


def test_init_is_idempotent_and_preserves_rows(tmp_path):
    path = tmp_path / "inventory.sqlite3"
    conn = db.connect(path)
    db.init_db(conn)
    part_id = insert_part(conn, "Saved part")
    conn.commit()
    conn.close()

    conn = db.connect(path)
    db.init_db(conn)
    assert conn.execute("SELECT name FROM part WHERE id = ?", (part_id,)).fetchone()["name"] == "Saved part"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.close()


def test_health_checks_schema_read_only():
    conn = db.connect(":memory:")
    before = db.database_health(conn)
    assert before == {
        "initialized": False,
        "schema_version": 0,
        "missing_tables": list(db.TABLE_NAMES),
    }
    assert conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall() == []

    db.init_db(conn)
    assert db.database_health(conn) == {
        "initialized": True,
        "schema_version": db.SCHEMA_VERSION,
        "missing_tables": [],
    }
    conn.close()


def test_health_reports_partially_initialized_schema_without_modifying_it():
    conn = db.connect(":memory:")
    conn.execute("CREATE TABLE category (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO category (name) VALUES ('Preserved')")

    health = db.database_health(conn)

    assert health["initialized"] is False
    assert health["schema_version"] == 0
    assert health["missing_tables"] == [
        name for name in db.TABLE_NAMES if name != "category"
    ]
    assert conn.execute("SELECT name FROM category").fetchone()[0] == "Preserved"
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'category'"
    ).fetchall() == []
    conn.close()


def test_health_raises_database_error_when_connection_is_unavailable():
    conn = db.connect(":memory:")
    conn.close()

    with pytest.raises(sqlite3.DatabaseError):
        db.database_health(conn)


@pytest.mark.parametrize(
    ("statement", "parameters"),
    [
        ("INSERT INTO location (name, tape_width_mm) VALUES ('Width', 8.5)", ()),
        ("INSERT INTO location (name, pnp_slot) VALUES ('Slot', 1.5)", ()),
        ("INSERT INTO location (name, accepts_cut_tape) VALUES ('Cut', 0.5)", ()),
        ("INSERT INTO location (name, max_lots) VALUES ('Capacity', 2.5)", ()),
    ],
)
def test_location_dimensions_and_capacity_require_integers(statement, parameters):
    conn = initialized_conn()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(statement, parameters)
    if "pnp_slot" in statement:
        conn.execute("INSERT INTO location (name, pnp_slot) VALUES ('Slot zero', 0)")
        assert conn.execute(
            "SELECT pnp_slot FROM location WHERE name = 'Slot zero'"
        ).fetchone()[0] == 0
    conn.close()


def test_quantity_and_movement_delta_require_integer_values():
    conn = initialized_conn()
    part_id = insert_part(conn)
    lot_id = insert_lot(conn, part_id)

    with pytest.raises(sqlite3.IntegrityError):
        insert_lot(conn, part_id, quantity=1.5)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO stock_movement (part_lot_id, reason, qty_delta) "
            "VALUES (?, 'adjust', 1.5)",
            (lot_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO part_lot (part_id, quantity, status, lot_type, tape_width_mm) "
            "VALUES (?, 1, 'active', 'reel', 8.5)",
            (part_id,),
        )
    conn.close()


def build_test_records(conn: sqlite3.Connection) -> tuple[int, int, int, int, int]:
    project_id = conn.execute("INSERT INTO project (name) VALUES ('Build')").lastrowid
    part_id = insert_part(conn)
    project_part_id = conn.execute(
        "INSERT INTO project_part (project_id, designator) VALUES (?, 'R1')",
        (project_id,),
    ).lastrowid
    lot_id = insert_lot(conn, part_id)
    session_id = conn.execute(
        "INSERT INTO build_session (project_id, board_qty, kind, state) "
        "VALUES (?, 1, 'hand', 'picking')",
        (project_id,),
    ).lastrowid
    return project_id, part_id, project_part_id, lot_id, session_id


def test_build_board_quantity_requires_integer():
    conn = initialized_conn()
    project_id, *_ = build_test_records(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO build_session (project_id, board_qty, kind, state) "
            "VALUES (?, 1.5, 'hand', 'picking')",
            (project_id,),
        )
    conn.close()


def test_alternative_priority_requires_integer():
    conn = initialized_conn()
    _, part_id, project_part_id, *_ = build_test_records(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO part_alternative (project_part_id, part_id, priority) "
            "VALUES (?, ?, 1.5)",
            (project_part_id, part_id),
        )
    conn.close()


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("qty_out", "1.5"),
        ("qty_out, qty_back", "1, 0.5"),
        ("pnp_slot, qty_out", "1.5, 1"),
    ],
)
def test_build_session_lot_numeric_fields_require_integers(columns, values):
    conn = initialized_conn()
    _, _, _, lot_id, session_id = build_test_records(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            f"INSERT INTO build_session_lot "
            f"(build_session_id, part_lot_id, {columns}) VALUES (?, ?, {values})",
            (session_id, lot_id),
        )
    conn.close()


@pytest.mark.parametrize("object_name", ["category_root_name", "stock_movement_no_delete"])
def test_health_requires_schema_indexes_and_triggers(object_name):
    conn = initialized_conn()
    object_type = "trigger" if object_name.endswith("_delete") else "index"
    conn.execute(f"DROP {object_type.upper()} {object_name}")

    health = db.database_health(conn)

    assert health["initialized"] is False
    assert health["schema_version"] == db.SCHEMA_VERSION
    assert health["missing_tables"] == []
    conn.close()


def test_health_requires_expected_columns():
    conn = initialized_conn()
    conn.execute("ALTER TABLE category DROP COLUMN updated_at")

    health = db.database_health(conn)

    assert health["initialized"] is False
    assert health["schema_version"] == db.SCHEMA_VERSION
    assert health["missing_tables"] == []
    conn.close()


@pytest.mark.parametrize(
    "enum_type",
    [
        db.LotStatus,
        db.LotType,
        db.SlotKind,
        db.MovementReason,
    ],
)
def test_enum_values_are_shared_with_sql_checks(enum_type):
    conn = initialized_conn()
    part_id = insert_part(conn)
    lot_id = insert_lot(conn, part_id)

    for member in enum_type:
        _insert_enum(conn, enum_type, member.value, part_id, lot_id)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_enum(conn, enum_type, "unsupported", part_id, lot_id)
    conn.close()


def _insert_enum(
    conn: sqlite3.Connection, enum_type: type[StrEnum], value: str, part_id: int, lot_id: int
) -> None:
    if enum_type is db.LotStatus:
        conn.execute(
            "INSERT INTO part_lot (part_id, quantity, status, lot_type) "
            "VALUES (?, 1, ?, 'other')",
            (part_id, value),
        )
    elif enum_type is db.LotType:
        conn.execute(
            "INSERT INTO part_lot (part_id, quantity, status, lot_type) "
            "VALUES (?, 1, 'active', ?)",
            (part_id, value),
        )
    elif enum_type is db.SlotKind:
        conn.execute(
            "INSERT INTO location (name, slot_kind) VALUES (?, ?)",
            (f"enum-test-{value}", value),
        )
    else:
        conn.execute(
            "INSERT INTO stock_movement (part_lot_id, reason, qty_delta) VALUES (?, ?, 1)",
            (lot_id, value),
        )


def test_constraints_root_uniqueness_and_foreign_keys():
    conn = initialized_conn()
    part_id = insert_part(conn)
    category_id = conn.execute("INSERT INTO category (name) VALUES ('Parts')").lastrowid
    location_id = conn.execute("INSERT INTO location (name) VALUES ('Shelf')").lastrowid
    assert category_id and location_id
    conn.execute("INSERT INTO category (name, parent_id) VALUES ('Child', ?)", (category_id,))
    conn.execute("INSERT INTO location (name, parent_id) VALUES ('Child', ?)", (location_id,))

    for table, parent_id in (("category", category_id), ("location", location_id)):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                f"INSERT INTO {table} (name, parent_id) VALUES ('Child', ?)",
                (parent_id,),
            )
    for table, columns, values in (
        ("category", "name", ("Parts",)),
        ("location", "name", ("Shelf",)),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"INSERT INTO {table} ({columns}) VALUES (?)", values)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO category (id, name, parent_id) VALUES (100, 'Self', 100)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO location (name, tape_width_mm, max_lots) VALUES ('Bad', 0, 0)"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO part_lot (part_id, quantity, status, lot_type) VALUES (999, 0, 'active', 'other')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO part_lot (part_id, quantity, status, lot_type) "
            "VALUES (?, -1, 'active', 'other')",
            (part_id,),
        )
    conn.close()


def test_vendor_part_must_belong_to_lot_part_and_deletes_are_restricted():
    conn = initialized_conn()
    first_part = insert_part(conn, "First")
    second_part = insert_part(conn, "Second")
    vendor_id = conn.execute(
        "INSERT INTO vendor_part (part_id, vendor, vendor_pn) VALUES (?, 'Vendor', 'SKU')",
        (second_part,),
    ).lastrowid

    with pytest.raises(sqlite3.IntegrityError):
        insert_lot(conn, first_part, vendor_part_id=vendor_id)
    lot_id = insert_lot(conn, second_part, vendor_part_id=vendor_id)
    conn.execute(
        "INSERT INTO stock_movement (part_lot_id, reason, qty_delta) VALUES (?, 'intake', 5)",
        (lot_id,),
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM part_lot WHERE id = ?", (lot_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM vendor_part WHERE id = ?", (vendor_id,))
    conn.close()


def test_movements_are_append_only():
    conn = initialized_conn()
    lot_id = insert_lot(conn, insert_part(conn))
    movement_id = conn.execute(
        "INSERT INTO stock_movement (part_lot_id, reason, qty_delta) VALUES (?, 'intake', 5)",
        (lot_id,),
    ).lastrowid
    created_at = conn.execute(
        "SELECT created_at FROM stock_movement WHERE id = ?", (movement_id,)
    ).fetchone()[0]
    assert created_at.endswith("Z")

    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE stock_movement SET qty_delta = 2 WHERE id = ?", (movement_id,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM stock_movement WHERE id = ?", (movement_id,))
    conn.close()


def test_mutable_timestamps_default_to_utc():
    conn = initialized_conn()
    part_id = insert_part(conn)
    row = conn.execute("SELECT created_at, updated_at FROM part WHERE id = ?", (part_id,)).fetchone()
    assert row["created_at"].endswith("Z")
    assert row["updated_at"].endswith("Z")
    conn.close()


def test_connect_enables_foreign_keys():
    conn = db.connect(":memory:")
    assert conn.row_factory is sqlite3.Row
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.close()


def test_connection_can_be_used_from_another_worker_thread():
    conn = db.connect(":memory:")
    with ThreadPoolExecutor(max_workers=1) as executor:
        result = executor.submit(lambda: conn.execute("SELECT 42").fetchone()[0]).result()
    assert result == 42
    conn.close()


def test_init_rolls_back_partial_schema(monkeypatch):
    conn = db.connect(":memory:")
    monkeypatch.setattr(
        db, "_SCHEMA", (*db._SCHEMA, ("table", "broken", "CREATE TABLE invalid("))
    )
    with pytest.raises(sqlite3.OperationalError):
        db.init_db(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall() == []
    conn.close()


def test_init_rejects_newer_and_unversioned_legacy_schemas():
    newer = db.connect(":memory:")
    newer.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION + 1}")
    with pytest.raises(ValueError, match="newer"):
        db.init_db(newer)
    assert newer.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION + 1
    newer.close()

    legacy = db.connect(":memory:")
    legacy.execute("CREATE TABLE location (id INTEGER PRIMARY KEY, name TEXT)")
    legacy.execute("INSERT INTO location (name) VALUES ('Keep me')")
    with pytest.raises(ValueError, match="unversioned"):
        db.init_db(legacy)
    assert legacy.execute("SELECT name FROM location").fetchone()[0] == "Keep me"
    assert legacy.execute("PRAGMA user_version").fetchone()[0] == 0
    assert db.database_health(legacy)["initialized"] is False
    legacy.close()


def test_init_migrates_version_2_databases():
    conn = db.connect(":memory:")
    db.init_db(conn)
    conn.execute("ALTER TABLE part DROP COLUMN no_enrich")  # back to the v2 part table
    conn.execute("PRAGMA user_version = 2")
    conn.execute("INSERT INTO part (name, mpn) VALUES ('Old', 'X1')")
    db.init_db(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("SELECT no_enrich FROM part WHERE name = 'Old'").fetchone()[0] == 0
    assert db.database_health(conn)["initialized"] is True
    conn.close()


def test_init_rejects_incompatible_versioned_schema():
    conn = db.connect(":memory:")
    conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION}")
    conn.execute("CREATE TABLE category (id INTEGER PRIMARY KEY, name TEXT)")
    with pytest.raises(ValueError, match="incompatible"):
        db.init_db(conn)
    assert conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'category'"
    ).fetchone()[0] == "CREATE TABLE category (id INTEGER PRIMARY KEY, name TEXT)"
    assert db.database_health(conn)["initialized"] is False
    conn.close()


def test_build_session_schema_checks_kind_and_state():
    conn = initialized_conn()
    project_id = conn.execute("INSERT INTO project (name) VALUES ('Project')").lastrowid
    for kind in db.BuildKind:
        for state in db.BuildState:
            conn.execute(
                "INSERT INTO build_session (project_id, board_qty, kind, state) "
                "VALUES (?, 1, ?, ?)",
                (project_id, kind.value, state.value),
            )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO build_session (project_id, board_qty, kind, state) "
            "VALUES (?, 1, 'invalid', 'picking')",
            (project_id,),
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO build_session (project_id, board_qty, kind, state) "
            "VALUES (?, 1, 'hand', 'invalid')",
            (project_id,),
        )
    conn.close()


def test_get_db_commits_success_and_rolls_back_errors(tmp_path, monkeypatch):
    path = tmp_path / "request.sqlite3"
    setup = db.connect(path)
    db.init_db(setup)
    setup.close()
    connect = db.connect
    monkeypatch.setattr(db, "connect", lambda: connect(path))

    successful = db.get_db()
    conn = next(successful)
    with records.atomic(conn):
        conn.execute("INSERT INTO part (name) VALUES ('Committed')")
    assert conn.in_transaction
    with pytest.raises(StopIteration):
        next(successful)
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    failed = db.get_db()
    conn = next(failed)
    with records.atomic(conn):
        conn.execute("INSERT INTO part (name) VALUES ('Rolled back')")
    assert conn.in_transaction
    with pytest.raises(RuntimeError, match="request failed"):
        failed.throw(RuntimeError("request failed"))
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    check = connect(path)
    names = [row[0] for row in check.execute("SELECT name FROM part")]
    assert names == ["Committed"]
    check.close()
