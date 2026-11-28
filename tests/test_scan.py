import cv2
import numpy as np
import pytest
import zxingcpp

from core import scanner
from core.label import Label, read_label
from core.scanner import ecia

RS, GS, EOT = ecia.RS, ecia.GS, ecia.EOT
DIGIKEY = (
    f"[)>{RS}06{GS}P296-1395-1-ND{GS}1PNE555DR{GS}30P296-1395-1-ND{GS}KPO-42{GS}"
    f"1K71234567{GS}10K81234567{GS}9D2301{GS}1TLOT7{GS}4LMY{GS}Q25{GS}11ZPICK{GS}"
    f"12Z1234567{GS}13Z7654321{GS}20Z{'0' * 20}{RS}{EOT}"
)
MOUSER = (
    f">[)>06{GS}KPO-42{GS}14K001{GS}P595-NE555DR{GS}1PNE555DR{GS}Q100{GS}"
    f"11K12345678{GS}4LMY{GS}1VTexas Instruments{RS}{EOT}"
)
OTHER = f"[)>{RS}06{GS}PABC-1{GS}1PLM358{GS}Q7{GS}KPO-9{RS}{EOT}"
# Newer Digi-Key labels: P is your own customer reference, 30P the Digi-Key part number.
DIGIKEY_REF = f"[)>{RS}06{GS}PLED2{GS}1P156120AS82500{GS}30P732-11417-1-ND{GS}Q145{GS}11ZPICK{RS}{EOT}"
LCSC = "{pbn:PICK2109,on:SO2109013517,pc:C137691,pm:RC0603FR-0766K5L,qty:1000,mc:,cc:1}"


def png(*payloads: str, symbology=zxingcpp.BarcodeFormat.DataMatrix) -> bytes:
    tiles = []
    for payload in payloads:
        symbol = zxingcpp.create_barcode(payload, symbology)
        tile = np.array(zxingcpp.write_barcode_to_image(symbol, scale=6))
        tiles.append(cv2.copyMakeBorder(tile, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255))
    height = max(tile.shape[0] for tile in tiles)
    row = np.hstack([cv2.copyMakeBorder(t, 0, height - t.shape[0], 0, 0,
                                        cv2.BORDER_CONSTANT, value=255) for t in tiles])
    return cv2.imencode(".png", row)[1].tobytes()


def test_ecia_fields_tolerate_control_pictures_and_mouser_prefix():
    pictures = DIGIKEY.replace(RS, "␞").replace(GS, "␝").replace(EOT, "␄")
    assert ecia.fields(pictures) == ecia.fields(DIGIKEY)
    assert ecia.fields(DIGIKEY)["11Z"] == "PICK"
    assert ecia.fields(MOUSER)["1V"] == "Texas Instruments"
    assert ecia.fields("L12") is None


@pytest.mark.parametrize(("payload", "expected"), [
    (DIGIKEY, dict(vendor="digikey", mpn="NE555DR", manufacturer=None,
                   vendor_pn="296-1395-1-ND", quantity=25, order_ref="71234567")),
    (MOUSER, dict(vendor="mouser", mpn="NE555DR", manufacturer="Texas Instruments",
                  vendor_pn="595-NE555DR", quantity=100, order_ref="12345678")),
    (OTHER, dict(vendor="other", mpn="LM358", manufacturer=None,
                 vendor_pn="ABC-1", quantity=7, order_ref="PO-9")),
    (DIGIKEY_REF, dict(vendor="digikey", mpn="156120AS82500", vendor_pn="732-11417-1-ND")),
    (LCSC, dict(vendor="lcsc", mpn="RC0603FR-0766K5L", manufacturer=None,
                vendor_pn="C137691", quantity=1000, order_ref="SO2109013517")),
])
def test_parse_vendor_labels(payload, expected):
    part = scanner.parse(payload)
    assert part is not None
    assert {key: getattr(part, key) for key in expected} == expected
    assert part.raw == payload


def test_parse_unknown_payload():
    assert scanner.parse("L12") is None
    # ECIA without a part number (1P or P) is not a part record: our own location labels.
    assert scanner.parse(f"[)>{RS}06{GS}Qmany{RS}{EOT}") is None


def test_decode_finds_every_code_with_its_box():
    codes = scanner.decode(png(DIGIKEY, MOUSER))
    assert {code.payload for code in codes} == {DIGIKEY, MOUSER}
    for code in codes:
        assert code.format == "Data Matrix"
        assert len(code.box) == 4


def test_decode_rejects_non_images():
    for data in (b"", b"not an image"):
        with pytest.raises(ValueError):
            scanner.decode(data)


def test_scan_image_api(client):
    response = client.post("/scan/image", files={"file": ("label.png", png(DIGIKEY), "image/png")})
    assert response.status_code == 200
    [found] = response.json()
    assert found["code"]["payload"] == DIGIKEY
    assert found["part"]["vendor"] == "digikey"
    assert client.post("/scan/image", files={"file": ("x.png", b"junk", "image/png")}).status_code == 422


@pytest.mark.parametrize(("text", "expected"), [
    ("L12", Label("part_lot", 12)), ("L_00000000000012", Label("part_lot", 12)),
    (" p_00000000000042 ", Label("part", 42)), ("S_000000000007", Label("location", 7)),
    ("B3", Label("build_session", 3)), ("L0", None), ("L_", None), ("X12", None), (MOUSER, None),
])
def test_read_label_accepts_short_and_partdb_forms(text, expected):
    assert read_label(text) == expected


def test_decode_reads_our_code128_labels():
    [found] = scanner.scan(png("L_00000000000063", symbology=zxingcpp.BarcodeFormat.Code128))
    assert found.code.format == "Code 128"
    assert found.label == Label("part_lot", 63) and found.part is None


def test_scan_text_api(client):
    assert client.post("/scan/text", json={"payload": MOUSER}).json()["part"]["vendor"] == "mouser"
    assert client.post("/scan/text", json={"payload": "L12"}).json() == {
        "label": {"table": "part_lot", "id": 12}, "part": None}
    assert client.post("/scan/text", json={"payload": "hello"}).json() == {"label": None, "part": None}
    assert client.post("/scan/text", json={"payload": ""}).status_code == 422
