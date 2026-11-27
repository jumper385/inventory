"""Import a Part-DB SQLite database, keeping its IDs so existing labels stay valid.

    python scripts/import_partdb.py /tmp/partdb.db --dry-run   # check only, writes nothing
    python scripts/import_partdb.py /tmp/partdb.db             # into INVENTORY_DB (inventory.sqlite3)
    python scripts/import_partdb.py /tmp/partdb.db --db other.sqlite3

Imported, each under its Part-DB ID: categories, storage locations, parts (with manufacturer),
supplier part numbers (as vendor parts) and part lots. Every lot gets an intake movement.
A lot's description becomes its order_ref and its vendor barcode its raw_scan.
Not imported: footprints, parameters, attachments, prices, projects and Part-DB's log.
The source is opened read-only, the target must be empty, and the import is one transaction.
"""

import argparse
import re
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # allow `python scripts/...`
from core import db, location, records, scanner, stock  # noqa: E402
from core.db import LotStatus, LotType, MovementReason  # noqa: E402

TARGET_TABLES = ("category", "location", "part", "vendor_part", "part_lot")
SKIPPED = ("footprints", "parameters", "attachments", "pricedetails", "projects", "log")
NOTE = "Imported from Part-DB"


class ImportFailed(Exception):
    pass


@contextmanager
def source_row(table: str, row_id: int) -> Iterator[None]:
    """Name the Part-DB record when one can't be imported."""
    try:
        yield
    except (sqlite3.IntegrityError, ValueError) as error:
        raise ImportFailed(f"Part-DB {table} id {row_id}: {error}") from error


def open_source(path: str) -> sqlite3.Connection:
    if not Path(path).is_file():
        raise SystemExit(f"No such file: {path}")
    source = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    return source


def text(value: object) -> str | None:
    """Trimmed text, with blanks as None."""
    return None if value is None else str(value).strip() or None


def vendor_slug(name: str) -> str:
    """'DigiKey' -> 'digikey', matching the vendor names the scanner produces."""
    return re.sub(r"[^a-z0-9]", "", name.lower()) or name


