import sqlite3
from contextlib import closing

import pytest

from core import db, stock
from scripts import import_partdb

RS, GS, EOT = "\x1e", "\x1d", "\x04"
DIGIKEY = f"[)>{RS}06{GS}PMYREF{GS}1PRC0805FR-07715RL{GS}30P311-715CRCT-ND{GS}Q5000{GS}11ZPICK{RS}{EOT}"
LCSC = "{pbn:PICK1,on:SO1,pc:C77827,pm:DS1033,qty:30}"

# Only the Part-DB columns the importer reads, with Part-DB's table names.
PARTDB = f"""
CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, parent_id INT, name TEXT);
CREATE TABLE storelocations (id INTEGER PRIMARY KEY AUTOINCREMENT, parent_id INT, name TEXT);
CREATE TABLE manufacturers (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE suppliers (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE parts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, description TEXT,
    manufacturer_product_number TEXT, id_category INT, id_manufacturer INT);
CREATE TABLE orderdetails (id INTEGER PRIMARY KEY, part_id INT, id_supplier INT,
    supplierpartnr TEXT, supplier_product_url TEXT);
CREATE TABLE part_lots (id INTEGER PRIMARY KEY AUTOINCREMENT, id_part INT, id_store_location INT,
    amount REAL, description TEXT, comment TEXT, expiration_date TEXT, instock_unknown INT,
    vendor_barcode TEXT);
{"".join(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY);" for table in import_partdb.SKIPPED)}
INSERT INTO categories VALUES (3, NULL, 'Resistors'), (2, 3, 'Thick Film');
INSERT INTO storelocations VALUES (8, NULL, 'Archive_L3'), (4, 8, 'ARCHIVE_L3_B0');
INSERT INTO manufacturers VALUES (1, 'Yageo');
INSERT INTO suppliers VALUES (1, 'LCSC'), (2, 'DigiKey');
INSERT INTO parts VALUES (5, 'RC0805FR-07715RL', ' 715R 0805 ', 'RC0805FR-07715RL', 2, 1),
                         (9, 'DS1033', '', NULL, NULL, NULL);
INSERT INTO orderdetails VALUES (11, 5, 2, '311-715CRCT-ND', ''), (12, 9, 1, 'C77827', NULL);
INSERT INTO part_lots VALUES
    (63, 5, 4, 5000, 'SO123', NULL, NULL, 0, '{DIGIKEY}'),
    (7, 9, NULL, 2.5, '', ' keep dry ', '2026-10-12', 1, '{LCSC}');
DELETE FROM parts WHERE id = 99;
"""


@pytest.fixture
def source():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(PARTDB)
        yield conn


def test_import_keeps_ids_and_links(source, db_conn):
    counts = import_partdb.import_all(source, db_conn)
    assert counts == {"categories": 2, "locations": 2, "parts": 2, "vendor parts": 2, "lots": 2}
    rows = lambda sql: [tuple(row) for row in db_conn.execute(sql)]  # noqa: E731
    assert rows("SELECT id, parent_id, name FROM location ORDER BY id") == [
        (4, 8, "ARCHIVE_L3_B0"), (8, None, "Archive_L3")]
    assert rows("SELECT id, mpn, manufacturer, description, category_id FROM part ORDER BY id") == [
        (5, "RC0805FR-07715RL", "Yageo", "715R 0805", 2), (9, None, None, None, None)]
    assert rows("SELECT id, vendor, vendor_pn, url FROM vendor_part ORDER BY id") == [
        (11, "digikey", "311-715CRCT-ND", None), (12, "lcsc", "C77827", None)]
    assert rows("SELECT id, part_id, location_id, quantity, order_ref, raw_scan, vendor_part_id "
                "FROM part_lot ORDER BY id") == [
        (7, 9, None, 2, None, LCSC, 12), (63, 5, 4, 5000, "SO123", DIGIKEY, 11)]
    [(reason, delta, note)] = rows(
        "SELECT reason, qty_delta, note FROM stock_movement WHERE part_lot_id = 7")
    assert (reason, delta) == ("intake", 2)
    assert note == ("Imported from Part-DB; expires 2026-10-12; stock unknown in Part-DB; "
                    "Part-DB amount 2.5; comment: keep dry")
    assert stock.lot_history(db_conn, 63)[0]["to_location_id"] == 4


def test_import_refuses_non_empty_target(source, db_conn):
    db_conn.execute("INSERT INTO location (name) VALUES ('Existing')")
    with pytest.raises(SystemExit, match="already has location rows"):
        import_partdb.import_all(source, db_conn)


def test_failed_row_is_named_and_nothing_is_kept(source, db_conn):
    source.execute("UPDATE orderdetails SET supplierpartnr = ' ' WHERE id = 12")
    with pytest.raises(import_partdb.ImportFailed, match="orderdetails id 12"):
        import_partdb.import_all(source, db_conn)
    db_conn.rollback()
    assert db_conn.execute("SELECT count(*) FROM part").fetchone()[0] == 0


def test_warns_about_ids_of_deleted_records(source):
    source.execute("INSERT INTO part_lots (id, id_part, amount) VALUES (70, 5, 1)")
    source.execute("DELETE FROM part_lots WHERE id = 70")
    [warning] = import_partdb.warnings(source)
    assert "part_lots" in warning and "up to 70" in warning


def test_cli_dry_run_writes_nothing(source, tmp_path, monkeypatch, capsys):
    path = tmp_path / "partdb.db"
    with closing(sqlite3.connect(path)) as copy:
        source.backup(copy)
    target = tmp_path / "inventory.sqlite3"
    monkeypatch.setattr("sys.argv", ["import", str(path), "--db", str(target), "--dry-run"])
    import_partdb.main()
    assert "Dry run" in capsys.readouterr().out and not target.exists()
    monkeypatch.setattr("sys.argv", ["import", str(path), "--db", str(target)])
    import_partdb.main()
    with closing(db.connect(target)) as conn:
        assert conn.execute("SELECT count(*) FROM part_lot").fetchone()[0] == 2
