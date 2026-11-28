import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from core import records
from core.db import get_db

DB = Annotated[sqlite3.Connection, Depends(get_db)]
Limit = Annotated[int, Query(ge=1, le=1000)]
Offset = Annotated[int, Query(ge=0)]


def read_router(prefix: str, table: records.Table, *, with_list: bool = True) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=[prefix.strip("/")])

    if with_list:
        @router.get("")
        def list_items(conn: DB, limit: Limit = 100, offset: Offset = 0):
            return [dict(row) for row in records.list_records(
                conn, table, limit=limit, offset=offset,
            )]

    @router.get("/{record_id}")
    def get_item(record_id: int, conn: DB):
        return dict(records.get(conn, table, record_id))

    if table != "part_lot":
        @router.delete("/{record_id}", status_code=204)
        def delete_item(record_id: int, conn: DB):
            records.delete(conn, table, record_id)
            return Response(status_code=204)

    return router
