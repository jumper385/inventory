import os
import sqlite3
from enum import StrEnum
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv

load_dotenv()
DB_PATH = os.getenv("INVENTORY_DB", "inventory.sqlite3")
SCHEMA_VERSION = 3


class LotStatus(StrEnum):
    IN_CART = "in_cart"
    ORDERED = "ordered"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    ACTIVE = "active"
    EXPIRED = "expired"


class LotType(StrEnum):
    CUT_TAPE = "cut_tape"
    REEL = "reel"
    TRAY = "tray"
    TUBE = "tube"
    BAG = "bag"
    BOXED = "boxed"
    ASSEMBLED_PART = "assembled_part"
    OTHER = "other"


class SlotKind(StrEnum):
    STANDARD = "standard"
    REEL = "reel"
    PNP_FEEDER = "pnp_feeder"


class MovementReason(StrEnum):
    INTAKE = "intake"
    MOVE = "move"
    CONSUME = "consume"
    ADJUST = "adjust"
    STATUS = "status"


class BuildKind(StrEnum):
    PNP = "pnp"
    HAND = "hand"


class BuildState(StrEnum):
    PICKING = "picking"
    BUILDING = "building"
    RETURNING = "returning"
    CLOSED = "closed"


def _enum_values(enum_type: type[StrEnum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum_type)


_STATUS_VALUES = _enum_values(LotStatus)
_LOT_TYPE_VALUES = _enum_values(LotType)
_SLOT_KIND_VALUES = _enum_values(SlotKind)
_MOVEMENT_VALUES = _enum_values(MovementReason)
_BUILD_KIND_VALUES = _enum_values(BuildKind)
_BUILD_STATE_VALUES = _enum_values(BuildState)
_TIMESTAMP = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
# v3: parts the vendor APIs must not touch (generic parts). One definition, shared by the
# CREATE TABLE and the v2 -> v3 migration so both store byte-identical SQL.
_NO_ENRICH_COLUMN = (
    "no_enrich INTEGER NOT NULL DEFAULT 0 "
    "CHECK (typeof(no_enrich) = 'integer' AND no_enrich IN (0, 1))"
)

_SCHEMA = (
    (
        "table",
        "category",
        f"""
        CREATE TABLE category (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            parent_id INTEGER REFERENCES category(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            CHECK (parent_id IS NULL OR parent_id != id)
        )
        """,
    ),
    (
        "table",
        "location",
        f"""
        CREATE TABLE location (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            parent_id INTEGER REFERENCES location(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            slot_kind TEXT NOT NULL DEFAULT 'standard'
                CHECK (slot_kind IN ({_SLOT_KIND_VALUES})),
            tape_width_mm INTEGER CHECK (
                tape_width_mm IS NULL OR
                (typeof(tape_width_mm) = 'integer' AND tape_width_mm > 0)
            ),
            pnp_slot INTEGER CHECK (
                pnp_slot IS NULL OR (typeof(pnp_slot) = 'integer' AND pnp_slot >= 0)
            ),
            accepts_cut_tape INTEGER NOT NULL DEFAULT 0
                CHECK (typeof(accepts_cut_tape) = 'integer' AND accepts_cut_tape IN (0, 1)),
            max_lots INTEGER CHECK (
                max_lots IS NULL OR (typeof(max_lots) = 'integer' AND max_lots > 0)
            ),
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            CHECK (parent_id IS NULL OR parent_id != id)
        )
        """,
    ),
    (
        "table",
        "part",
        f"""
        CREATE TABLE part (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL CHECK (length(trim(name)) > 0),
            mpn TEXT,
            manufacturer TEXT,
            description TEXT,
            category_id INTEGER REFERENCES category(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            {_NO_ENRICH_COLUMN},
            UNIQUE (manufacturer, mpn)
        )
        """,
    ),
    (
        "table",
        "vendor_part",
        f"""
        CREATE TABLE vendor_part (
            id INTEGER PRIMARY KEY,
            part_id INTEGER NOT NULL REFERENCES part(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            vendor TEXT NOT NULL CHECK (length(trim(vendor)) > 0),
            vendor_pn TEXT NOT NULL CHECK (length(trim(vendor_pn)) > 0),
            url TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            UNIQUE (vendor, vendor_pn),
            UNIQUE (id, part_id)
        )
        """,
    ),
    (
        "table",
        "part_lot",
        f"""
        CREATE TABLE part_lot (
            id INTEGER PRIMARY KEY,
            part_id INTEGER NOT NULL REFERENCES part(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            vendor_part_id INTEGER,
            location_id INTEGER REFERENCES location(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            quantity INTEGER NOT NULL
                CHECK (typeof(quantity) = 'integer' AND quantity >= 0),
            status TEXT NOT NULL CHECK (status IN ({_STATUS_VALUES})),
            lot_type TEXT NOT NULL CHECK (lot_type IN ({_LOT_TYPE_VALUES})),
            tape_width_mm INTEGER CHECK (
                tape_width_mm IS NULL OR
                (typeof(tape_width_mm) = 'integer' AND tape_width_mm > 0)
            ),
            order_ref TEXT,
            raw_scan TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            UNIQUE (id, part_id),
            FOREIGN KEY (vendor_part_id, part_id) REFERENCES vendor_part(id, part_id)
                ON DELETE RESTRICT ON UPDATE RESTRICT
        )
        """,
    ),
    (
        "table",
        "build_session",
        f"""
        CREATE TABLE build_session (
            id INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES project(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            board_qty INTEGER NOT NULL
                CHECK (typeof(board_qty) = 'integer' AND board_qty > 0),
            kind TEXT NOT NULL CHECK (kind IN ({_BUILD_KIND_VALUES})),
            state TEXT NOT NULL CHECK (state IN ({_BUILD_STATE_VALUES})),
            closed_at TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP})
        )
        """,
    ),
    (
        "table",
        "stock_movement",
        f"""
        CREATE TABLE stock_movement (
            id INTEGER PRIMARY KEY,
            part_lot_id INTEGER NOT NULL REFERENCES part_lot(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            reason TEXT NOT NULL CHECK (reason IN ({_MOVEMENT_VALUES})),
            qty_delta INTEGER NOT NULL CHECK (typeof(qty_delta) = 'integer'),
            from_location_id INTEGER REFERENCES location(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            to_location_id INTEGER REFERENCES location(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            from_status TEXT CHECK (from_status IS NULL OR from_status IN ({_STATUS_VALUES})),
            to_status TEXT CHECK (to_status IS NULL OR to_status IN ({_STATUS_VALUES})),
            build_session_id INTEGER REFERENCES build_session(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            note TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP})
        )
        """,
    ),
    (
        "table",
        "project",
        f"""
        CREATE TABLE project (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0),
            description TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP})
        )
        """,
    ),
    (
        "table",
        "project_part",
        f"""
        CREATE TABLE project_part (
            id INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES project(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            designator TEXT NOT NULL CHECK (length(trim(designator)) > 0),
            note TEXT,
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            UNIQUE (project_id, designator)
        )
        """,
    ),
    (
        "table",
        "part_alternative",
        f"""
        CREATE TABLE part_alternative (
            project_part_id INTEGER NOT NULL REFERENCES project_part(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            part_id INTEGER NOT NULL REFERENCES part(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            priority INTEGER NOT NULL
                CHECK (typeof(priority) = 'integer' AND priority >= 0),
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            PRIMARY KEY (project_part_id, part_id),
            UNIQUE (project_part_id, priority)
        )
        """,
    ),
    (
        "table",
        "build_session_lot",
        f"""
        CREATE TABLE build_session_lot (
            build_session_id INTEGER NOT NULL REFERENCES build_session(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            part_lot_id INTEGER NOT NULL REFERENCES part_lot(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            pnp_slot INTEGER CHECK (
                pnp_slot IS NULL OR (typeof(pnp_slot) = 'integer' AND pnp_slot >= 0)
            ),
            qty_out INTEGER NOT NULL CHECK (typeof(qty_out) = 'integer' AND qty_out > 0),
            qty_back INTEGER CHECK (
                qty_back IS NULL OR (typeof(qty_back) = 'integer' AND qty_back >= 0)
            ),
            created_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            updated_at TEXT NOT NULL DEFAULT ({_TIMESTAMP}),
            PRIMARY KEY (build_session_id, part_lot_id)
        )
        """,
    ),
    (
        "index",
        "category_root_name",
        "CREATE UNIQUE INDEX category_root_name ON category(name) WHERE parent_id IS NULL",
    ),
    (
        "index",
        "category_child_name",
        "CREATE UNIQUE INDEX category_child_name ON category(parent_id, name) "
        "WHERE parent_id IS NOT NULL",
    ),
    (
        "index",
        "location_root_name",
        "CREATE UNIQUE INDEX location_root_name ON location(name) WHERE parent_id IS NULL",
    ),
    (
        "index",
        "location_child_name",
        "CREATE UNIQUE INDEX location_child_name ON location(parent_id, name) "
        "WHERE parent_id IS NOT NULL",
    ),
    (
        "index",
        "stock_movement_part_lot",
        "CREATE INDEX stock_movement_part_lot ON stock_movement(part_lot_id)",
    ),
    (
        "trigger",
        "stock_movement_no_update",
        """
        CREATE TRIGGER stock_movement_no_update
        BEFORE UPDATE ON stock_movement
        BEGIN
            SELECT RAISE(ABORT, 'stock_movement is append-only');
        END
        """,
    ),
    (
        "trigger",
        "stock_movement_no_delete",
        """
        CREATE TRIGGER stock_movement_no_delete
        BEFORE DELETE ON stock_movement
        BEGIN
            SELECT RAISE(ABORT, 'stock_movement is append-only');
        END
        """,
    ),
)

TABLE_NAMES = (
    "category",
    "location",
    "part",
    "vendor_part",
    "part_lot",
    "stock_movement",
    "project",
    "project_part",
    "part_alternative",
    "build_session",
    "build_session_lot",
)


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(
        DB_PATH if path is None else path,
        check_same_thread=False,
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn
    except BaseException:
        conn.close()
        raise


def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def database_health(conn: sqlite3.Connection) -> dict[str, object]:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    existing = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    missing = [name for name in TABLE_NAMES if name not in existing]
    initialized = version == SCHEMA_VERSION and not missing
    if initialized:
        try:
            _validate_schema(conn)
        except ValueError:
            initialized = False
    return {
        "initialized": initialized,
        "schema_version": version,
        "missing_tables": missing,
    }


def _normalized_sql(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").casefold()


def _validate_schema(conn: sqlite3.Connection) -> None:
    for object_type, name, statement in _SCHEMA:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?",
            (object_type, name),
        ).fetchone()
        if row is None or _normalized_sql(row[0]) != _normalized_sql(statement):
            raise ValueError(f"database schema object {name!r} is missing or incompatible")


def _existing_tables(conn: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise ValueError("foreign keys must be enabled before initializing the database")

    conn.execute("SAVEPOINT init_db")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError(f"database schema version {version} is newer than supported")
        if version == SCHEMA_VERSION:
            _validate_schema(conn)
        elif version == 2:
            conn.execute(f"ALTER TABLE part ADD COLUMN {_NO_ENRICH_COLUMN}")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            _validate_schema(conn)
        elif version == 0:
            existing = _existing_tables(conn)
            if existing:
                raise ValueError(f"refusing to initialize unversioned database with tables: {existing}")
            for _, _, statement in _SCHEMA:
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            _validate_schema(conn)
        else:
            raise ValueError(f"unsupported database schema version {version}")
        conn.execute("RELEASE init_db")
    except BaseException:
        conn.execute("ROLLBACK TO init_db")
        conn.execute("RELEASE init_db")
        raise


def main() -> None:
    conn = connect()
    try:
        init_db(conn)
        conn.commit()
        print(f"Database initialized (schema version {SCHEMA_VERSION})")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
