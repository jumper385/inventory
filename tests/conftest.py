from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app import app
from core import db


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
