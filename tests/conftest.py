from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import app
from core import db


@pytest.fixture(autouse=True)
def no_vendor_network(monkeypatch):
    """Tests never call the real vendor APIs - the dev .env may hold live keys. Tests that
    exercise vendor search patch post_json themselves; enrichment sees "no match"."""
    monkeypatch.setattr("core.vendor.search", lambda query, limit=10: [])


@pytest.fixture
def db_conn():
    with closing(db.connect(":memory:")) as conn:
        db.init_db(conn)
        conn.commit()
        yield conn


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.sqlite3"))
    with TestClient(app) as test_client:
        yield test_client
