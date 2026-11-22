import sqlite3

import pytest

from core import category, location, records


@pytest.mark.parametrize("table", ["location", "category"])
@pytest.mark.parametrize("path", [
    "ARCHIVE_L0", "ARCHIVE_L0 ", " ARCHIVE_L0 ",
    "ARCHIVE_L0->ARCHIVE_L0_B0",
    "ARCHIVE_L1->ARCHIVE_L1_B0->ARCHIVE_L1_B0_C99",
])
def test_create_path(db_conn, table, path):
    leaf = location.create_path(db_conn, table, path)
    assert location.create_path(db_conn, table, path) == leaf
    for name in reversed(path.split("->")):
        row = records.get(db_conn, table, leaf)
        assert row["name"] == name.strip()
        leaf = row["parent_id"]
    assert leaf is None


@pytest.mark.parametrize("table", ["location", "category"])
def test_parent_scoped_names_and_repeated_segments(db_conn, table):
    first = location.create_path(db_conn, table, "A->bin")
    second = location.create_path(db_conn, table, "B->bin")
    assert first != second
    leaf = location.create_path(db_conn, table, "A->A->A")
    assert records.get(db_conn, table, leaf)["parent_id"] != leaf


@pytest.mark.parametrize("table", ["location", "category"])
@pytest.mark.parametrize("path", ["", " ", "A->", "->A", "A-> ->C"])
def test_invalid_path_does_not_create_branches(db_conn, table, path):
    with pytest.raises(ValueError):
        location.create_path(db_conn, table, path)
    assert records.list_records(db_conn, table) == []


@pytest.mark.parametrize("table", ["location", "category"])
def test_tree_crud_and_cycle_protection(db_conn, table):
    root = location.create_node(db_conn, table, {"name": "root"})
    child = location.create_node(db_conn, table, {"name": "child", "parent_id": root})
    for parent in (root, child):
        with pytest.raises(ValueError, match="subtree"):
            location.update_node(db_conn, table, root, {"parent_id": parent})
    with pytest.raises(sqlite3.IntegrityError):
        records.delete(db_conn, table, root)
    updated = location.update_node(db_conn, table, child, {"name": "renamed", "parent_id": None})
    assert updated["parent_id"] is None
    assert updated["name"] == "renamed"
    records.delete(db_conn, table, root)
    records.delete(db_conn, table, child)
    assert records.list_records(db_conn, table) == []
    with pytest.raises(LookupError):
        records.get(db_conn, table, child)


def test_existing_path_wrappers(db_conn):
    assert location.create_location_if_notexist(db_conn, "A") > 0
    assert category.create_category_if_notexist(db_conn, "A") > 0


@pytest.mark.parametrize("table", ["location", "category"])
def test_bad_parent_and_duplicate_nodes(db_conn, table):
    location.create_node(db_conn, table, {"name": "A"})
    with pytest.raises(sqlite3.IntegrityError):
        location.create_node(db_conn, table, {"name": "A"})
    with pytest.raises(sqlite3.IntegrityError):
        location.create_node(db_conn, table, {"name": "B", "parent_id": 999})
    with pytest.raises(ValueError):
        location.create_node(db_conn, table, {"name": "A->B"})
