import pytest


def test_part_no_enrich_flag(client):
    part = client.post("/parts", json={"name": "generic", "mpn": "G1", "no_enrich": True})
    assert part.status_code == 201 and part.json()["no_enrich"] == 1
    assert client.patch(
        f"/parts/{part.json()['id']}", json={"no_enrich": False}).json()["no_enrich"] == 0
    assert client.patch(f"/parts/{part.json()['id']}", json={"no_enrich": None}).status_code == 422


def test_parts_and_vendors_api_crud(client):
    part = client.post("/parts", json={
        "name": "10k resistor", "category": "Passive->Resistors", "manufacturer": "Yageo", "mpn": "R10K",
    })
    assert part.status_code == 201
    part_id = part.json()["id"]
    assert part.json()["category_id"] is not None
    assert len(client.get("/categories").json()) == 2
    assert client.get(f"/parts/{part_id}").json()["name"] == "10k resistor"
    assert client.post("/parts", json={
        "name": "duplicate", "manufacturer": "Yageo", "mpn": "R10K",
    }).status_code == 409
    assert client.patch(f"/parts/{part_id}", json={"description": "0603"}).json()["description"] == "0603"
    vendor = client.post("/vendor-parts", json={"part_id": part_id, "vendor": "LCSC", "vendor_pn": "C1"})
    assert vendor.status_code == 201
    vendor_id = vendor.json()["id"]
    assert len(client.get("/vendor-parts").json()) == 1
    assert client.get(f"/vendor-parts/{vendor_id}").json()["part_id"] == part_id
    assert client.patch(f"/vendor-parts/{vendor_id}", json={"url": "https://example.com"}).status_code == 200
    assert client.delete(f"/parts/{part_id}").status_code == 409
    assert client.delete(f"/vendor-parts/{vendor_id}").status_code == 204
    assert client.delete(f"/parts/{part_id}").status_code == 204
    assert client.get("/parts").json() == []


def test_lots_api_history_and_retirement(client):
    part = client.post("/parts", json={"name": "IC"}).json()["id"]
    home = client.post("/locations", json={"name": "drawer"}).json()["id"]
    response = client.post("/lots", json={"part_id": part, "quantity": 50, "location_id": home})
    assert response.status_code == 201
    lot = response.json()["id"]
    assert client.get(f"/lots/{lot}").json()["quantity"] == 50
    assert len(client.get("/lots").json()) == 1
    update = client.patch(f"/lots/{lot}", json={"quantity": 45, "reason": "consume", "note": "five used"})
    assert update.status_code == 200
    assert client.patch(f"/lots/{lot}", json={"location_id": None, "reason": "move"}).status_code == 200
    movements = client.get(f"/lots/{lot}/movements").json()
    assert [row["qty_delta"] for row in movements] == [50, -5, 0]
    assert movements[1]["note"] == "five used"
    assert client.delete(f"/lots/{lot}").json()["status"] == "expired"
    assert client.get(f"/lots/{lot}").json()["quantity"] == 0
    assert len(client.get(f"/lots/{lot}/movements").json()) == 4
    assert client.delete(f"/parts/{part}").status_code == 409


@pytest.mark.parametrize("payload", [
    {"quantity": -1}, {"quantity": 1.5}, {"quantity": None},
    {"status": "unknown"}, {"status": None}, {"lot_type": "unknown"},
    {"reason": "move", "quantity": 1}, {"reason": "consume", "quantity": 99},
    {"location_id": 999}, {"unexpected": True},
])
def test_failed_lot_updates_preserve_state(client, payload):
    part = client.post("/parts", json={"name": "IC"}).json()["id"]
    lot = client.post("/lots", json={"part_id": part, "quantity": 10}).json()["id"]
    assert client.patch(f"/lots/{lot}", json=payload).status_code in (409, 422)
    assert client.get(f"/lots/{lot}").json()["quantity"] == 10
    assert len(client.get(f"/lots/{lot}/movements").json()) == 1


def test_bad_references_missing_records_and_nullable_fields(client):
    assert client.post("/lots", json={"part_id": 999, "quantity": 10}).status_code == 409
    assert client.get("/lots/999/movements").status_code == 404
    assert client.patch("/lots/999", json={"quantity": 1}).status_code == 404
    assert client.delete("/lots/999").status_code == 404
    assert client.post("/parts", json={"name": "bad", "category": "A", "category_id": 1}).status_code == 422
    part = client.post("/parts", json={"name": "IC", "description": "text"}).json()["id"]
    assert client.patch(f"/parts/{part}", json={"description": None}).json()["description"] is None
    assert client.patch(f"/parts/{part}", json={"name": None}).status_code == 422
    assert client.post("/vendor-parts", json={"part_id": 999, "vendor": "X", "vendor_pn": "Y"}).status_code == 409


def test_failed_part_request_rolls_back_created_category(client):
    assert client.post("/parts", json={"name": "IC", "manufacturer": "TI", "mpn": "123"}).status_code == 201
    assert client.post("/parts", json={
        "name": "duplicate", "manufacturer": "TI", "mpn": "123", "category": "Unused->Branch",
    }).status_code == 409
    assert client.get("/categories").json() == []
    assert len(client.get("/parts").json()) == 1


