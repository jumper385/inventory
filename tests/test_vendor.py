"""Vendor search: parsing, configuration gating and token reuse. HTTP is faked;
fixtures are trimmed copies of the real API response shapes."""

import pytest

from core import stock, vendor
from core.vendor import digikey, http, mouser

REAL_SEARCH = vendor.search  # conftest stubs vendor.search; the search tests need the real one

DIGIKEY_PRODUCT = {
    "ManufacturerProductNumber": "LM399AH#PBF",
    "Manufacturer": {"Id": 311, "Name": "Analog Devices Inc."},
    "Description": {"ProductDescription": "IC VREF SHUNT 0.1% TO46",
                    "DetailedDescription": "Shunt Voltage Reference IC 6.95V TO-46-2"},
    "ProductUrl": "https://www.digikey.com/en/products/detail/x/LM399AH-PBF",
    "ProductVariations": [
        {"DigiKeyProductNumber": "505-LM399AH#PBF-ND", "PackageType": {"Name": "Bulk"}},
        {"DigiKeyProductNumber": "505-LM399AH#PBFCT-ND", "PackageType": {"Name": "Cut Tape"}},
    ],
}

MOUSER_PART = {
    "MouserPartNumber": "595-OPA277UA",
    "ManufacturerPartNumber": "OPA277UA",
    "Manufacturer": "Texas Instruments",
    "Description": "Precision Amplifiers High Precision Operational Amplifiers",
    "ProductDetailUrl": "https://www.mouser.com/ProductDetail/595-OPA277UA",
    "DataSheetUrl": "https://www.mouser.com/datasheet/2/405/opa277.pdf",
}


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for name in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(digikey, "_token", None)
    monkeypatch.setattr(digikey, "_token_expiry", 0.0)


def fake_http(calls, responses):
    def post_json(url, payload, headers=None, form=False):
        calls.append({"url": url, "payload": payload, "headers": headers, "form": form})
        return responses.pop(0)
    return post_json


def test_digikey_offer_maps_product_fields():
    result = digikey.offer(DIGIKEY_PRODUCT)
    assert result.vendor == "digikey"
    assert result.vendor_pn == "505-LM399AH#PBF-ND"
    assert result.mpn == "LM399AH#PBF"
    assert result.manufacturer == "Analog Devices Inc."
    assert result.description == "IC VREF SHUNT 0.1% TO46"
    assert result.url == DIGIKEY_PRODUCT["ProductUrl"]
    assert result.raw is DIGIKEY_PRODUCT
    assert result.part_row() == {
        "name": "LM399AH#PBF", "mpn": "LM399AH#PBF",
        "manufacturer": "Analog Devices Inc.", "description": "IC VREF SHUNT 0.1% TO46"}
    assert result.vendor_part_row(7) == {
        "part_id": 7, "vendor": "digikey",
        "vendor_pn": "505-LM399AH#PBF-ND", "url": result.url}


def test_mouser_offer_maps_part_fields():
    result = mouser.offer(MOUSER_PART)
    assert (result.vendor, result.vendor_pn, result.mpn, result.manufacturer) == (
        "mouser", "595-OPA277UA", "OPA277UA", "Texas Instruments")
    assert result.raw is MOUSER_PART


def test_search_skips_vendors_without_keys(monkeypatch):
    monkeypatch.setattr(vendor, "search", REAL_SEARCH)
    monkeypatch.setattr(http, "post_json", fake_http([], []))
    assert vendor.search("OPA277") == []


def test_search_aggregates_configured_vendors(monkeypatch):
    monkeypatch.setattr(vendor, "search", REAL_SEARCH)
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "secret")
    monkeypatch.setenv("MOUSER_API_KEY", "mkey")
    calls = []
    monkeypatch.setattr(http, "post_json", fake_http(calls, [
        {"access_token": "tok", "expires_in": 3600},
        {"Products": [DIGIKEY_PRODUCT]},
        {"SearchResults": {"NumberOfResult": 1, "Parts": [MOUSER_PART]}},
    ]))
    results = vendor.search("opa277", limit=3)
    assert [r.vendor for r in results] == ["digikey", "mouser"]
    digikey_search, mouser_search = calls[1], calls[2]
    assert digikey_search["payload"] == {"Keywords": "opa277", "RecordCount": 3}
    assert digikey_search["headers"]["Authorization"] == "Bearer tok"
    assert digikey_search["headers"]["X-DIGIKEY-Client-Id"] == "cid"
    assert mouser_search["url"].endswith("search/keyword?apiKey=mkey")
    assert mouser_search["payload"] == {"SearchByKeywordRequest": {
        "keyword": "opa277", "records": 3, "startingRecord": 0}}


