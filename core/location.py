"""Location and category trees, scoped by parent rather than node name."""

import sqlite3
from collections.abc import Mapping
from typing import Literal

from core import records

Tree = Literal["location", "category"]


def _name(name: object) -> str:
    if not isinstance(name, str) or not name.strip() or "->" in name:
        raise ValueError("Node names must be nonblank and cannot contain '->'")
    return name.strip()


def create_path(conn: sqlite3.Connection, table: Tree, path: str) -> int:
    if table not in ("location", "category"):
        raise ValueError("Not a tree table")
    steps = [_name(step) for step in path.split("->")]
    parent_id = None
    with records.atomic(conn):
        for name in steps:
            conn.execute(
                f"INSERT INTO {table} (name, parent_id) VALUES (?, ?) "
                "ON CONFLICT DO NOTHING", (name, parent_id),
            )
            parent_id = conn.execute(
                f"SELECT id FROM {table} WHERE name = ? AND parent_id IS ?",
                (name, parent_id),
            ).fetchone()["id"]
    assert parent_id is not None
    return parent_id


def create_location_if_notexist(conn: sqlite3.Connection, location_path: str) -> int:
    return create_path(conn, "location", location_path)


def create_node(
    conn: sqlite3.Connection, table: Tree, values: Mapping[str, object],
) -> int:
    if table not in ("location", "category"):
        raise ValueError("Not a tree table")
    return records._insert(conn, table, {**values, "name": _name(values.get("name"))})


def update_node(
    conn: sqlite3.Connection, table: Tree, node_id: int, values: Mapping[str, object],
) -> sqlite3.Row:
    if table not in ("location", "category"):
        raise ValueError("Not a tree table")
    values = dict(values)
    with records.atomic(conn):
        records.get(conn, table, node_id)
        if "name" in values:
            values["name"] = _name(values["name"])
        if values.get("parent_id") is not None:
            descendants = conn.execute(
                f"WITH RECURSIVE tree(id) AS (SELECT id FROM {table} WHERE id = ? "
                f"UNION SELECT n.id FROM {table} n JOIN tree t ON n.parent_id = t.id) "
                "SELECT 1 FROM tree WHERE id = ?", (node_id, values["parent_id"]),
            ).fetchone()
            if descendants:
                raise ValueError("A node cannot be moved into its own subtree")
        return records._update(conn, table, node_id, values)
