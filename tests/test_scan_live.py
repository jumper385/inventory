"""The intake bench against the API it drives (in-process via the test client)."""

import numpy as np
import pytest

from core import label, scanner, vendor
from core.scanner.record import Code, Scan
from core.vendor.record import Offer
from scripts import scan_live
from tests.test_intake import DIGIKEY_REEL, MOUSER


def seen(*payloads: str) -> list[Scan]:
    """What the camera would report with these codes in view."""
    box = ((0, 0), (10, 0), (10, 10), (0, 10))
    return [Scan(Code("Data Matrix", text, box), scanner.parse(text), label.read_label(text))
            for text in payloads]


@pytest.fixture
def bench(client):
    return scan_live.Bench(scan_live.Api(client))


@pytest.fixture
def shelf(client):
    return client.post("/locations/path", json={"path": "Archive->B0"}).json()["id"]


def test_r_receives_and_shelves_in_one_press(bench, shelf, client):
    message = scan_live.act(bench, seen(DIGIKEY_REEL, label.code("location", shelf)))
    assert message == f"received lot 1: 5000 x reel; lot 1 -> shelf {shelf}"
    assert client.get("/lots/1").json()["location_id"] == shelf
    [movement] = client.get("/lots/1/movements").json()
    assert (movement["reason"], movement["to_location_id"]) == ("intake", shelf)


def test_repeat_label_needs_capital_r(bench):
    scan_live.act(bench, seen(DIGIKEY_REEL))
    assert "Press a" in scan_live.act(bench, seen(DIGIKEY_REEL))
    assert scan_live.act(bench, seen(DIGIKEY_REEL), again=True).startswith("received lot 2")


def test_shelf_scan_puts_away_the_current_or_scanned_lot(bench, shelf, client):
    other = client.post("/locations/path", json={"path": "Archive->B1"}).json()["id"]
    scan_live.act(bench, seen(MOUSER))
    assert scan_live.act(bench, seen(label.code("location", shelf))) == f"lot 1 -> shelf {shelf}"
    scan_live.act(bench, seen(DIGIKEY_REEL))
    scan_live.act(bench, seen(label.code("part_lot", 1), label.code("part", 1),
                              label.code("location", other)))
    assert (client.get("/lots/1").json()["location_id"],
            client.get("/lots/2").json()["location_id"]) == (other, None)


def test_refusals_change_nothing(bench, shelf, client):
    assert "Several labels" in scan_live.act(bench, seen(DIGIKEY_REEL, MOUSER))
    assert "Nothing to do" in scan_live.act(bench, seen("hello"))
    scan_live.act(bench, seen(DIGIKEY_REEL))
    assert scan_live.act(bench, seen("S_000000000999")).startswith("Not done")
    assert client.get("/lots/1").json()["location_id"] is None


def test_e_enriches_the_part_in_view(bench, client, monkeypatch):
    part = client.post("/parts", json={"name": "X", "mpn": "CL05A474KA5NNNC"}).json()
    offer = Offer(vendor="mouser", vendor_pn="187-CL05A474KA5NNNC", mpn="CL05A474KA5NNNC",
                  manufacturer="Samsung Electro-Mechanics", description="CAP CER 4.7UF",
                  url=None, raw={})
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [offer])
    message = scan_live.enrich_view(bench, seen(label.code("part", part["id"])))
    assert "enriched: " in message and "187-CL05A474KA5NNNC" in message
    assert client.get(f"/parts/{part['id']}").json()["description"] == "CAP CER 4.7UF"
    assert "Show one" in scan_live.enrich_view(bench, [])
    assert "doesn't exist yet" in scan_live.enrich_view(bench, seen(DIGIKEY_REEL))


def test_panel_says_what_r_would_do(bench, shelf):
    [vendor_scan] = seen(DIGIKEY_REEL)
    assert bench.describe(vendor_scan) == [("  r -> new part: 5000 x reel", scan_live.GREEN)]
    scan_live.act(bench, seen(DIGIKEY_REEL, label.code("location", shelf)))
    assert "ALREADY RECEIVED as lot [1]" in bench.describe(vendor_scan)[1][0]
    [lot, place, missing] = seen(label.code("part_lot", 1), label.code("location", shelf), "S9")
    assert bench.describe(lot) == [("  RC0805FR-07715RL, 5000 @ B0", scan_live.BLUE)]
    assert bench.describe(place) == [("  B0", scan_live.BLUE)]
    assert bench.describe(missing) == [("  not in the database", scan_live.ORANGE)]
    frame = np.zeros((480, 640, 3), np.uint8)
    assert scan_live.compose(frame, seen(DIGIKEY_REEL), "status", bench).shape[0] == 720


def test_p_prints_what_is_in_view_else_the_current_lot(bench, shelf, monkeypatch):
    printed = []
    monkeypatch.setattr(label, "print_image", printed.append)  # the server runs in-process
    assert scan_live.print_label(bench, []).startswith("Nothing to print")
    assert "printed" not in scan_live.act(bench, seen(DIGIKEY_REEL))  # receiving never prints
    assert printed == []
    lot, part, place = label.code("part_lot", 1), label.code("part", 1), label.code("location", shelf)
    assert scan_live.print_label(bench, []) == f"printed {lot}"
    assert scan_live.print_label(bench, seen(part, lot, place)) == f"printed {lot}"
    assert scan_live.print_label(bench, seen(place)) == f"printed {place}"
    assert scan_live.print_label(bench, seen(part)) == f"printed {part}"
    # The printed labels resolve back through their Code 128s and the ECIA DataMatrix alike.
    assert [{c.label for c in scanner.scan(np.array(i))} for i in printed] == [
        {label.Label("part_lot", 1), label.Label("part", 1)},
        {label.Label("part_lot", 1), label.Label("part", 1)},
        {label.Label("location", shelf)}, {label.Label("part", 1)}]
    assert scan_live.print_label(bench, seen("L_00000000000999")).startswith("Not printed")


def test_ecia_lot_label_in_view_is_a_lot_not_a_vendor_label(bench, shelf, client):
    """Our DataMatrix parses as a generic ECIA part AND resolves as our label; the bench
    must treat it as the lot, never as something to receive."""
    scan_live.act(bench, seen(DIGIKEY_REEL))
    ecia = scanner.ecia
    matrix = (f"[)>{ecia.RS}06{ecia.GS}1PRC0805FR-07715RL{ecia.GS}Q5000{ecia.GS}"
              f"{label.CODE_DI}{label.code('part_lot', 1)}{ecia.RS}{ecia.EOT}")
    [found] = seen(matrix)
    assert found.part and found.part.vendor == "other"
    assert found.label == label.Label("part_lot", 1)
    assert bench.describe(found) == [("  RC0805FR-07715RL, 5000 @ no location", scan_live.BLUE)]
    assert scan_live.act(bench, seen(matrix, label.code("location", shelf))) == (
        f"lot 1 -> shelf {shelf}")
    assert client.get("/lots/1").json()["location_id"] == shelf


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
