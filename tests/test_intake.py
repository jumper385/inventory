import pytest

from core import intake, location, stock, vendor
from core.db import LotType
from core.scanner import parse

RS, GS, EOT = "\x1e", "\x1d", "\x04"


def ecia(*fields: str, prefix: str = f"[)>{RS}06") -> str:
    return prefix + "".join(GS + field for field in fields) + RS + EOT


DIGIKEY_REEL = ecia("P311-715CTR-ND", "1PRC0805FR-07715RL", "1K555", "Q5000", "11ZPICK")
MOUSER = ecia("K42", "14K001", "1PCL05A474KA5NNNC", "Q20", "11K093643339",
              "1VSamsung Electro-Mechanics", prefix=">[)>06")
TI_REEL = ecia("P", "1PTLV1822DR", "Q250", "1TLOT1")
LCSC = "{pbn:PICK1,on:SO1,pc:C77827,pm:DS1033,qty:30}"


@pytest.mark.parametrize(("vendor_pn", "expected"), [
    ("311-715CTR-ND", LotType.REEL), ("296-1395-2-ND", LotType.REEL),
    ("490-GRM188R61A226ME15JDKR-ND", LotType.REEL), ("1934-1472-6-ND", LotType.REEL),
    ("311-715CRCT-ND", LotType.CUT_TAPE), ("296-1395-1-ND", LotType.CUT_TAPE),
    ("296-1395-5-ND", LotType.BAG),
])
def test_guess_lot_type_from_digikey_suffix(vendor_pn, expected):
    label = ecia(f"P{vendor_pn}", "1PX", "Q1", "11ZPICK")
    assert intake.guess_lot_type(parse(label)) == expected


def test_new_label_creates_part_vendor_part_and_lot(db_conn):
    assert intake.plan(db_conn, DIGIKEY_REEL).match == "new"
    plan, lot, _ = intake.receive(db_conn, DIGIKEY_REEL, category="Resistors->Thick Film")
    part = db_conn.execute("SELECT * FROM part WHERE id = ?", (lot["part_id"],)).fetchone()
    assert (part["name"], part["mpn"], part["category_id"]) == (
        "RC0805FR-07715RL", "RC0805FR-07715RL", location.create_path(db_conn, "category",
                                                                     "Resistors->Thick Film"))
    vendor_part = db_conn.execute("SELECT * FROM vendor_part").fetchone()
    assert (vendor_part["vendor"], vendor_part["vendor_pn"]) == ("digikey", "311-715CTR-ND")
    assert (lot["quantity"], lot["lot_type"], lot["order_ref"], lot["raw_scan"]) == (
        5000, "reel", "555", DIGIKEY_REEL)
    assert lot["vendor_part_id"] == vendor_part["id"]
    [movement] = stock.lot_history(db_conn, lot["id"])
    assert (movement["reason"], movement["note"]) == ("intake", "Scanned digikey label")


def test_rescanning_a_label_is_flagged_until_confirmed(db_conn):
    _, first, _ = intake.receive(db_conn, DIGIKEY_REEL)
    again = intake.plan(db_conn, DIGIKEY_REEL)
    assert (again.match, again.duplicate_lot_ids) == ("vendor_part", [first["id"]])
    with pytest.raises(intake.DuplicateScan):
        intake.receive(db_conn, DIGIKEY_REEL)
    _, second, _ = intake.receive(db_conn, DIGIKEY_REEL, allow_duplicate=True)
    assert second["part_id"] == first["part_id"] and second["id"] != first["id"]
    assert db_conn.execute("SELECT count(*) FROM vendor_part").fetchone()[0] == 1


def test_matches_existing_part_by_mpn_and_adds_the_vendor_part(db_conn):
    part = stock.create_part(db_conn, "715R", mpn="RC0805FR-07715RL")
    other = stock.create_part(db_conn, "715R dup", mpn="RC0805FR-07715RL", manufacturer="Yageo")
    plan, lot, _ = intake.receive(db_conn, DIGIKEY_REEL)
    assert (plan.match, plan.part_id, plan.other_part_ids) == ("mpn", part, [other])
    assert db_conn.execute("SELECT part_id FROM vendor_part WHERE id = ?",
                           (lot["vendor_part_id"],)).fetchone()[0] == part