def parents_first(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    by_id, ordered, done = {row["id"]: row for row in rows}, [], set()

    def visit(row: sqlite3.Row) -> None:
        if row["id"] not in done:
            if row["parent_id"] in by_id:
                visit(by_id[row["parent_id"]])
            done.add(row["id"])
            ordered.append(row)

    for row in rows:
        visit(row)
    return ordered


def import_tree(source: sqlite3.Connection, conn: sqlite3.Connection,
                source_table: str, table: location.Tree) -> int:
    rows = source.execute(f"SELECT id, parent_id, name FROM {source_table}").fetchall()
    for row in parents_first(rows):
        with source_row(source_table, row["id"]):
            location.create_node(conn, table, {
                "id": row["id"], "name": row["name"], "parent_id": row["parent_id"]})
    return len(rows)


def import_parts(source: sqlite3.Connection, conn: sqlite3.Connection) -> int:
    rows = source.execute(
        "SELECT p.id, p.name, p.manufacturer_product_number AS mpn, p.description, "
        "p.id_category, m.name AS manufacturer FROM parts p "
        "LEFT JOIN manufacturers m ON m.id = p.id_manufacturer").fetchall()
    for row in rows:
        with source_row("parts", row["id"]):
            records._insert(conn, "part", {
                "id": row["id"], "name": row["name"], "mpn": text(row["mpn"]),
                "manufacturer": text(row["manufacturer"]),
                "description": text(row["description"]), "category_id": row["id_category"]})
    return len(rows)


def import_vendor_parts(source: sqlite3.Connection, conn: sqlite3.Connection) -> int:
    rows = source.execute(
        "SELECT o.id, o.part_id, o.supplierpartnr, o.supplier_product_url, s.name AS supplier "
        "FROM orderdetails o JOIN suppliers s ON s.id = o.id_supplier").fetchall()
    for row in rows:
        with source_row("orderdetails", row["id"]):
            records._insert(conn, "vendor_part", {
                "id": row["id"], "part_id": row["part_id"],
                "vendor": vendor_slug(row["supplier"]), "vendor_pn": text(row["supplierpartnr"]),
                "url": text(row["supplier_product_url"])})
    return len(rows)


def matching_vendor_part(conn: sqlite3.Connection, part_id: int, raw: str | None) -> int | None:
    """The lot's vendor part, when its saved vendor barcode names one of this part's."""
    scanned = scanner.parse(raw) if raw else None
    if scanned is None or scanned.vendor_pn is None:
        return None
    row = conn.execute(
        "SELECT id FROM vendor_part WHERE vendor = ? AND vendor_pn = ? AND part_id = ?",
        (scanned.vendor, scanned.vendor_pn, part_id)).fetchone()
    return row["id"] if row else None


def lot_note(row: sqlite3.Row, quantity: int) -> str:
    extras = [f"expires {row['expiration_date']}" if row["expiration_date"] else None,
              "stock unknown in Part-DB" if row["instock_unknown"] else None,
              f"Part-DB amount {row['amount']}" if quantity != row["amount"] else None,
              f"comment: {row['comment'].strip()}" if text(row["comment"]) else None]
    return "; ".join([NOTE, *filter(None, extras)])


def import_lots(source: sqlite3.Connection, conn: sqlite3.Connection) -> int:
    rows = source.execute("SELECT * FROM part_lots ORDER BY id").fetchall()
    for row in rows:
        quantity, raw = round(row["amount"] or 0), row["vendor_barcode"] or None
        with source_row("part_lots", row["id"]):
            stock.write_lot(conn, None, {
                "id": row["id"], "part_id": row["id_part"],
                "location_id": row["id_store_location"], "quantity": quantity,
                "status": LotStatus.ACTIVE, "lot_type": LotType.OTHER,
                "order_ref": text(row["description"]), "raw_scan": raw,
                "vendor_part_id": matching_vendor_part(conn, row["id_part"], raw),
            }, stock.LotChange(MovementReason.INTAKE, lot_note(row, quantity)))
    return len(rows)


def import_all(source: sqlite3.Connection, conn: sqlite3.Connection) -> dict[str, int]:
    for table in TARGET_TABLES:
        if conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise SystemExit(f"Target database already has {table} rows; import into an empty one")
    with records.atomic(conn):
        return {
            "categories": import_tree(source, conn, "categories", "category"),
            "locations": import_tree(source, conn, "storelocations", "location"),
            "parts": import_parts(source, conn),
            "vendor parts": import_vendor_parts(source, conn),
            "lots": import_lots(source, conn),
        }


def warnings(source: sqlite3.Connection) -> list[str]:
    """IDs Part-DB handed out to since-deleted records; a label may exist for them."""
    found = []
    for table in ("parts", "part_lots", "storelocations"):
        sequence = source.execute(
            "SELECT seq FROM sqlite_sequence WHERE name = ?", (table,)).fetchone()
        highest = source.execute(f"SELECT max(id) FROM {table}").fetchone()[0] or 0
        if sequence and sequence[0] > highest:
            found.append(f"{table}: Part-DB issued IDs up to {sequence[0]} but the highest "
                         f"remaining is {highest}; new records here will reuse those IDs")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", help="Part-DB SQLite file (e.g. a copy of var/db/app.db)")
    parser.add_argument("--db", help=f"target database (default: {db.DB_PATH})")
    parser.add_argument("--dry-run", action="store_true", help="import into memory only")
    args = parser.parse_args()
    target = ":memory:" if args.dry_run else args.db
    with closing(open_source(args.source)) as source, closing(db.connect(target)) as conn:
        db.init_db(conn)
        try:
            counts = import_all(source, conn)
        except ImportFailed as error:
            conn.rollback()
            raise SystemExit(f"Import failed, nothing written. {error}") from None
        conn.commit()
        skipped = {t: source.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in SKIPPED}
        notes = warnings(source)
    print(("Dry run, nothing written. " if args.dry_run else "") + "Imported: "
          + ", ".join(f"{count} {name}" for name, count in counts.items()))
    print("Not imported: " + ", ".join(f"{count} {name}" for name, count in skipped.items()))
    for note in notes:
        print("Warning:", note)


if __name__ == "__main__":
    main()
