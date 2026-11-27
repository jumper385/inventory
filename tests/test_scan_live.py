import numpy as np
import pytest

from core import label, location, scanner, stock
from core.scanner.record import Code, Scan
from scripts import scan_live
from tests.test_intake import DIGIKEY_REEL, MOUSER


def seen(*payloads: str) -> list[Scan]:
    """What the camera would report with these codes in view."""
    box = ((0, 0), (10, 0), (10, 10), (0, 10))
    return [Scan(Code("Data Matrix", text, box), scanner.parse(text), label.read_label(text))
            for text in payloads]


@pytest.fixture
def bench(db_conn):
    return scan_live.Bench(db_conn)


@pytest.fixture
def shelf(db_conn):
    return location.create_path(db_conn, "location", "Archive->B0")


def lot_row(bench, lot_id):
    return bench.conn.execute("SELECT * FROM part_lot WHERE id = ?", (lot_id,)).fetchone()


def test_r_receives_and_shelves_in_one_press(bench, shelf):
    message = scan_live.act(bench, seen(DIGIKEY_REEL, label.code("location", shelf)))
    assert message == f"received lot 1: 5000 x reel; lot 1 -> shelf {shelf}"
    bench.conn.rollback()  # act committed; nothing left to roll back
    assert lot_row(bench, 1)["location_id"] == shelf
    assert [m["reason"] for m in stock.lot_history(bench.conn, 1)] == ["intake", "move"]


def test_repeat_label_needs_capital_r(bench):
    scan_live.act(bench, seen(DIGIKEY_REEL))
    assert "Press R" in scan_live.act(bench, seen(DIGIKEY_REEL))
    assert scan_live.act(bench, seen(DIGIKEY_REEL), again=True).startswith("received lot 2")


def test_shelf_scan_puts_away_the_current_or_scanned_lot(bench, shelf, db_conn):
    other = location.create_path(db_conn, "location", "Archive->B1")
    scan_live.act(bench, seen(MOUSER))
    assert scan_live.act(bench, seen(label.code("location", shelf))) == f"lot 1 -> shelf {shelf}"
    scan_live.act(bench, seen(DIGIKEY_REEL))
    scan_live.act(bench, seen(label.code("part_lot", 1), label.code("part", 1),
                              label.code("location", other)))
    assert (lot_row(bench, 1)["location_id"], lot_row(bench, 2)["location_id"]) == (other, None)


def test_refusals_change_nothing(bench, shelf):
    assert "Several labels" in scan_live.act(bench, seen(DIGIKEY_REEL, MOUSER))
    assert "Nothing to do" in scan_live.act(bench, seen("hello"))
    scan_live.act(bench, seen(DIGIKEY_REEL))
    assert scan_live.act(bench, seen("S_000000000999")).startswith("Not done")
    assert lot_row(bench, 1)["location_id"] is None


def test_panel_says_what_r_would_do(bench, shelf):
    [vendor] = seen(DIGIKEY_REEL)
    assert bench.describe(vendor) == [("  r -> new part: 5000 x reel", scan_live.GREEN)]
    scan_live.act(bench, seen(DIGIKEY_REEL, label.code("location", shelf)))
    assert "ALREADY RECEIVED as lot [1]" in bench.describe(vendor)[1][0]
    [lot, place, missing] = seen(label.code("part_lot", 1), label.code("location", shelf), "S9")
    assert bench.describe(lot) == [("  RC0805FR-07715RL, 5000 @ B0", scan_live.BLUE)]
    assert bench.describe(place) == [("  B0", scan_live.BLUE)]
    assert bench.describe(missing) == [("  not in the database", scan_live.ORANGE)]
    frame = np.zeros((480, 640, 3), np.uint8)
    assert scan_live.compose(frame, seen(DIGIKEY_REEL), "status", bench).shape[0] == 720


def test_p_prints_what_is_in_view_else_the_current_lot(bench, shelf, monkeypatch):
    printed = []
    monkeypatch.setattr(label, "print_image", printed.append)
    assert scan_live.print_label(bench, []).startswith("Nothing to print")
    assert "printed" not in scan_live.act(bench, seen(DIGIKEY_REEL))  # receiving never prints
    assert printed == []
    lot, part, place = label.code("part_lot", 1), label.code("part", 1), label.code("location", shelf)
    assert scan_live.print_label(bench, []) == f"printed {lot}"
    assert scan_live.print_label(bench, seen(part, lot, place)) == f"printed {lot}"
    assert scan_live.print_label(bench, seen(place)) == f"printed {place}"
    assert scan_live.print_label(bench, seen(part)) == f"printed {part}"
    assert [sorted(c.code.payload for c in scanner.scan(np.array(i))) for i in printed] == [
        [lot, part], [lot, part], [place], [part]]
    assert scan_live.print_label(bench, seen("L_00000000000999")).startswith("Not printed")


def test_p_on_a_vendor_label_prints_the_lot_received_from_it(bench, monkeypatch):
    printed = []
    monkeypatch.setattr(label, "print_image", printed.append)
    assert scan_live.print_label(bench, seen(MOUSER)).endswith("press r")
    scan_live.act(bench, seen(MOUSER))
    scan_live.act(bench, seen(DIGIKEY_REEL))                       # the current lot is now 2
    assert scan_live.print_label(bench, seen(MOUSER)) == f"printed {label.code('part_lot', 1)}"
    scan_live.act(bench, seen(MOUSER), again=True)                 # a second reel, same label
    assert scan_live.print_label(bench, seen(MOUSER)) == f"printed {label.code('part_lot', 3)}"
    assert scan_live.print_label(bench, seen(MOUSER, DIGIKEY_REEL)).startswith("Several")
    assert len(printed) == 2
