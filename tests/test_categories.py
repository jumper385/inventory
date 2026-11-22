import pytest


@pytest.mark.parametrize("resource", ["/categories", "/locations"])
def test_tree_api_crud(client, resource):
    root = client.post(resource, json={"name": "Root"})
    assert root.status_code == 201
    root_id = root.json()["id"]
    child = client.post(resource + "/path", json={"path": "Root->Box"})
    assert child.status_code == 200
    child_id = child.json()["id"]
    assert child.json()["parent_id"] == root_id
    assert client.post(resource + "/path", json={"path": " Root -> Box "}).json()["id"] == child_id
    assert len(client.get(resource).json()) == 2
    assert client.get(f"{resource}/{child_id}").json()["name"] == "Box"
    assert client.patch(f"{resource}/{root_id}", json={"parent_id": child_id}).status_code == 422
    assert client.delete(f"{resource}/{root_id}").status_code == 409
    updated = client.patch(f"{resource}/{child_id}", json={"name": "Bin", "parent_id": None})
    assert updated.status_code == 200
    assert updated.json()["parent_id"] is None
    assert client.delete(f"{resource}/{root_id}").status_code == 204
    assert client.delete(f"{resource}/{child_id}").status_code == 204
    assert client.get(f"{resource}/{child_id}").status_code == 404


@pytest.mark.parametrize("resource", ["/categories", "/locations"])
def test_tree_invalid_api_requests(client, resource):
    for payload in ({"name": ""}, {"name": " "}, {"name": None}, {"name": "x", "extra": 1}):
        assert client.post(resource, json=payload).status_code == 422
    assert client.post(resource + "/path", json={"path": "A->"}).status_code == 422
    first = client.post(resource, json={"name": "A"}).json()
    assert client.post(resource, json={"name": "A"}).status_code == 409
    assert client.patch(f"{resource}/{first['id']}", json={"name": None}).status_code == 422
    assert client.patch(f"{resource}/999", json={"name": "x"}).status_code == 404
    assert client.delete(f"{resource}/999").status_code == 404
    assert client.get(resource, params={"limit": 0}).status_code == 422
    assert client.get(resource).json()[0]["name"] == "A"
