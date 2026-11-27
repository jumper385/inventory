import numpy as np
import pytest

from core import label, location, scanner, stock
from tests.test_intake import LCSC


@pytest.fixture
def lot(db_conn):
    part = stock.create_part(db_conn, "DS1033-15FUNSiSS-CT", description="D-Sub, Female 15 Position")
    return stock.receive_lot(db_conn, part, 30, order_ref="SO2203285895")


def decoded(image) -> list[str]:
    """Distinct codes on a label (its own code is there twice: Code 128 and DataMatrix)."""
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
    assert decoded(image) == sorted(codes)
    found = {(f.code.format, f.code.payload) for f in scanner.scan(np.array(image))}
    assert ("Data Matrix", codes[0]) in found and ("Data Matrix", codes[1]) not in found


@pytest.mark.parametrize("smallest", [False, True])
def test_datamatrix_never_makes_the_label_taller(db_conn, lot, smallest):
    """The DataMatrix takes the height the text and barcodes need, not more, down to the
    smallest label: one title line and one barcode."""
    title, desc, codes = ("x", "", ["S_000000000001"]) if smallest else label.content(
        db_conn, "part_lot", lot)
    span = label._modules(codes[0], label.zxingcpp.BarcodeFormat.DataMatrix,
                          force_square=True).shape[0] + 2
    width = label.WIDTH - 2 * label.MARGIN - span * label.MATRIX_MAX_MODULE
    text_height = label._text_and_bars(title, desc, codes, width).height + 2 * label.MARGIN
    assert label.render(title, desc, codes).height == text_height


def test_location_label_and_long_text(db_conn):
    shelf = location.create_path(db_conn, "location", "ARCHIVE_L0_B1")
    assert decoded(label.label_image(db_conn, "location", shelf)) == [label.code("location", shelf)]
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
    assert decoded(printed[0]) == [label.code("part", part)]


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