def test_mouser_offer_treats_na_part_number_as_missing():
    assert mouser.offer({**MOUSER_PART, "MouserPartNumber": "N/A"}).vendor_pn is None


def test_enrich_part_fills_gaps_and_adds_vendor_parts(db_conn, monkeypatch):
    part = stock.create_part(db_conn, "OPA277UA", mpn="OPA277UA")
    offers = [mouser.offer(MOUSER_PART), digikey.offer(
        {**DIGIKEY_PRODUCT, "ManufacturerProductNumber": "OPA277UA"})]
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: offers)
    note = vendor.enrich_part(db_conn, part, vendor_name="mouser")
    assert "mouser 595-OPA277UA" in note and "digikey 505-LM399AH#PBF-ND" in note
    row = db_conn.execute("SELECT * FROM part WHERE id = ?", (part,)).fetchone()
    assert (row["description"], row["manufacturer"]) == (
        MOUSER_PART["Description"], MOUSER_PART["Manufacturer"])
    assert {r["vendor"] for r in db_conn.execute(
        "SELECT vendor FROM vendor_part WHERE part_id = ?", (part,))} == {"mouser", "digikey"}
    assert vendor.enrich_part(db_conn, part) is None  # nothing left to fill


def test_enrich_part_keeps_existing_fields(db_conn, monkeypatch):
    part = stock.create_part(db_conn, "OPA277UA", mpn="OPA277UA", manufacturer="TI")
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [mouser.offer(MOUSER_PART)])
    vendor.enrich_part(db_conn, part)
    row = db_conn.execute("SELECT * FROM part WHERE id = ?", (part,)).fetchone()
    assert row["manufacturer"] == "TI"  # the label's own data wins


def test_enrich_part_reports_api_failure_and_no_match(db_conn, monkeypatch):
    part = stock.create_part(db_conn, "X", mpn="X1")
    monkeypatch.setattr(vendor, "search",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    assert vendor.enrich_part(db_conn, part) == "vendor search failed: boom"
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [mouser.offer(MOUSER_PART)])
    assert vendor.enrich_part(db_conn, part) is None  # no exact MPN match
    assert db_conn.execute("SELECT count(*) FROM vendor_part").fetchone()[0] == 0


def test_enrich_part_skips_no_enrich_parts(db_conn, monkeypatch):
    part = stock.create_part(db_conn, "10k 0603 1%", mpn="OPA277UA", no_enrich=True)
    monkeypatch.setattr(vendor, "search",
                        lambda *a: (_ for _ in ()).throw(AssertionError("searched")))
    assert vendor.enrich_part(db_conn, part) == "no_enrich set"
    assert db_conn.execute("SELECT count(*) FROM vendor_part").fetchone()[0] == 0


def test_vendor_search_api(client, monkeypatch):
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [mouser.offer(MOUSER_PART)])
    response = client.get("/vendors/search", params={"q": "OPA277"})
    assert response.status_code == 200
    [offer] = response.json()
    assert offer["vendor_pn"] == "595-OPA277UA"
    assert offer["raw"]["ManufacturerPartNumber"] == "OPA277UA"  # raw product JSON included
    assert client.get("/vendors/search", params={"q": ""}).status_code == 422


def test_enrich_api_and_dry_run(client, monkeypatch):
    part = client.post("/parts", json={"name": "OPA277UA", "mpn": "OPA277UA"}).json()
    monkeypatch.setattr(vendor, "search", lambda query, limit=10: [mouser.offer(MOUSER_PART)])
    dry = client.post(f"/vendors/enrich/{part['id']}", params={"dry_run": True})
    assert "mouser 595-OPA277UA" in dry.json()["note"]
    assert client.get("/vendor-parts").json() == []  # rolled back
    real = client.post(f"/vendors/enrich/{part['id']}")
    assert "mouser 595-OPA277UA" in real.json()["note"]
    assert client.get("/vendor-parts").json()[0]["vendor_pn"] == "595-OPA277UA"
    assert client.post("/vendors/enrich/999").status_code == 404


def test_digikey_token_is_reused_until_expiry(monkeypatch):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "secret")
    calls = []
    monkeypatch.setattr(http, "post_json", fake_http(calls, [
        {"access_token": "tok", "expires_in": 3600}, {"Products": []}, {"Products": []},
    ]))
    digikey.search("a")
    digikey.search("b")
    token_calls = [c for c in calls if c["form"]]
    assert len(token_calls) == 1
    assert token_calls[0]["payload"] == {
        "grant_type": "client_credentials", "client_id": "cid", "client_secret": "secret"}