def test_vendor_links_cannot_be_reassigned_across_lot_parts(client):
    first = client.post("/parts", json={"name": "first"}).json()["id"]
    second = client.post("/parts", json={"name": "second"}).json()["id"]
    vendor = client.post("/vendor-parts", json={
        "part_id": first, "vendor": "LCSC", "vendor_pn": "C1",
    }).json()["id"]
    lot = client.post("/lots", json={
        "part_id": first, "quantity": 10, "vendor_part_id": vendor,
    }).json()["id"]
    assert client.patch(f"/vendor-parts/{vendor}", json={"part_id": second}).status_code == 409
    assert client.post("/lots", json={
        "part_id": second, "quantity": 10, "vendor_part_id": vendor,
    }).status_code == 409
    assert client.get(f"/vendor-parts/{vendor}").json()["part_id"] == first
    assert client.get(f"/lots/{lot}").json()["vendor_part_id"] == vendor
    assert len(client.get("/lots").json()) == 1


def test_openapi_documents_all_crud_routes(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    for resource in ("categories", "locations", "parts", "vendor-parts", "lots"):
        assert {"get", "post"} <= paths[f"/{resource}"].keys()
        assert {"get", "patch", "delete"} <= paths[f"/{resource}/{{record_id}}"].keys()
    assert "/health" in paths


def test_lot_raw_scan_is_stored_exactly(client):
    part = client.post("/parts", json={"name": "NE555DR"}).json()["id"]
    raw = "[)>\x1e06\x1dQ5\x1e\x04"
    lot = client.post("/lots", json={"part_id": part, "quantity": 5, "raw_scan": raw})
    assert lot.status_code == 201
    assert client.get(f"/lots/{lot.json()['id']}").json()["raw_scan"] == raw


def test_part_search_matches_name_mpn_manufacturer_and_description(client):
    client.post("/parts", json={"name": "10k 0603 1%"})
    client.post("/parts", json={"name": "IC", "mpn": "NE555DR", "manufacturer": "TI"})
    client.post("/parts", json={"name": "res", "description": "thick film 10k"})
    assert [p["name"] for p in client.get("/parts", params={"q": "10k"}).json()] == [
        "10k 0603 1%", "res"]
    assert [p["name"] for p in client.get("/parts", params={"q": "ne555"}).json()] == ["IC"]
    assert [p["name"] for p in client.get("/parts", params={"q": "ti"}).json()] == ["IC"]
    assert client.get("/parts", params={"q": "nothing"}).json() == []
    assert len(client.get("/parts").json()) == 3


def test_part_list_filters_by_category(client):
    cat = client.post("/categories/path", json={"path": "ICs->Timers"}).json()["id"]
    client.post("/parts", json={"name": "NE555DR", "category_id": cat})
    client.post("/parts", json={"name": "10k 0603"})
    assert [p["name"] for p in client.get("/parts", params={"category_id": cat}).json()] == ["NE555DR"]
    both = client.get("/parts", params={"category_id": cat, "q": "ne555"}).json()
    assert [p["name"] for p in both] == ["NE555DR"]
    assert client.get("/parts", params={"category_id": cat, "q": "10k"}).json() == []
    # the filter covers the whole subtree: the parent category finds the child's parts
    root = client.get("/categories").json()[0]["id"]
    assert [p["name"] for p in client.get("/parts", params={"category_id": root}).json()] == ["NE555DR"]
    assert [p["name"] for p in
            client.get("/parts", params={"category_id": root, "q": "ne555"}).json()] == ["NE555DR"]


def test_lot_list_filters_for_stocktake(client):
    part = client.post("/parts", json={"name": "IC"}).json()["id"]
    other = client.post("/parts", json={"name": "R"}).json()["id"]
    drawer = client.post("/locations", json={"name": "drawer"}).json()["id"]
    first = client.post("/lots", json={
        "part_id": part, "quantity": 50, "location_id": drawer}).json()["id"]
    client.post("/lots", json={"part_id": part, "quantity": 10})
    client.post("/lots", json={"part_id": other, "quantity": 5, "location_id": drawer})
    in_drawer = client.get("/lots", params={"location_id": drawer}).json()
    assert [lot["id"] for lot in in_drawer] == [first, 3]
    assert [lot["id"] for lot in client.get("/lots", params={"part_id": part}).json()] == [1, 2]
    both = client.get("/lots", params={"part_id": part, "location_id": drawer}).json()
    assert [lot["id"] for lot in both] == [first]
    assert client.get("/lots", params={"status": "expired"}).json() == []
    assert client.get("/lots", params={"status": "unknown"}).status_code == 422
    assert len(client.get("/lots").json()) == 3
    # the putaway queue: lots never shelved
    assert [lot["id"] for lot in client.get("/lots", params={"unlocated": True}).json()] == [2]
    assert client.get("/lots", params={"unlocated": True, "location_id": drawer}).status_code == 422
