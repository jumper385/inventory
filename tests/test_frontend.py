def test_frontend_is_served_and_the_api_still_wins(client):
    index = client.get("/")
    assert index.status_code == 200 and "app.js" in index.text
    assert index.headers["cache-control"] == "no-cache"   # tabs must not run stale JS
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
    assert client.get("/health").status_code in (200, 503)   # JSON, not index.html
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/health").headers.get("cache-control") is None
