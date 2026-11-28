import numpy as np
import pytest

from core import label, location, scanner, stock
from tests.test_intake import LCSC


@pytest.fixture
def lot(db_conn):
    part = stock.create_part(db_conn, "DS1033-15FUNSiSS-CT", description="D-Sub, Female 15 Position")
    return stock.receive_lot(db_conn, part, 30, order_ref="SO2203285895")


def decoded(image) -> list[str]:
    """Distinct code payloads on a label (Code 128 per code, plus the ECIA DataMatrix)."""
    return sorted({found.code.payload for found in scanner.scan(np.array(image))})


def test_codes_use_the_partdb_form_and_read_back(db_conn):
    assert label.code("part_lot", 12) == "L_00000000000012"
    assert label.code("location", 7) == "S_000000000007"
    assert label.read_label(label.code("part", 42)) == label.Label("part", 42)


def test_lot_label_has_text_and_both_barcodes(db_conn, lot):
    title, desc, codes = label.content(db_conn, "part_lot", lot)
    assert (title, desc) == ("DS1033-15FUNSiSS-CT", "D-Sub, Female 15 Position · SO2203285895")
    assert codes == [label.code("part_lot", lot), label.code("part", 1)]
    image = label.label_image(db_conn, "part_lot", lot)
    assert image.width == label.WIDTH
    matrix = label.payload(db_conn, "part_lot", lot)
    assert decoded(image) == sorted(codes + [matrix])
    found = {(f.code.format, f.code.payload) for f in scanner.scan(np.array(image))}
    assert ("Data Matrix", matrix) in found and ("Data Matrix", codes[0]) not in found


def test_datamatrix_is_a_generic_ecia_label(db_conn, lot):
    """The DataMatrix reads as a normal ECIA label outside this system, and resolves
    back to the record here through the custom CODE_DI field."""
    payload = label.payload(db_conn, "part_lot", lot)
    assert scanner.ecia.fields(payload) == {
        "1P": "DS1033-15FUNSiSS-CT", "Q": "30", "K": "SO2203285895",
        label.CODE_DI: label.code("part_lot", lot)}
    scanned = scanner.parse(payload)
    assert (scanned.vendor, scanned.mpn, scanned.quantity, scanned.order_ref) == (
        "other", "DS1033-15FUNSiSS-CT", 30, "SO2203285895")
    assert label.read_label(payload) == label.Label("part_lot", lot)
    # A location label carries only our code, so it does not parse as a part.
    shelf = location.create_path(db_conn, "location", "BENCH")
    shelf_payload = label.payload(db_conn, "location", shelf)
    assert scanner.parse(shelf_payload) is None
    assert label.read_label(shelf_payload) == label.Label("location", shelf)


@pytest.mark.parametrize("smallest", [False, True])
def test_datamatrix_never_makes_the_label_taller(db_conn, lot, smallest):
    """The DataMatrix takes the height the text and barcodes need, not more, down to the
    smallest label: one title line and one barcode."""
    if smallest:
        title, desc, codes, matrix = "x", "", ["S_000000000001"], "S_000000000001"
    else:
        title, desc, codes = label.content(db_conn, "part_lot", lot)
        matrix = label.payload(db_conn, "part_lot", lot)
    span = label._modules(matrix, label.zxingcpp.BarcodeFormat.DataMatrix,
                          force_square=True).shape[0] + 2
    width = label.WIDTH - 2 * label.MARGIN - span * label.MATRIX_MAX_MODULE
    text_height = label._text_and_bars(title, desc, codes, width).height + 2 * label.MARGIN
    assert label.render(title, desc, codes, matrix).height == text_height


def test_location_label_and_long_text(db_conn):
    shelf = location.create_path(db_conn, "location", "ARCHIVE_L0_B1")
    assert decoded(label.label_image(db_conn, "location", shelf)) == sorted(
        [label.code("location", shelf), label.payload(db_conn, "location", shelf)])
    font = label._font(label.TITLE_SIZE)
    lines = label._wrap("word " * 200 + "X" * 300, font, label.TITLE_LINES, 500)
    assert len(lines) == label.TITLE_LINES and lines[-1].endswith("...")


def test_label_api_preview_and_print(client, monkeypatch):
    part = client.post("/parts", json={"name": "NE555DR"}).json()["id"]
    lot = client.post("/lots", json={"part_id": part, "quantity": 5}).json()["id"]
    preview = client.get(f"/labels/part_lot/{lot}.png")
    assert preview.status_code == 200 and preview.headers["content-type"] == "image/png"
    assert client.get("/labels/part_lot/999.png").status_code == 404
    monkeypatch.delenv("BROTHER_QL_PRINTER", raising=False)
    failed = client.post(f"/labels/part/{part}/print")
    assert failed.status_code == 503 and "BROTHER_QL_PRINTER" in failed.json()["detail"]
    printed = []
    monkeypatch.setattr(label, "print_image", printed.append)
    assert client.post(f"/labels/part/{part}/print").json() == {"printed": label.code("part", part)}
    payloads = decoded(printed[0])
    assert label.code("part", part) in payloads
    matrix = next(text for text in payloads if text != label.code("part", part))
    assert label.read_label(matrix) == label.Label("part", part)
    assert scanner.parse(matrix).mpn == "NE555DR"


def test_intake_can_print_and_a_printer_failure_keeps_the_lot(client, monkeypatch):
    printed = []
    monkeypatch.setattr(label, "print_image", printed.append)
    received = client.post("/intake", json={"payload": LCSC, "print_label": True})
    assert received.status_code == 201 and received.json()["print_error"] is None
    assert label.code("part_lot", received.json()["lot"]["id"]) in decoded(printed[0])

    def broken(image):
        raise OSError("printer unplugged")
    monkeypatch.setattr(label, "print_image", broken)
    again = client.post("/intake", json={"payload": LCSC, "allow_duplicate": True,
                                         "print_label": True})
    assert again.status_code == 201 and again.json()["print_error"] == "printer unplugged"
    assert client.get(f"/lots/{again.json()['lot']['id']}").status_code == 200
