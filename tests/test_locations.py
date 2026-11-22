def test_location_slot_fields(client):
    response = client.post("/locations", json={
        "name": "Feeder", "slot_kind": "pnp_feeder", "tape_width_mm": 8,
        "pnp_slot": 0, "accepts_cut_tape": True, "max_lots": 1,
    })
    assert response.status_code == 201
    row = response.json()
    assert row["slot_kind"] == "pnp_feeder"
    assert row["accepts_cut_tape"] == 1
    assert client.patch(f"/locations/{row['id']}", json={"tape_width_mm": 12}).json()["tape_width_mm"] == 12
    for field, value in (("slot_kind", "invalid"), ("tape_width_mm", 0), ("max_lots", -1)):
        assert client.patch(f"/locations/{row['id']}", json={field: value}).status_code == 422
