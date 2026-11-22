import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from core import db


def test_explicit_initializer_is_idempotent(tmp_path):
    path = tmp_path / "cli.sqlite3"
    env = {**os.environ, "INVENTORY_DB": str(path)}
    for _ in range(2):
        result = subprocess.run(
            [sys.executable, "-m", "core.db"], env=env, capture_output=True,
            text=True, check=False, cwd=Path(__file__).resolve().parents[1],
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip()
    with closing(db.connect(path)) as conn:
        assert db.database_health(conn)["initialized"] is True


def test_import_does_not_create_database(tmp_path):
    path = tmp_path / "not-created.sqlite3"
    result = subprocess.run(
        [sys.executable, "-c", "import app"],
        env={**os.environ, "INVENTORY_DB": str(path)}, capture_output=True,
        text=True, check=False, cwd=Path(__file__).resolve().parents[1],
    )
    assert result.returncode == 0, result.stderr
    assert not path.exists()


def test_startup_fails_for_unsupported_schema_without_reset(tmp_path, monkeypatch):
    path = tmp_path / "unsupported.sqlite3"
    monkeypatch.setattr(db, "DB_PATH", str(path))
    with closing(db.connect(path)) as conn:
        conn.execute("CREATE TABLE valuable_data (value TEXT)")
        conn.execute("INSERT INTO valuable_data VALUES ('preserve me')")
        conn.execute("PRAGMA user_version = 999")
        conn.commit()
    with pytest.raises(ValueError):
        with TestClient(app):
            pytest.fail("Startup must not accept an unsupported schema")
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT value FROM valuable_data").fetchone()[0] == "preserve me"
