"""Category path creation; tree CRUD is shared with locations."""

import sqlite3

from core.location import create_path


def create_category_if_notexist(conn: sqlite3.Connection, category_path: str) -> int:
    return create_path(conn, "category", category_path)
