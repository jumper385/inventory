from contextlib import closing

from fastapi.testclient import TestClient

from app import app
from core import db


def test_health_and_startup_persist_across_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "health.sqlite3"))
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        assert response.json()["database"]["initialized"] is True
        assert response.json()["database"]["schema_version"] == db.SCHEMA_VERSION
        assert response.json()["database"]["missing_tables"] == []
        part = client.post("/parts", json={"name": "persisted"}).json()
    with TestClient(app) as client:
        assert client.get(f"/parts/{part['id']}").json()["name"] == "persisted"


def test_health_without_initialization(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "empty.sqlite3"))
    with closing(db.connect()):
        pass
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"]["initialized"] is False
    assert "part" in response.json()["database"]["missing_tables"]
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall() == []
    client.close()


def test_health_reports_connection_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "does-not-exist" / "db.sqlite3"))
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"]["initialized"] is False
    assert response.json()["database"]["error"] == "Database unavailable"
    client.close()


def test_health_rejects_missing_table(client):
    with closing(db.connect()) as conn:
        conn.execute("DROP TABLE build_session_lot")
        conn.commit()
    response = client.get("/health")
    assert response.status_code == 503
    assert "build_session_lot" in response.json()["database"]["missing_tables"]


def test_health_rejects_unknown_schema_version(client):
    with closing(db.connect()) as conn:
        conn.execute("PRAGMA user_version = 999")
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"]["initialized"] is False
    assert response.json()["database"]["schema_version"] == 999


def test_health_reports_corrupt_database(tmp_path, monkeypatch):
    path = tmp_path / "corrupt.sqlite3"
    path.write_text("not a SQLite database")
    monkeypatch.setattr(db, "DB_PATH", str(path))
    with closing(TestClient(app)) as client:
        response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["database"]["initialized"] is False