def test_mouser_label_links_the_parts_only_mouser_vendor_part(db_conn):
    part = stock.create_part(db_conn, "CL05A474KA5NNNC", mpn="CL05A474KA5NNNC")
    mouser = stock.create_vendor_part(db_conn, part, "mouser", "187-CL05A474KA5NNNC")
    plan, lot, _ = intake.receive(db_conn, MOUSER)
    assert (plan.match, lot["vendor_part_id"], lot["order_ref"], lot["lot_type"]) == (
        "mpn", mouser, "093643339", "bag")


def test_new_mouser_and_manufacturer_labels_create_no_vendor_part(db_conn):
    _, mouser_lot, _ = intake.receive(db_conn, MOUSER)
    _, ti_lot, _ = intake.receive(db_conn, TI_REEL)
    assert mouser_lot["vendor_part_id"] is None and ti_lot["vendor_part_id"] is None
    assert db_conn.execute("SELECT manufacturer FROM part WHERE id = ?",
                           (mouser_lot["part_id"],)).fetchone()[0] == "Samsung Electro-Mechanics"
    assert db_conn.execute("SELECT count(*) FROM vendor_part").fetchone()[0] == 0


def test_new_mouser_part_is_enriched_from_the_vendor_api(db_conn, monkeypatch):
    offer = vendor.Offer(vendor="mouser", vendor_pn="187-CL05A474KA5NNNC",
                         mpn="CL05A474KA5NNNC", manufacturer="Samsung Electro-Mechanics",
                         description="CAP CER 4.7UF 16V X5R 0402", url="https://mou.sr/x",
                         raw={})
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [offer])
    _, lot, note = intake.receive(db_conn, MOUSER)
    assert "mouser 187-CL05A474KA5NNNC" in note
    part = db_conn.execute("SELECT * FROM part WHERE id = ?", (lot["part_id"],)).fetchone()
    assert (part["manufacturer"], part["description"]) == (
        "Samsung Electro-Mechanics", "CAP CER 4.7UF 16V X5R 0402")
    vendor_part = db_conn.execute("SELECT * FROM vendor_part WHERE part_id = ?",
                                  (part["id"],)).fetchone()
    assert vendor_part["vendor_pn"] == "187-CL05A474KA5NNNC"
    assert lot["vendor_part_id"] == vendor_part["id"]


def test_quantity_override_and_missing_quantity(db_conn):
    no_quantity = ecia("P1-ND", "1PX1", "11ZPICK")
    with pytest.raises(ValueError, match="no quantity"):
        intake.receive(db_conn, no_quantity)
    _, lot, _ = intake.receive(db_conn, no_quantity, quantity=3, lot_type=LotType.TUBE)
    assert (lot["quantity"], lot["lot_type"]) == (3, "tube")
    with pytest.raises(ValueError, match="Not a recognised"):
        intake.plan(db_conn, "L_00000000000012")


def test_intake_api(client):
    shelf = client.post("/locations/path", json={"path": "Archive->B0"}).json()["id"]
    preview = client.post("/intake/preview", json={"payload": LCSC})
    assert preview.status_code == 200
    assert (preview.json()["match"], preview.json()["scanned"]["vendor_pn"]) == ("new", "C77827")
    received = client.post("/intake", json={
        "payload": LCSC, "location_label": f"S_{shelf:012d}"})
    assert received.status_code == 201
    lot = received.json()["lot"]
    assert (lot["quantity"], lot["location_id"], lot["raw_scan"]) == (30, shelf, LCSC)
    duplicate = client.post("/intake", json={"payload": LCSC})
    assert duplicate.status_code == 409 and duplicate.json()["lot_ids"] == [lot["id"]]
    assert client.post("/intake", json={"payload": LCSC, "allow_duplicate": True}).status_code == 201
    assert client.post("/intake", json={"payload": LCSC, "allow_duplicate": True,
                                        "location_label": "L12"}).status_code == 422
    assert client.post("/intake/preview", json={"payload": "hello"}).status_code == 422
